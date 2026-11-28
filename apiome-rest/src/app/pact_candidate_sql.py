"""The SQL that reads a provider's pact publications for consumer-version selectors.

Kept apart from :mod:`app.pact_publication_store` so the hosted mock can read the same rows for a
pact stub (PFX-9.7, #7325) without importing the REST database layer. The placeholders are
``%s`` (psycopg 2 and 3 alike) and rows are read by column name.
"""

from __future__ import annotations

from typing import Any, List

from .pact_selectors import PactCandidate

__all__ = ["CANDIDATE_SELECT", "PACT_CONTENT_SELECT", "candidates_from_rows"]

#: The provider's publications, without content: what consumer-version selectors are applied to.
CANDIDATE_SELECT = """
    SELECT c.id::text AS consumer_id, c.slug AS consumer_slug, c.name AS consumer_name,
           c.main_branch AS consumer_main_branch,
           v.id::text AS version_id, v.number AS version_number, v.seq AS version_seq, pv.sha,
           p.created_at AS published_at,
           COALESCE(
               (SELECT array_agg(b.name ORDER BY b.name)
                FROM apiome.pacticipant_branch_version bv
                JOIN apiome.pacticipant_branch b ON b.id = bv.branch_id AND b.pacticipant_id = bv.pacticipant_id
                WHERE bv.version_id = v.id AND bv.pacticipant_id = v.pacticipant_id),
               ARRAY[]::text[]) AS branches,
           COALESCE(
               (SELECT array_agg(t.name ORDER BY t.name)
                FROM apiome.pacticipant_version_tag t
                WHERE t.version_id = v.id AND t.pacticipant_id = v.pacticipant_id),
               ARRAY[]::text[]) AS tags,
           COALESCE(
               (SELECT array_agg(DISTINCT e.name::text ORDER BY e.name::text)
                FROM apiome.deployed_version d
                JOIN apiome.pact_environment e ON e.id = d.environment_id AND e.tenant_id = d.tenant_id
                WHERE d.version_id = v.id AND d.pacticipant_id = v.pacticipant_id AND d.currently_deployed),
               ARRAY[]::text[]) AS deployed_to,
           COALESCE(
               (SELECT array_agg(e.name::text ORDER BY e.name::text)
                FROM apiome.released_version r
                JOIN apiome.pact_environment e ON e.id = r.environment_id AND e.tenant_id = r.tenant_id
                WHERE r.version_id = v.id AND r.pacticipant_id = v.pacticipant_id AND r.currently_supported),
               ARRAY[]::text[]) AS released_in
    FROM apiome.pact_publication p
    JOIN apiome.pact_version pv ON pv.id = p.pact_version_id
    JOIN apiome.pacticipant_version v ON v.id = p.consumer_version_id
    JOIN apiome.pacticipant c ON c.id = p.consumer_id
    WHERE p.provider_id = %s::uuid AND v.deleted_at IS NULL AND c.deleted_at IS NULL
    ORDER BY v.seq
"""


#: The content of the chosen pacts of one provider, by ``(consumer id, sha)``: ``(provider id, [sha…])``.
PACT_CONTENT_SELECT = """
    SELECT pv.consumer_id::text AS consumer_id, pv.sha, pv.content
    FROM apiome.pact_version pv
    WHERE pv.provider_id = %s::uuid AND pv.sha = ANY(%s::text[])
"""


def candidates_from_rows(rows: Any) -> List[PactCandidate]:
    """Build :class:`~app.pact_selectors.PactCandidate` records from :data:`CANDIDATE_SELECT` rows."""
    return [
        PactCandidate(
            consumer_id=row["consumer_id"],
            consumer_slug=row["consumer_slug"],
            consumer_name=row["consumer_name"],
            consumer_main_branch=row.get("consumer_main_branch"),
            version_id=row["version_id"],
            version_number=row["version_number"],
            version_seq=int(row["version_seq"]),
            sha=row["sha"],
            branches=tuple(row.get("branches") or ()),
            tags=tuple(row.get("tags") or ()),
            deployed_to=tuple(row.get("deployed_to") or ()),
            released_in=tuple(row.get("released_in") or ()),
            published_at=row.get("published_at"),
        )
        for row in rows or []
    ]
