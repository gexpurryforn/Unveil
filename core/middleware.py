"""Middleware for rate limiting and resource protection.

Provides global per-IP rate limiting and request size enforcement for all
HTTP requests. Per-endpoint limits (signup, login, scans, etc.) are applied
at the view layer via decorators in core/rate_limit_views.py, because they
need access to the resolved user and endpoint semantics.

Middleware ordering (see settings.MIDDLEWARE):
- RateLimitMiddleware runs after AuthenticationMiddleware so authenticated
  requests can be keyed per-user where appropriate (global tier stays
  per-IP to protect against anonymous floods).
"""

import logging
import time

from django.http import JsonResponse

from .rate_limit import (
    check_rate_limit,
    check_resource_limits,
    get_global_api_limit,
)

logger = logging.getLogger(__name__)

# Paths exempt from global rate limiting. Health checks must stay available
# for orchestrators even under load; static/admin have their own protection.
EXEMPT_PATHS = (
    "/healthz/",
)


class RateLimitMiddleware:
    """Global per-IP rate limiting with request size enforcement.

    - Rejects oversized request bodies with 413 before processing.
    - Applies a global per-IP sliding-window limit with 429 + Retry-After.
    - Adds X-RateLimit-* headers where the view has not set its own
      (a view-level 429 reports the endpoint-specific tier that blocked).

    The limit tier is resolved per-request (not at import time) so
    environment overrides and test overrides take effect immediately.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Health checks stay exempt so load balancers keep working under load.
        if request.path in EXEMPT_PATHS:
            return self.get_response(request)

        # Enforce request size limits before reading/processing the body.
        error = check_resource_limits(request)
        if error:
            response = JsonResponse({"error": error}, status=413)
            response["X-RateLimit-Limit"] = "0"
            response["X-RateLimit-Remaining"] = "0"
            return response

        # Global per-IP limit.
        config = get_global_api_limit()
        result = check_rate_limit(request, config)

        if not result.allowed:
            retry_after = max(1, int(result.reset_at - time.time()))
            response = JsonResponse(
                {"error": config.block_message},
                status=429,
            )
            response["Retry-After"] = str(retry_after)
            response["X-RateLimit-Limit"] = str(result.limit)
            response["X-RateLimit-Remaining"] = "0"
            response["X-RateLimit-Reset"] = str(int(result.reset_at))
            return response

        response = self.get_response(request)
        # A view-level throttle (429 from an endpoint-specific limit) sets
        # its own X-RateLimit-* headers describing the tier that blocked;
        # never clobber them with the global tier's numbers — contradictory
        # headers (Remaining > 0 next to Retry-After) mislead clients.
        if "X-RateLimit-Limit" not in response:
            response["X-RateLimit-Limit"] = str(result.limit)
            response["X-RateLimit-Remaining"] = str(result.remaining)
            response["X-RateLimit-Reset"] = str(int(result.reset_at))
        return response


class SlowRequestLogMiddleware:
    """Log requests that exceed the configured duration threshold.

    Does not block or kill requests (Django/WSGI cannot safely interrupt a
    running view); instead it surfaces slow requests for operator review.
    Actual enforcement happens at the I/O layer: outbound HTTP calls and
    SMTP connections carry their own timeouts (see core/submissions,
    core/discovery).
    """

    def __init__(self, get_response):
        self.get_response = get_response
        import os

        try:
            self.threshold = float(
                os.environ.get("UNVEIL_SLOW_REQUEST_SECONDS", "10")
            )
        except ValueError:
            self.threshold = 10.0

    def __call__(self, request):
        start = time.time()
        response = self.get_response(request)
        elapsed = time.time() - start
        if elapsed > self.threshold:
            # Log method + path only; never query strings or bodies
            # (privacy: request bodies may contain identity data).
            logger.warning(
                "Slow request (%.2fs): %s %s",
                elapsed,
                request.method,
                request.path,
            )
        return response