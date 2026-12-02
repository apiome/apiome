"""How the saved contracts bound to a version stand against it — shared, data only.

Read by the Publish dialog's Contracts gate (SCT-7.1, :mod:`app.contract_tests_publish_gate`) and judged
by the ``contract-tests`` signal (SCT-7.2, #7413, :mod:`app.deploy_gate`). It imports nothing from the
application, so the pure deploy-gate rules can use it without pulling in the database.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Mapping, Tuple

__all__ = [
    "STATES",
    "STATE_CHECKING",
    "STATE_FAILED",
    "STATE_NOT_RUN",
    "STATE_PASSED",
    "STATE_UNCHECKED",
    "BoundContracts",
]

STATE_FAILED = "failed"
STATE_CHECKING = "checking"
STATE_NOT_RUN = "not-run"
STATE_UNCHECKED = "unchecked"
STATE_PASSED = "passed"

#: How one contract stands, what needs attention first (the order contracts are listed in).
STATES: Tuple[str, ...] = (STATE_FAILED, STATE_CHECKING, STATE_NOT_RUN, STATE_UNCHECKED, STATE_PASSED)


@dataclass(frozen=True)
class BoundContracts:
    """How the contracts bound to a version stand against it, whatever a caller makes of it.

    Attributes:
        contracts: The contracts listed (a bounded number), what needs attention first.
        counts: How many are in each state, over all of them; empty when none is bound.
        run_ids: The finished runs relied on that no gate has kept from run retention yet.
    """

    contracts: Tuple[Dict[str, Any], ...] = ()
    counts: Mapping[str, int] = field(default_factory=dict)
    run_ids: Tuple[str, ...] = ()
