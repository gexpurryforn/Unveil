"""Broker submission channel adapters (M5/M6).

Adapter modules self-register on import; importing this package makes all
shipped adapters discoverable through ``core.submissions.registry``.

Adapter registration:
- EmailSubmissionAdapter registers for channel "email" (M5). Broker-
  specific email workflows (M6) are consulted by this adapter; they are
  not separately registered.
- ManualAdapter registers for channel "manual" (M5).
- WebFormSubmissionAdapter registers for channel "web_form" (M6). It
  prepares the broker's documented manual procedure as a package — there
  is no network submission machinery, because research found no broker
  documents a machine-submittable removal interface (see
  docs/research/m6-broker-procedures.md).
"""

from . import email, manual  # noqa: F401  (registers M5 adapters)
from . import web_form  # noqa: F401  (registers M6 web_form prepared-manual channel)