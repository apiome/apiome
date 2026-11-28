"""Standing CI recording and the "pact got looser" policy — PFX-9.6 (#7324). Pure rules, no I/O.

A consumer's pipeline runs ``apiome pact record --publish -- <tests>`` against the hosted mock
(PFX-9.4) on every build. Each run turns the calls into a pact; what happens to that pact is a
**setting per mocked version and consumer**:

* **Publish when** — ``tests-pass`` (default): publish only when the wrapped tests passed;
  ``always``: publish whatever the tests did.
* **If the pact got looser** — the new pact no longer expects an interaction or a response field
  the consumer's previous pact expected (``looser`` from :func:`app.pact_generate_diff.diff_pacts`).
  ``publish-notify`` (default): publish it and tell the owner teams of the provider and the
  consumer (PFX-6.4 routing); ``hold``: do not publish — keep the pact for review, where approving
  publishes exactly that document and discarding keeps it, marked discarded.

:func:`decide` turns a setting, the test result and the diff into one :class:`Decision`. Every run
ends in one of three outcomes, each with a sentence saying why — nothing is skipped silently.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Optional

__all__ = [
    "DEFAULT_IF_LOOSER",
    "DEFAULT_PUBLISH_WHEN",
    "HELD_STATUSES",
    "IF_LOOSER",
    "IF_LOOSER_HOLD",
    "IF_LOOSER_PUBLISH_NOTIFY",
    "OUTCOME_HELD",
    "OUTCOME_PUBLISHED",
    "OUTCOME_SKIPPED",
    "PUBLISH_WHEN",
    "PUBLISH_WHEN_ALWAYS",
    "PUBLISH_WHEN_TESTS_PASS",
    "STATUS_DISCARDED",
    "STATUS_HELD",
    "STATUS_PUBLISHED",
    "Decision",
    "Policy",
    "change_label",
    "decide",
]

PUBLISH_WHEN_TESTS_PASS = "tests-pass"
PUBLISH_WHEN_ALWAYS = "always"
#: Values of *Publish when*, in the order the page lists them.
PUBLISH_WHEN = (PUBLISH_WHEN_TESTS_PASS, PUBLISH_WHEN_ALWAYS)
DEFAULT_PUBLISH_WHEN = PUBLISH_WHEN_TESTS_PASS

IF_LOOSER_PUBLISH_NOTIFY = "publish-notify"
IF_LOOSER_HOLD = "hold"
#: Values of *If the pact got looser*, in the order the page lists them.
IF_LOOSER = (IF_LOOSER_PUBLISH_NOTIFY, IF_LOOSER_HOLD)
DEFAULT_IF_LOOSER = IF_LOOSER_PUBLISH_NOTIFY

OUTCOME_PUBLISHED = "published"
OUTCOME_HELD = "held"
OUTCOME_SKIPPED = "skipped"

STATUS_HELD = "held"
STATUS_PUBLISHED = "published"
STATUS_DISCARDED = "discarded"
#: A held pact's statuses (apiome-db V463).
HELD_STATUSES = (STATUS_HELD, STATUS_PUBLISHED, STATUS_DISCARDED)


@dataclass(frozen=True)
class Policy:
    """What a recorded pact does next, for one mocked version and consumer.

    Attributes:
        publish_when: :data:`PUBLISH_WHEN_TESTS_PASS` or :data:`PUBLISH_WHEN_ALWAYS`.
        if_looser: :data:`IF_LOOSER_PUBLISH_NOTIFY` or :data:`IF_LOOSER_HOLD`.
    """

    publish_when: str = DEFAULT_PUBLISH_WHEN
    if_looser: str = DEFAULT_IF_LOOSER

    def __post_init__(self) -> None:
        """Refuse a value the database would refuse.

        Raises:
            ValueError: for an unknown ``publish_when`` or ``if_looser``.
        """
        if self.publish_when not in PUBLISH_WHEN:
            raise ValueError(f"publish_when must be one of {', '.join(PUBLISH_WHEN)}")
        if self.if_looser not in IF_LOOSER:
            raise ValueError(f"if_looser must be one of {', '.join(IF_LOOSER)}")


@dataclass(frozen=True)
class Decision:
    """What to do with one recorded pact.

    Attributes:
        outcome: :data:`OUTCOME_PUBLISHED`, :data:`OUTCOME_HELD` or :data:`OUTCOME_SKIPPED`.
        notify: Whether the owners are told (a looser pact published under ``publish-notify``).
        reason: One sentence saying why, for the CLI and the page.
    """

    outcome: str
    notify: bool
    reason: str


def _tests(exit_code: Optional[int]) -> str:
    return f"the tests failed (exit {exit_code})" if exit_code is not None else "the tests failed"


def decide(
    policy: Policy,
    *,
    tests_passed: bool,
    looser: bool,
    test_exit_code: Optional[int] = None,
) -> Decision:
    """Decide what happens to a recorded pact.

    The test result is checked first: under ``tests-pass`` a failed run publishes nothing, whatever
    the pact says. Then the "looser" rule: a pact that asks for less than the previous one is held
    under ``hold``, or published with the owners told under ``publish-notify``. Anything else is
    published.

    Args:
        policy: The setting of the mocked version and consumer.
        tests_passed: Whether the wrapped test command passed.
        looser: Whether the pact dropped an interaction or field the previous pact expected.
        test_exit_code: The command's exit code, for the sentence.

    Returns:
        The decision and why.
    """
    if not tests_passed and policy.publish_when == PUBLISH_WHEN_TESTS_PASS:
        return Decision(
            OUTCOME_SKIPPED,
            False,
            f"Not published: {_tests(test_exit_code)} and this mock publishes only when they pass.",
        )
    failed = "" if tests_passed else f" although {_tests(test_exit_code)} (this mock publishes always)"
    if looser and policy.if_looser == IF_LOOSER_HOLD:
        return Decision(
            OUTCOME_HELD,
            False,
            "Held for review: the pact asks for less than the previous one. Approve it to publish exactly this pact"
            f"{failed}.",
        )
    if looser:
        return Decision(
            OUTCOME_PUBLISHED,
            True,
            f"Published{failed}; it asks for less than the previous one, so the owners were told.",
        )
    return Decision(OUTCOME_PUBLISHED, False, f"Published{failed}.")


def change_label(changes: Optional[Mapping[str, Any]]) -> str:
    """One word for what changed since the previous pact, as the page's *Last run* line shows it.

    Args:
        changes: The diff (``added``, ``removed``, ``changed``, ``looser``), or ``None`` when there was
            no previous pact.

    Returns:
        ``first`` (no previous pact), ``looser``, ``changed`` or ``unchanged``.
    """
    if not changes:
        return "first"
    if changes.get("looser"):
        return "looser"
    if changes.get("added") or changes.get("removed") or changes.get("changed"):
        return "changed"
    return "unchanged"
