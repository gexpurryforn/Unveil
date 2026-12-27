from django import template
from urllib.parse import urlparse

register = template.Library()


@register.filter
def safe_url(url):
    """Return url only if it is http/https with a host, else empty string.

    Defense in depth so renderer-controlled URLs never become javascript: or
    data: hrefs in templates.
    """
    parsed = urlparse(url or "")
    if parsed.scheme in ("http", "https") and parsed.netloc:
        return url
    return ""
