"""Broker submission channel adapters (M5).

Adapter modules self-register on import; importing this package makes all
shipped adapters discoverable through ``core.submissions.registry``.
"""

from .adapters import email  # noqa: F401  (registers EmailSubmissionAdapter)
