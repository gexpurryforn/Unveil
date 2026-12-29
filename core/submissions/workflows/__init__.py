"""Broker email workflows (M6).

Each shipped workflow is an isolated module in this package, registered
by slug. The email adapter consults ``get_workflow(broker.slug)``; a
workflow exists only for brokers whose own documentation documents an
email submission channel (docs/research/m6-broker-procedures.md).

Concrete workflow imports are added as workflows land (registry-only for
now to avoid importing modules that do not exist yet).
"""

from .base import (  # noqa: F401
    WORKFLOWS,
    BrokerEmailWorkflow,
    get_workflow,
    register_workflow,
)