"""Run spec-driven CPU work off the event loop, under a deadline (RMK-2, #7726).

Example synthesis and request validation are driven by a published spec, which any tenant who can
publish controls. The runtime serves every tenant from one event loop, so that work must never run
on it: a schema that is merely expensive (not hostile enough to hit a synthesis cap) would
otherwise stall every other tenant's mocks for as long as it takes.

:func:`run_spec_work` moves the call to a worker thread and stops *waiting* for it after
:data:`SPEC_WORK_TIMEOUT_SECONDS`. Python cannot kill a thread, so the deadline frees the request,
not the CPU; the synthesis budget and the bounded ``pattern`` keyword
(:mod:`apiome_mock.schema_synthesizer`, :mod:`app.regex_safety`) are what guarantee the thread
itself finishes.
"""

from __future__ import annotations

import asyncio
from typing import Callable, ParamSpec, TypeVar

__all__ = ["SPEC_WORK_TIMEOUT_SECONDS", "SpecWorkTimeoutError", "run_spec_work"]

#: Longest a request waits for its synthesis or validation before it is answered with a 503.
SPEC_WORK_TIMEOUT_SECONDS = 5.0

_P = ParamSpec("_P")
_T = TypeVar("_T")


class SpecWorkTimeoutError(RuntimeError):
    """Synthesis or validation did not finish within :data:`SPEC_WORK_TIMEOUT_SECONDS`."""


async def run_spec_work(
    fn: Callable[_P, _T],
    /,
    *args: _P.args,
    **kwargs: _P.kwargs,
) -> _T:
    """Call ``fn(*args, **kwargs)`` in a worker thread and wait at most the deadline.

    Args:
        fn: A synchronous, spec-driven function (synthesis, validation).
        *args: Positional arguments for ``fn``.
        **kwargs: Keyword arguments for ``fn``.

    Returns:
        Whatever ``fn`` returns.

    Raises:
        SpecWorkTimeoutError: ``fn`` did not return within :data:`SPEC_WORK_TIMEOUT_SECONDS`.
    """
    try:
        return await asyncio.wait_for(asyncio.to_thread(fn, *args, **kwargs), SPEC_WORK_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        raise SpecWorkTimeoutError(
            f"Synthesis or validation did not finish within {SPEC_WORK_TIMEOUT_SECONDS:g} seconds."
        ) from exc
