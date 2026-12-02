"""A spec or workflow sent with a check instead of named by reference — SCT-5.7 (#7402).

During development the spec that matters is the one in the working tree, not yet imported. A
check (``POST …/contracts/check``) or a trace check (``…/check-trace``) can carry that file in its
body; :mod:`app.contract_local_spec` normalizes it in memory and checks against it. Nothing is
stored.

One file travels as text (``content``). A spec split across files — relative ``$ref`` values into
sibling files, an Arazzo document with the OpenAPI files it names — travels as a zip or tar archive
(``archive``, base64), unpacked by the import's archive intake (:mod:`app.archive_intake`) under its
sandbox limits; ``root`` names the root member when the archive holds several candidates.

This module only holds the request model, so both check services can import it without importing
each other.
"""

from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator

__all__ = ["LocalDocument"]


class LocalDocument(BaseModel):
    """A spec (or Arazzo workflow) document sent with the request.

    Attributes:
        name: The file's name, as the developer knows it (``openapi.yaml``); it labels the report
            and its messages.
        content: The text of a one-file document (JSON or YAML).
        archive: A base64 zip or tar(.gz) archive of a multi-file document.
        root: The root member inside ``archive``; detected when left out.
    """

    model_config = ConfigDict(extra="forbid")

    name: str = Field(
        min_length=1,
        max_length=255,
        description="The file's name (`openapi.yaml`); labels the report.",
        examples=["openapi.yaml"],
    )
    content: Optional[str] = Field(
        default=None, description="The document's text (JSON or YAML). Exactly one of `content` and `archive`."
    )
    archive: Optional[str] = Field(
        default=None,
        description="A base64 zip or tar(.gz) archive of a document split across files (relative `$ref`s).",
    )
    root: Optional[str] = Field(
        default=None,
        min_length=1,
        max_length=1000,
        description="The root member of `archive` (`api/openapi.yaml`); detected when left out.",
    )

    @model_validator(mode="after")
    def _one_source(self) -> "LocalDocument":
        """Exactly one of ``content`` and ``archive``; ``root`` only with ``archive``."""
        if (self.content is None) == (self.archive is None):
            raise ValueError("send exactly one of `content` (one file's text) and `archive` (base64 zip or tar)")
        if self.root is not None and self.archive is None:
            raise ValueError("`root` names a member of `archive`; leave it out with `content`")
        return self
