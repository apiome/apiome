"""The agreement template store — CAG-1.3 (#6977), the Contract Template Library.

Reads and writes ``apiome.agreement_template`` (V482).

* **Who sees what** — a workspace sees the built-in templates (``tenant_id IS NULL``) and its own
  custom ones, never another workspace's. Every read filters on that; a template id from another
  workspace is "not found".
* **Built-ins are read-only** — they are written by migrations. This store only inserts custom
  templates, always with the caller's tenant.
* **Limits** — a workspace keeps at most :data:`MAX_CUSTOM_TEMPLATES` custom templates, and names
  are unique within the workspace, case-insensitively (the database's unique index).

Reads take ``execute_query`` (``db.execute_query``); writes take ``db``.
"""

from __future__ import annotations

import json
from typing import Any, Callable, Dict, List, Optional, Tuple

from .agreement_template_model import AgreementTemplateContent, declared_placeholders
from .consumer_contract_store import ConsumerActor
from .revision_deprecation import is_uuid_string

__all__ = [
    "CODE_LIMIT_REACHED",
    "CODE_NAME_TAKEN",
    "CODE_NOT_FOUND",
    "MAX_CUSTOM_TEMPLATES",
    "MAX_LISTED",
    "TemplateConflictError",
    "TemplateNotFoundError",
    "create_template",
    "list_templates",
    "read_template",
    "template_content",
]

CODE_NOT_FOUND = "agreement_template_not_found"
CODE_NAME_TAKEN = "template_name_taken"
CODE_LIMIT_REACHED = "template_limit_reached"

#: The most custom templates one workspace keeps.
MAX_CUSTOM_TEMPLATES = 200
#: The most rows the list answers: every built-in and every custom template fit under it.
MAX_LISTED = 500

ExecuteQuery = Callable[[str, Tuple[Any, ...]], List[Dict[str, Any]]]


class TemplateNotFoundError(LookupError):
    """No such template visible to this workspace."""

    code = CODE_NOT_FOUND

    def __init__(self, message: str = "Template not found.") -> None:
        super().__init__(message)


class TemplateConflictError(ValueError):
    """The template cannot be saved: its name is taken, or the workspace has too many.

    Attributes:
        code: ``template_name_taken`` or ``template_limit_reached``.
    """

    def __init__(self, message: str, *, code: str) -> None:
        super().__init__(message)
        self.code = code


_COLUMNS = """
    t.id::text AS id, t.builtin, t.name, t.category, t.summary, t.title_template, t.description_template,
    t.parties_template, t.terms_template, t.legal_text, t.placeholders,
    t.source_agreement_id::text AS source_agreement_id,
    t.created_by_label, t.created_at, t.updated_at
"""

#: The rows a workspace sees.
_VISIBLE = "(t.tenant_id IS NULL OR t.tenant_id = %s::uuid)"


def template_content(template: Dict[str, Any]) -> AgreementTemplateContent:
    """A template as the model its content is checked and instantiated with.

    Args:
        template: A template as :func:`read_template` answers it.

    Returns:
        The content.
    """
    return AgreementTemplateContent.model_validate(
        {
            "title": template["title"],
            "description": template.get("description"),
            "parties": template["parties"],
            "terms": template["terms"],
            "legal_text": template.get("legal_text"),
            "placeholders": template["placeholders"],
        }
    )


def _out(row: Dict[str, Any]) -> Dict[str, Any]:
    """A template row as the API answers it."""
    return {
        "id": row["id"],
        "builtin": bool(row["builtin"]),
        "name": row["name"],
        "category": row["category"],
        "summary": row.get("summary"),
        "title": row["title_template"],
        "description": row.get("description_template"),
        "parties": row["parties_template"] or [],
        "terms": row["terms_template"] or [],
        "legal_text": row.get("legal_text"),
        "placeholders": row["placeholders"] or [],
        "source_agreement_id": row.get("source_agreement_id"),
        "created_by": row.get("created_by_label"),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def list_templates(
    execute_query: ExecuteQuery, tenant_id: str, *, category: Optional[str] = None
) -> List[Dict[str, Any]]:
    """The templates a workspace sees: built-ins first, then its own, each by name.

    Args:
        execute_query: ``db.execute_query``.
        tenant_id: The caller's tenant.
        category: Keep only this category.

    Returns:
        At most :data:`MAX_LISTED` templates (see :func:`_out`).
    """
    clauses = _VISIBLE
    params: List[Any] = [tenant_id]
    if category:
        clauses += " AND t.category = %s"
        params.append(category)
    params.append(MAX_LISTED)
    rows = execute_query(
        f"SELECT {_COLUMNS} FROM apiome.agreement_template t WHERE {clauses} "
        "ORDER BY t.builtin DESC, lower(t.name), t.id LIMIT %s",
        tuple(params),
    )
    return [_out(row) for row in rows]


def read_template(execute_query: ExecuteQuery, tenant_id: str, template_id: str) -> Dict[str, Any]:
    """One template the workspace sees.

    Args:
        execute_query: ``db.execute_query`` or a transaction twin.
        tenant_id: The caller's tenant.
        template_id: The template's id.

    Returns:
        The template (see :func:`_out`).

    Raises:
        TemplateNotFoundError: No such template, or another workspace's.
    """
    if not is_uuid_string(str(template_id)):
        raise TemplateNotFoundError()
    rows = execute_query(
        f"SELECT {_COLUMNS} FROM apiome.agreement_template t WHERE {_VISIBLE} AND t.id = %s::uuid",
        (tenant_id, template_id),
    )
    if not rows:
        raise TemplateNotFoundError()
    return _out(rows[0])


def _user_id(actor: ConsumerActor) -> Optional[str]:
    """The acting user's id when a person acted (an API key stores no user)."""
    if actor.kind != "user" or not actor.user_id or not is_uuid_string(str(actor.user_id)):
        return None
    return str(actor.user_id)


def create_template(
    db: Any,
    tenant_id: str,
    *,
    name: str,
    category: str,
    summary: Optional[str],
    content: AgreementTemplateContent,
    actor: ConsumerActor,
    source_agreement_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Save a custom template for a workspace.

    Args:
        db: The database (``_guarded_tx``).
        tenant_id: The caller's tenant.
        name: The template's name.
        category: Its category.
        summary: What it is for.
        content: Its content; every placeholder its text uses is declared on save.
        actor: Who saves it.
        source_agreement_id: The agreement it was saved from, if any.

    Returns:
        The template (see :func:`read_template`).

    Raises:
        TemplateConflictError: The name is taken in the workspace, or it has
            :data:`MAX_CUSTOM_TEMPLATES` already.
    """
    clean_name = name.strip()
    placeholders = [p.model_dump(exclude_none=True) for p in declared_placeholders(content)]

    def work(cursor: Any) -> Dict[str, Any]:
        # Serialize this workspace's template writes so the count and name checks hold.
        cursor.execute("SELECT pg_advisory_xact_lock(hashtext('agreement_template:' || %s))", (tenant_id,))
        cursor.execute(
            "SELECT count(*) AS n, bool_or(lower(name) = lower(%s)) AS taken "
            "FROM apiome.agreement_template WHERE tenant_id = %s::uuid",
            (clean_name, tenant_id),
        )
        row = dict(cursor.fetchone())
        if row.get("taken"):
            raise TemplateConflictError(
                f"This workspace already has a template named {clean_name!r}.", code=CODE_NAME_TAKEN
            )
        if int(row.get("n") or 0) >= MAX_CUSTOM_TEMPLATES:
            raise TemplateConflictError(
                f"A workspace keeps at most {MAX_CUSTOM_TEMPLATES} custom templates.", code=CODE_LIMIT_REACHED
            )
        cursor.execute(
            """
            INSERT INTO apiome.agreement_template
              (tenant_id, builtin, name, category, summary, title_template, description_template,
               parties_template, terms_template, legal_text, placeholders, source_agreement_id,
               created_by, created_by_label)
            VALUES (%s::uuid, false, %s, %s, %s, %s, %s, %s::jsonb, %s::jsonb, %s, %s::jsonb, %s::uuid, %s::uuid, %s)
            RETURNING id::text AS id
            """,
            (
                tenant_id,
                clean_name,
                category,
                (summary or "").strip() or None,
                content.title.strip(),
                content.description,
                json.dumps([party.model_dump(exclude_none=True) for party in content.parties]),
                json.dumps([term.model_dump(exclude_none=True) for term in content.terms]),
                (content.legal_text or "").strip() or None,
                json.dumps(placeholders),
                source_agreement_id,
                _user_id(actor),
                actor.label or "unknown",
            ),
        )
        template_id = dict(cursor.fetchone())["id"]
        cursor.execute(
            f"SELECT {_COLUMNS} FROM apiome.agreement_template t WHERE t.id = %s::uuid",
            (template_id,),
        )
        return _out(dict(cursor.fetchone()))

    return db._guarded_tx(work)
