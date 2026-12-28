"""Custom test runner: resets rate-limit state between tests.

Rate-limit counters live in module-level in-memory state. Without a reset,
counters accumulate across the whole test session (shared 127.0.0.1 IP for
the test client, repeated user pks after transactional rollback), which
would make unrelated tests fail with spurious 429s. This runner registers
a per-test cleanup that replaces the global limiter with a fresh instance.
"""

import unittest

from django.test.runner import DiscoverRunner

from core.rate_limit import reset_rate_limit_state


class UnveilTestRunner(DiscoverRunner):
    """DiscoverRunner that isolates rate-limit state per test method."""

    def run_suite(self, suite, **kwargs):
        self._reset_rate_limits(suite)
        return super().run_suite(suite, **kwargs)

    def _reset_rate_limits(self, suite) -> None:
        for test in suite:
            if isinstance(test, unittest.TestSuite):
                self._reset_rate_limits(test)
            elif isinstance(test, unittest.TestCase):
                # addCleanup runs after each individual test method,
                # including on failure.
                test.addCleanup(reset_rate_limit_state)