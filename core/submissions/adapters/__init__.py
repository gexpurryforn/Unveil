"""Broker submission channel adapters (M5/M6).

Adapter modules self-register on import; importing this package makes all
shipped adapters discoverable through ``core.submissions.registry``.

Adapter registration:
- EmailSubmissionAdapter and ManualAdapter register themselves for their
  channels (email, manual).
- WebFormSubmissionAdapter registers for channel "web_form" and dispatches
  to broker-specific adapters (TruecallerAdapter, OneNineTwoComAdapter,
  SpokeoAdapter) based on the removal request's broker slug.
- Broker-specific adapters are NOT registered in the global registry;
  they are instantiated by WebFormSubmissionAdapter.
"""

from . import email, manual  # noqa: F401  (registers M5 adapters)
from . import web_form  # noqa: F401  (registers M6 web_form dispatcher)
from . import truecaller, nineteen_twenty_com, spokeo  # noqa: F401  (defines M6 adapter classes)
