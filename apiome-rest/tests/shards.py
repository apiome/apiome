"""Split the REST suite into shards that run side by side — REL-2 (#8082).

The whole suite takes over an hour in one process, too long to answer a pull request. CI runs it as
``N`` jobs, each with ``APIOME_TEST_SHARD=<i>/<N>`` (1-based), and :func:`select_shard` keeps the
tests of shard ``i``:

* a test module stays whole on one shard, so module-scoped fixtures and a module's ordering
  assumptions hold as they do in a full run;
* modules are dealt out largest first, each to the shard with the fewest tests so far, so the
  shards are close in size; ties go to the lowest shard, so the split is the same on every machine
  that collects the same tests.

Every collected test lands on exactly one shard, so the ``N`` jobs together run the whole suite.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Dict, Iterable, List, Optional, Tuple

#: The environment variable that names the shard to run.
SHARD_ENV = "APIOME_TEST_SHARD"

_SPEC = re.compile(r"^\s*(\d+)\s*/\s*(\d+)\s*$")


def parse_shard(value: Optional[str]) -> Optional[Tuple[int, int]]:
    """Read ``<index>/<count>``.

    Args:
        value: The ``APIOME_TEST_SHARD`` value; empty or ``None`` means the whole suite.

    Returns:
        ``(index, count)`` with a 1-based index, or ``None`` for the whole suite.

    Raises:
        ValueError: The value is not ``<index>/<count>`` with ``1 <= index <= count``.
    """
    if value is None or not value.strip():
        return None
    match = _SPEC.match(value)
    if not match:
        raise ValueError(f"{SHARD_ENV} must look like 2/8, not {value!r}")
    index, count = int(match.group(1)), int(match.group(2))
    if count < 1 or not 1 <= index <= count:
        raise ValueError(f"{SHARD_ENV}={value!r}: the index must be between 1 and the count")
    return index, count


def module_of(nodeid: str) -> str:
    """The test module a node id belongs to (``tests/test_x.py::test_y[1]`` → ``tests/test_x.py``)."""
    return nodeid.split("::", 1)[0]


def assign_modules(nodeids: Iterable[str], count: int) -> Dict[str, int]:
    """Deal the modules out to ``count`` shards, balancing the number of tests.

    Args:
        nodeids: Every collected test's node id.
        count: How many shards.

    Returns:
        Each module's shard, 1-based.
    """
    sizes = Counter(module_of(nodeid) for nodeid in nodeids)
    loads = [0] * count
    assigned: Dict[str, int] = {}
    # Largest first, then by name: the same order wherever the same tests are collected.
    for module, size in sorted(sizes.items(), key=lambda item: (-item[1], item[0])):
        shard = min(range(count), key=lambda i: (loads[i], i))
        loads[shard] += size
        assigned[module] = shard + 1
    return assigned


def select_shard(nodeids: List[str], index: int, count: int) -> List[bool]:
    """Which tests shard ``index`` of ``count`` runs.

    Args:
        nodeids: Every collected test's node id, in collection order.
        index: The shard, 1-based.
        count: How many shards.

    Returns:
        One flag per node id: ``True`` when this shard runs it.
    """
    assigned = assign_modules(nodeids, count)
    return [assigned[module_of(nodeid)] == index for nodeid in nodeids]
