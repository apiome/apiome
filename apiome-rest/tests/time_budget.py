"""Wall-clock budgets for tests that time themselves — REL-2 (#8082).

A timing assertion written on a quiet laptop misses on a shared CI runner that runs other jobs at
the same time, and fails for no fault of the code. :func:`budget` scales a test's budget by
``APIOME_TEST_TIME_SCALE`` (a float, default ``1``): local runs keep the strict number, and the CI
workflows (``.github/workflows/apiome-rest-test.yml``) set a larger factor. The budget still
catches the regressions it was written for — a quadratic scan is many times slower, not a few.
"""

from __future__ import annotations

import os

#: The environment variable that scales every budget.
SCALE_ENV = "APIOME_TEST_TIME_SCALE"


def time_scale() -> float:
    """The factor every budget is multiplied by.

    Returns:
        ``APIOME_TEST_TIME_SCALE`` as a float, or ``1.0`` when it is unset, not a number, or below 1
        (a budget is never made stricter than the one written in the test).
    """
    raw = os.environ.get(SCALE_ENV, "").strip()
    try:
        value = float(raw) if raw else 1.0
    except ValueError:
        return 1.0
    return max(1.0, value)


def budget(seconds: float) -> float:
    """A test's wall-clock budget, scaled for the machine it runs on.

    Args:
        seconds: The budget as written for an unloaded machine.

    Returns:
        ``seconds`` times :func:`time_scale`.
    """
    return seconds * time_scale()
