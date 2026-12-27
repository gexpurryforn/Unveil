"""Adapter registry: channel -> adapter instance.

Adapters register themselves here. A channel that appears in
``Broker.submission_channels`` but has no registered adapter degrades to the
manual workflow — it never silently claims automation.
"""

from .base import SubmissionAdapter

_ADAPTERS: dict[str, SubmissionAdapter] = {}


def register(adapter: SubmissionAdapter) -> SubmissionAdapter:
    """Register an adapter for its channel. Returns the adapter for chaining."""

    if not adapter.channel:
        raise ValueError("adapter must set a channel")
    _ADAPTERS[adapter.channel] = adapter
    return adapter


def adapter_for(channel: str) -> SubmissionAdapter:
    """Return the registered adapter for ``channel``.

    Raises ``KeyError`` when no adapter exists; callers translate that to a
    ``NOT_IMPLEMENTED`` outcome rather than fabricating automation.
    """

    if channel not in _ADAPTERS:
        raise KeyError(f"no submission adapter for channel: {channel!r}")
    return _ADAPTERS[channel]


def registered_channels() -> list[str]:
    """Channels with an implemented adapter (read-only copy)."""

    return sorted(_ADAPTERS.keys())
