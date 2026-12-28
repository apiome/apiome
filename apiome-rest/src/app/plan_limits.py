"""The plan's limits on projects and API Library items (REL-24, #8118).

A plan belongs to a person and allows a number of projects (``max_projects``) and, counted on their
own, a number of API Library items (``max_library_items``). One database function decides,
``apiome.plan_item_room`` (V518); apiome-ui calls the same one.

It is asked twice:

* :func:`claim_room` — inside the transaction that adds the row. This is the authority: the function
  holds the count still until that transaction ends, so two imports at one moment cannot both take
  the last place. :meth:`app.database.Database.create_project` calls it, and so does a restore.
* :func:`refuse_import_without_room` — before an import is queued, so one that has no room is refused
  before anything is parsed, stored or fetched. It only looks: the claim decides again later.

Only adding is refused. A new version of something that exists never asks, and an account over a
limit keeps everything it has.
"""

from __future__ import annotations

import logging
from typing import Any, Dict, Mapping, Optional, Set, Tuple

from fastapi import HTTPException

from .intake_error_taxonomy import descriptor_for

__all__ = [
    "PLAN_LIMIT_REACHED",
    "PendingAdditions",
    "PlanLimitReached",
    "claim_room",
    "plan_limit_message",
    "refuse_import_without_room",
]

logger = logging.getLogger(__name__)

#: The taxonomy code of a refusal (:mod:`app.intake_error_taxonomy`).
PLAN_LIMIT_REACHED = "PLAN_LIMIT_REACHED"

#: ``(tenant, user, library item, claim)`` → the plan, what is used, what it allows, and the verdict.
PLAN_ITEM_ROOM_SQL = (
    "SELECT plan_code, used, allowed, has_room FROM apiome.plan_item_room(%s::uuid, %s::uuid, %s, %s)"
)

#: What the imports queued so far by one request will add: ``(library item, slug)``. A batch passes
#: one set for all its items, so its sixth new project is refused although none is written yet.
PendingAdditions = Set[Tuple[bool, str]]


def _counted(n: int, noun: str) -> str:
    """``1 project``, ``5 projects``."""
    return f"{n} {noun}{'' if n == 1 else 's'}"


def plan_limit_message(*, library_item: bool, plan: str, used: int, allowed: int) -> str:
    """Word a refusal. apiome-ui words it the same (``lib/db/plan-entitlements.ts``).

    Args:
        library_item: Whether a library item was refused, rather than a project.
        plan: The plan's code (``free``, ``paid``, …).
        used: How many of the kind the person has.
        allowed: How many the plan allows.

    Returns:
        How many are used, how many the plan allows, what is not counted, and what to do.
    """
    noun = "API Library item" if library_item else "project"
    not_counted = (
        "Projects are not counted."
        if library_item
        else "The sample project and API Library items are not counted."
    )
    return (
        f"You have {_counted(used, noun)}, and your {plan} plan allows {allowed}. {not_counted} "
        f"Delete a {'library item' if library_item else 'project'} you no longer need, "
        "or upgrade your plan, to add another."
    )


class PlanLimitReached(Exception):
    """The plan has no room for another project or library item.

    Raised as an ordinary exception so that syncs and jobs can report it; a route that lets it
    through answers ``403`` (the handler in :mod:`app.main`).

    Attributes:
        code: :data:`PLAN_LIMIT_REACHED`.
        message: The refusal, worded by :func:`plan_limit_message`.
    """

    code = PLAN_LIMIT_REACHED

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message

    def as_detail(self) -> Dict[str, Any]:
        """The typed error body, shaped like every other import refusal."""
        descriptor = descriptor_for(self.code)
        assert descriptor is not None  # a registered taxonomy code
        return {
            "code": self.code,
            "category": descriptor.category.value,
            "message": self.message,
            "remediation": descriptor.remediation,
            "retriable": descriptor.retriable,
        }

    def as_http_exception(self) -> HTTPException:
        """This refusal as the ``403`` a REST route answers."""
        return HTTPException(status_code=403, detail=self.as_detail())


def _refuse_unless_room(row: Optional[Mapping[str, Any]], *, library_item: bool, pending: int = 0) -> None:
    """Raise when ``plan_item_room`` found no room, or none beside ``pending`` more rows."""
    if row is None or row["allowed"] < 0:
        return
    used, allowed = int(row["used"]) + pending, int(row["allowed"])
    if used >= allowed:
        raise PlanLimitReached(
            plan_limit_message(library_item=library_item, plan=str(row["plan_code"]), used=used, allowed=allowed)
        )


def claim_room(cursor: Any, *, tenant_id: str, user_id: Optional[str], library_item: bool) -> None:
    """Refuse unless the person's plan has room for one more, inside the caller's transaction.

    The room is held until that transaction ends, so the caller must add the row in it.

    Args:
        cursor: A cursor of the transaction that adds the row.
        tenant_id: The workspace it is added to.
        user_id: Whose plan applies: the person adding it.
        library_item: A library item (``publishable = false``) rather than a project.

    Raises:
        PlanLimitReached: There is no room.
    """
    cursor.execute(PLAN_ITEM_ROOM_SQL, (tenant_id, user_id or None, library_item, True))
    _refuse_unless_room(cursor.fetchone(), library_item=library_item)


def _adds(
    db: Any, tenant_id: str, metadata: Mapping[str, Any], filename: Optional[str], force_library: bool
) -> Optional[Tuple[bool, str]]:
    """What an import would add, as far as its request says.

    Follows the importers: OpenAPI, Swagger and Arazzo become a project, or a version of the live
    project that has the slug; every other format becomes a library item, or a version of the live
    library item that has the slug; a JSON Schema imported as types adds neither.

    Args:
        db: The database handle.
        tenant_id: The importing workspace.
        metadata: The start request's metadata.
        filename: The document's file name, when known.
        force_library: The import lands in the API Library whatever its format.

    Returns:
        ``(library item, slug)``, or ``None`` when the import adds neither.
    """
    from .import_routing import AS_CURRENT_TARGETS, is_json_schema_format
    from .import_source_pipeline import _normalize_import_project_slug
    from .spec_import_engine import _resolve_inprocess_adapter

    options = metadata.get("options") or {}
    if metadata.get("existing_project_id") or options.get("dry_run"):
        return None
    adapter = _resolve_inprocess_adapter({"metadata": metadata})
    project = metadata.get("project") or {}
    slug = str(project.get("slug") or "").strip()
    if adapter is None and not force_library:
        slug = slug.lower()
        return None if slug and db.get_project_by_slug(slug, tenant_id) else (False, slug)
    if adapter is not None and not force_library:
        target = str(options.get("import_target") or "").strip().lower()
        if adapter.preview_only or (is_json_schema_format(adapter.key) and target in AS_CURRENT_TARGETS):
            return None
    slug = _normalize_import_project_slug(slug, str(project.get("name") or filename or "Imported source").strip())
    existing = db.get_project_by_slug(slug, tenant_id)
    return None if existing and not existing.get("publishable") else (True, slug)


def refuse_import_without_room(
    *,
    tenant_id: str,
    user_id: Optional[str],
    metadata: Mapping[str, Any],
    filename: Optional[str] = None,
    force_library: bool = False,
    pending: Optional[PendingAdditions] = None,
) -> None:
    """Refuse an import that would add something the plan has no room for, before it is queued.

    Blocking (it reads the database): call it from a thread, never the event loop. A failure to
    look is logged and lets the import through, because :func:`claim_room` decides again when the
    row is added.

    Args:
        tenant_id: The importing workspace.
        user_id: Whose plan applies: the person the import is made for.
        metadata: The start request's metadata.
        filename: The document's file name, when known.
        force_library: The import always lands in the API Library, OpenAPI included (an API source,
            a live refresh, a repository scan).
        pending: What earlier items of the same batch will add; this import's addition is noted in
            it when there is room.

    Raises:
        PlanLimitReached: There is no room.
    """
    from .database import db

    try:
        adds = _adds(db, tenant_id, metadata, filename, force_library)
        if adds is None or (pending is not None and adds in pending):
            return
        rows = db.execute_query(PLAN_ITEM_ROOM_SQL, (tenant_id, user_id or None, adds[0], False))
    except Exception:  # noqa: BLE001 - the claim made with the row is the authority
        logger.warning("plan room could not be read before an import tenant_id=%s", tenant_id, exc_info=True)
        return
    earlier = sum(1 for library, _slug in pending or () if library == adds[0])
    _refuse_unless_room(rows[0] if rows else None, library_item=adds[0], pending=earlier)
    if pending is not None:
        pending.add(adds)
