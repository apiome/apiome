"""Format maturity — which formats Apiome promises, and which it labels honestly (FMT-1, #8017).

Every format in the registry used to report ``Ready``, which reads as *fully tested*. ``Ready``
only ever meant that the toolchain a format needs is present in this deployment; it never said
that an import, an export and a re-import of that format agree. One developer cannot validate
round-trip fidelity for about a hundred formats, so the product promises a small, tested core and
labels the rest as what they are.

That promise is this enum. Every import adapter declares one value as its
:attr:`~app.import_source.ImportSource.maturity` class attribute, and
:func:`~app.import_source.register_import_source` refuses an adapter that does not.

* :attr:`FormatMaturity.STABLE` — the format has a round-trip test in CI over its import corpus:
  import, export, re-import, compare (``tests/test_stable_format_roundtrip.py``). Promoting a
  format to stable means adding it to that test; a stable adapter the test does not cover fails
  CI.
* :attr:`FormatMaturity.BETA` — everything else. The adapter works and is shipped, but its
  round-trip fidelity is not gated.

Maturity is deliberately a **separate field** from runtime availability (the ``Runtime`` column
of the supported-formats page, ``available`` in the API): a stable format can be unavailable in a
deployment that lacks its toolchain, and a beta format can be ready to run. The two answer
different questions and are never folded into one value.
"""

from __future__ import annotations

from enum import Enum

__all__ = ["FormatMaturity"]


class FormatMaturity(str, Enum):
    """How far Apiome stands behind a format's round-trip fidelity.

    The value is part of the public contract: it is served by ``GET /v1/import/sources`` and
    ``GET /v1/formats/matrix``, counted in ``docs/format-counts.json`` and shown in the
    **Maturity** column of the generated supported-formats page.
    """

    #: Round-trip tested in CI over the format's import corpus. A promise.
    STABLE = "stable"
    #: Shipped and usable, but its round-trip fidelity is not gated by CI. A label, not a promise.
    BETA = "beta"
