"""Broker email workflows (M6).

Each shipped workflow is an isolated module in this package, registered
by slug; the email adapter consults ``get_workflow(broker.slug)``.
Importing this package imports every shipped workflow, which self-registers
on import. A workflow exists for a broker only when the broker's own
documentation documents an email submission channel
(docs/research/m6-broker-procedures.md) — a generic support address is
never promoted to a removal channel.
"""

from .base import (  # noqa: F401
    WORKFLOWS,
    BrokerEmailWorkflow,
    get_workflow,
    register_workflow,
)

# Concrete workflows — each self-registers on import (Task 4/5).
from . import serasa_experian  # noqa: E402,F401
from . import nineteen_twenty_com  # noqa: E402,F401
from . import whitepages  # noqa: E402,F401
from . import bangladesh_whitepages  # noqa: E402,F401
from . import amar_porichoy  # noqa: E402,F401