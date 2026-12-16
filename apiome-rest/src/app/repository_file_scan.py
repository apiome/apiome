"""
Background processing for tenant_repository_file_scan_jobs.

Fetches the default-branch Git tree from GitHub (public or via linked-account token),
persists paths to apiome.tenant_repository_files, then marks the repository ready.

Large monorepos (REPO-2.5, #2766) are walked in bounded, resumable passes:

* entries stream to the database in chunks of at most
  ``repository_scan_budget.MAX_WALK_CHUNK_SIZE`` (1000) instead of one in-memory
  list per branch;
* each pass runs under a per-tenant wall-clock budget (default 5 min) and stores a
  resume cursor when it runs out, so the next pass continues where it stopped;
* a transient provider failure (network error, 429, 5xx) also stores the cursor and
  re-queues the job rather than discarding the walk; and
* when GitHub reports the ``recursive=1`` Trees response ``truncated`` — the
  provider's own signal that the repository is too large for one call — the walk
  falls back to a per-directory breadth-first descent using the non-recursive
  Trees primitive, which is both bounded and resumable.

**Lost scans are taken back** (#7538): a job left ``running`` by a worker that stopped is
re-queued (or failed, with nothing to resume from) once its lease — the tenant's scan budget plus
``APIOME_REPOSITORY_FILE_SCAN_LEASE_MARGIN_SECONDS`` — runs out
(:func:`reclaim_lost_repository_file_scan_jobs`), so it no longer blocks its branch's webhook scans.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Sequence, Tuple
from urllib.parse import quote

import httpx

from .database import Database
from .repository_scan_budget import (
    WALK_MODE_RECURSIVE,
    WALK_MODE_SPARSE,
    ScanBudget,
    ScanCursor,
    TransientScanError,
    is_cursor_expired,
    resolve_chunk_size,
    resolve_scan_budget_seconds,
    should_abandon_cursor,
)
from .repository_scan_ignore import ScanIgnoreRules, load_scan_ignore_rules
from .repository_validation import parse_github_owner_repo_from_url, parse_owner_repo_slash

_logger = logging.getLogger(__name__)

UA = "Apiome-RepositoryFileScan/1.0"
_HTTP_TIMEOUT = httpx.Timeout(90.0, connect=20.0)

#: HTTP statuses worth resuming from rather than failing the scan outright.
_TRANSIENT_STATUSES = frozenset({408, 425, 429, 500, 502, 503, 504})


def detected_kind_from_path(path: str) -> Optional[str]:
    """Filename-only classification (Repository Store README / mockups)."""
    raw = path.strip()
    if not raw:
        return None
    lower = raw.lower()
    base = lower.rsplit("/", 1)[-1]

    if re.search(r"/schema\.prisma$|(^|/)schema\.prisma$", lower):
        return "prisma-candidate"
    if base in ("postman_collection.json",) or base.endswith(".postman.json"):
        return "postman-candidate"
    if "openapi" in base and (base.endswith(".yaml") or base.endswith(".yml") or base.endswith(".json")):
        return "openapi-candidate"
    if "swagger" in base and (base.endswith(".yaml") or base.endswith(".yml") or base.endswith(".json")):
        return "openapi-candidate"
    if "arazzo" in base and (base.endswith(".yaml") or base.endswith(".yml") or base.endswith(".json")):
        return "arazzo-candidate"
    if ".arazzo.yaml" in base or ".arazzo.yml" in lower:
        return "arazzo-candidate"
    if "asyncapi" in base and (base.endswith(".yaml") or base.endswith(".yml") or base.endswith(".json")):
        return "asyncapi-candidate"
    if base.endswith(".proto"):
        return "protobuf-candidate"
    if base.endswith(".avsc"):
        return "avro-candidate"
    if base.endswith(".graphql") or base.endswith(".gql"):
        return "graphql-candidate"
    if base.endswith(".dbml"):
        return "dbml-candidate"
    if base.endswith(".sql") or base.endswith(".ddl"):
        return "sql-ddl-candidate"
    if "/schemas/" in lower and base.endswith(".json"):
        return "json-candidate"
    if base.endswith(".schema.json"):
        return "json-candidate"
    if base.endswith(".yaml") or base.endswith(".yml"):
        return "yaml-candidate"
    if base.endswith(".json"):
        return "json-candidate"
    return None


def json_schema_shaped_path(path: str) -> bool:
    """Whether a ``.json`` path carries a JSON-Schema-shaped *name*.

    ``detected_kind_from_path`` collapses every ``.json`` file to ``json-candidate``,
    so the kind alone cannot tell a schema from a ``package.json``. This is the
    filename-only tiebreak used to decide importability: the same two shapes the
    ``json_schema`` browser preset advertises — a ``*.schema.json`` basename, or a
    ``.json`` under a ``schemas/`` directory (at any depth, including the root).

    Kept in lockstep with the SQL mirror in
    ``Database.tenant_repository_files_stats_and_page`` (``importable_sql``) so the
    stored per-file counts and the live browser filter agree.
    """
    lower = (path or "").strip().lower().replace("\\", "/")
    if not lower.endswith(".json"):
        return False
    if lower.rsplit("/", 1)[-1].endswith(".schema.json"):
        return True
    return "/schemas/" in lower or lower.startswith("schemas/")


def _importable_hint(kind: Optional[str], path: str = "") -> bool:
    if not kind:
        return False
    k = kind.lower()
    if any(
        k.startswith(p)
        for p in (
            "openapi",
            "arazzo",
            "asyncapi",
            "graphql",
            "protobuf",
            "postman",
            "prisma",
            "sql-ddl",
            "avro",
            "dbml",
        )
    ):
        return True
    # JSON Schema is a first-class import source (``json-schema`` in
    # ``import_pipeline._DETECTORS``), but it shares the generic ``json-candidate``
    # kind with config/lockfiles — so admit it on the filename shape only.
    return k.startswith("json") and json_schema_shaped_path(path)


def _github_owner_repo(repo_row: Dict[str, Any]) -> Tuple[str, str]:
    clone = str(repo_row.get("clone_url") or "")
    parts = parse_github_owner_repo_from_url(clone)
    if parts:
        return parts
    full = (repo_row.get("repository_full_name") or "").strip()
    pr = parse_owner_repo_slash(full)
    if pr:
        return pr
    raise ValueError("could not resolve GitHub owner/repo from repository row")


def _github_headers(access_token: Optional[str]) -> Dict[str, str]:
    """Build the GitHub REST headers used by every walk request."""
    headers: Dict[str, str] = {
        "User-Agent": UA,
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"
    return headers


def _get_github_json(
    client: httpx.Client, url: str, headers: Dict[str, str], *, what: str
) -> Dict[str, Any]:
    """GET a GitHub JSON document, classifying failures as transient or fatal.

    Args:
        client: The open HTTP client for this pass.
        url: Fully-qualified GitHub API URL.
        headers: Request headers from :func:`_github_headers`.
        what: Short label for the resource, used in error messages.

    Returns:
        The decoded JSON object (an empty mapping when the body is not an object).

    Raises:
        TransientScanError: On a network error or a retryable status (timeouts,
            429 rate limiting, 5xx). The caller stores its cursor and resumes.
        ValueError: On any other non-200 status — a fatal scan error.
    """
    try:
        resp = client.get(url, headers=headers)
    except httpx.HTTPError as exc:
        raise TransientScanError(f"GitHub {what} request failed: {exc}") from exc

    if resp.status_code in _TRANSIENT_STATUSES:
        raise TransientScanError(f"GitHub {what} API error: HTTP {resp.status_code}")
    if resp.status_code == 404:
        raise ValueError(f"GitHub {what} not found")
    if resp.status_code != 200:
        raise ValueError(f"GitHub {what} API error: HTTP {resp.status_code}")

    payload = resp.json()
    return payload if isinstance(payload, dict) else {}


def _start_cursor_for_branch(
    client: httpx.Client, headers: Dict[str, str], owner_q: str, repo_q: str, branch: str
) -> ScanCursor:
    """Resolve a branch's root tree and tip recency into a fresh walk cursor.

    Pinning the tree SHA here is what makes a resumed pass consistent: later passes
    keep walking the same snapshot even if the branch moves underneath them.

    The branch tip commit recency (RAR-2.1) is captured at the same time — the
    branch API already returns the tip commit SHA and its committed-at date — so
    every entry written across every pass carries the same comparable "newer-than"
    anchor. Granularity is branch-tip (one value per scan), which the newer-than
    comparator (RAR-2.2) pairs with content-checksum idempotency.

    Args:
        client: The open HTTP client for this pass.
        headers: Request headers from :func:`_github_headers`.
        owner_q: URL-quoted repository owner.
        repo_q: URL-quoted repository name.
        branch: The branch to walk (quoted internally).

    Returns:
        A fresh :class:`ScanCursor` in ``recursive`` mode at offset 0.

    Raises:
        ValueError: When the branch is missing or carries no tree SHA.
        TransientScanError: On a retryable provider failure.
    """
    branch_q = quote(branch, safe="")
    try:
        payload = _get_github_json(
            client,
            f"https://api.github.com/repos/{owner_q}/{repo_q}/branches/{branch_q}",
            headers,
            what="branches",
        )
    except ValueError as exc:
        if "not found" in str(exc):
            raise ValueError(f"GitHub branch not found: {branch}") from exc
        raise

    tip = payload.get("commit") if isinstance(payload.get("commit"), dict) else {}
    inner = tip.get("commit") if isinstance(tip.get("commit"), dict) else {}
    tree_obj = inner.get("tree") if isinstance(inner.get("tree"), dict) else None
    tree_sha = tree_obj.get("sha") if tree_obj else None
    if not tree_sha:
        raise ValueError("GitHub response missing tree sha for branch")

    committer = inner.get("committer") if isinstance(inner.get("committer"), dict) else {}
    return ScanCursor(
        tree_sha=str(tree_sha),
        mode=WALK_MODE_RECURSIVE,
        tip_commit_sha=str(tip.get("sha") or "")[:64] or None,
        tip_committed_at=(committer.get("date") or "").strip() or None,
    )


def _blob_entry(entry: Dict[str, Any], path: str, cursor: ScanCursor) -> Dict[str, Any]:
    """Convert one GitHub tree blob into an indexable file row.

    Args:
        entry: The raw ``tree[]`` element from the GitHub Trees API.
        path: The blob's repository-relative path (already prefixed in sparse mode).
        cursor: The walk cursor supplying the branch-tip recency anchors.

    Returns:
        The mapping consumed by ``Database.append_tenant_repository_files``.
    """
    name = path.rsplit("/", 1)[-1]
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if len(ext) > 64:
        ext = ext[:64]

    raw_sz = entry.get("size")
    size_i: Optional[int] = None
    if isinstance(raw_sz, int):
        size_i = raw_sz
    elif isinstance(raw_sz, float) and raw_sz == int(raw_sz):
        size_i = int(raw_sz)
    elif isinstance(raw_sz, str) and raw_sz.isdigit():
        size_i = int(raw_sz)

    return {
        "path": path,
        "name": name[:512] if len(name) > 512 else name,
        "ext": ext or None,
        "size_bytes": size_i,
        "blob_sha": str(entry.get("sha") or "")[:64] or None,
        "detected_kind": detected_kind_from_path(path),
        "commit_sha": cursor.tip_commit_sha,
        "committed_at": cursor.tip_committed_at,
    }


class WalkOutcome(NamedTuple):
    """Result of one bounded walk pass (REPO-2.5).

    Attributes:
        completed: True when the whole tree was walked; False when the pass
            stopped on its wall-clock budget and must be resumed.
        cursor: The position to resume from when ``completed`` is False; None when
            the walk finished.
        truncated_prefixes: Directories GitHub itself reported as truncated, so a
            necessarily incomplete index is visible rather than silent.
        files_skipped_by_ignore: Blobs skipped on an ignore rule so far in this walk,
            across every pass (REPO-2.2).
        directories_skipped_by_ignore: Sub-trees the sparse walk never listed because an
            ignore rule covers them, across every pass (REPO-2.2).
    """

    completed: bool
    cursor: Optional[ScanCursor]
    truncated_prefixes: List[str]
    files_skipped_by_ignore: int = 0
    directories_skipped_by_ignore: int = 0


def walk_github_tree_in_chunks(
    owner: str,
    repo: str,
    branch: str,
    access_token: Optional[str],
    *,
    on_chunk: Callable[[List[Dict[str, Any]]], None],
    cursor: Optional[ScanCursor] = None,
    budget: Optional[ScanBudget] = None,
    chunk_size: int = 0,
    ignore: Optional[ScanIgnoreRules] = None,
) -> WalkOutcome:
    """Walk a branch's Git tree, streaming entries to ``on_chunk`` (REPO-2.5).

    Two walk modes, chosen from the provider's own size signal:

    * ``recursive`` — one ``git/trees/{sha}?recursive=1`` call. Used first because
      it is a single request. A resumed pass re-issues it and skips
      ``cursor.emitted`` blobs; the pinned tree SHA makes that offset stable.
    * ``sparse`` — entered when GitHub answers ``truncated: true`` (the repository
      is too large for one call). The walk descends directory by directory with
      the non-recursive Trees primitive, keeping only a queue of unvisited
      sub-trees in memory. This is the mode that makes a >25k-entry monorepo
      walkable at all, and its queue *is* the resume position.

    Memory is bounded in both modes: at most ``chunk_size`` entries are buffered
    before being handed to ``on_chunk``.

    The budget is only checked at a safe resume point — a chunk boundary in
    recursive mode, a directory boundary in sparse mode — so a paused pass never
    loses entries it has already read but not written.

    Ignore rules (REPO-2.2) drop files before they reach ``on_chunk`` and are counted in
    ``files_skipped_by_ignore``. In sparse mode a directory an ignore rule fully covers is
    never listed at all — that is where the provider calls are saved — and is counted in
    ``directories_skipped_by_ignore``; its files are not counted, since they were never read.

    Args:
        owner: GitHub repository owner.
        repo: GitHub repository name.
        branch: The branch to walk. Ignored when ``cursor`` is supplied, since the
            cursor pins the tree the earlier pass started on.
        access_token: OAuth token for private repositories, or None.
        on_chunk: Sink invoked with each chunk of at most ``chunk_size`` entries.
            It must be idempotent per path: a pass that dies after writing but
            before its cursor is stored re-emits its last chunk.
        cursor: Resume position from a previous pass, or None to start fresh.
        budget: Wall-clock budget for this pass; None (or an unbounded budget)
            walks to completion.
        chunk_size: Requested entries per chunk; clamped to at most 1000 by
            :func:`repository_scan_budget.resolve_chunk_size`.
        ignore: Include / exclude rules; None indexes every blob.

    Returns:
        A :class:`WalkOutcome`.

    Raises:
        TransientScanError: On a retryable provider failure. ``exc.cursor`` holds
            the position covering everything already handed to ``on_chunk``.
        ValueError: On a fatal provider error (missing branch, bad status).
    """
    limit = resolve_chunk_size(chunk_size)
    headers = _github_headers(access_token)
    owner_q = quote(owner, safe="")
    repo_q = quote(repo, safe="")

    buffer: List[Dict[str, Any]] = []

    with httpx.Client(timeout=_HTTP_TIMEOUT) as client:
        state = cursor
        if state is None:
            state = _start_cursor_for_branch(client, headers, owner_q, repo_q, branch)

        def flush() -> None:
            """Hand the buffered entries to the sink and advance the cursor."""
            nonlocal buffer
            if not buffer:
                return
            on_chunk(buffer)
            state.emitted += len(buffer)
            buffer = []

        def outcome(completed: bool) -> WalkOutcome:
            """Report the walk's result with its ignore counters."""
            return WalkOutcome(
                completed=completed,
                cursor=None if completed else state,
                truncated_prefixes=state.truncated_prefixes,
                files_skipped_by_ignore=state.files_skipped_by_ignore,
                directories_skipped_by_ignore=state.directories_skipped_by_ignore,
            )

        def paused() -> WalkOutcome:
            """Flush what is buffered and report a resumable stop."""
            flush()
            return outcome(False)

        try:
            if state.mode == WALK_MODE_RECURSIVE:
                payload = _get_github_json(
                    client,
                    f"https://api.github.com/repos/{owner_q}/{repo_q}/git/trees/{state.tree_sha}?recursive=1",
                    headers,
                    what="tree",
                )
                if payload.get("truncated"):
                    # Provider-side sparse-tree signal: fall back to the bounded
                    # per-directory descent, restarting the emit counter. Re-emitted
                    # paths are absorbed by the sink's upsert.
                    _logger.info(
                        "repository tree truncated; switching to sparse walk owner=%s repo=%s branch=%s",
                        owner,
                        repo,
                        branch,
                    )
                    state.mode = WALK_MODE_SPARSE
                    state.pending = [{"sha": state.tree_sha, "prefix": ""}]
                    state.emitted = 0
                    state.files_skipped_by_ignore = 0
                    state.directories_skipped_by_ignore = 0
                else:
                    # Every blob seen so far was either emitted or skipped on an ignore
                    # rule, so together they are the resume offset.
                    skip = state.emitted + state.files_skipped_by_ignore
                    seen = 0
                    for raw in payload.get("tree") or []:
                        if not isinstance(raw, dict) or raw.get("type") != "blob":
                            continue
                        path = str(raw.get("path") or "")
                        if not path:
                            continue
                        seen += 1
                        if seen <= skip:
                            continue
                        if ignore is not None and ignore.ignores_file(path):
                            state.files_skipped_by_ignore += 1
                            continue
                        buffer.append(_blob_entry(raw, path, state))
                        if len(buffer) >= limit:
                            flush()
                            if budget is not None and budget.exhausted():
                                return paused()
                    flush()
                    return outcome(True)

            # Sparse mode: breadth-first descent, one directory per request.
            while state.pending:
                if budget is not None and budget.exhausted():
                    return paused()

                node = state.pending[0]
                payload = _get_github_json(
                    client,
                    f"https://api.github.com/repos/{owner_q}/{repo_q}/git/trees/{node['sha']}",
                    headers,
                    what="tree",
                )
                # Only drop the directory once its listing is safely in hand, so a
                # transient failure resumes on the same directory.
                state.pending.pop(0)

                prefix = node.get("prefix") or ""
                if payload.get("truncated") and prefix not in state.truncated_prefixes:
                    _logger.warning(
                        "GitHub truncated a directory listing; index will be incomplete "
                        "owner=%s repo=%s branch=%s prefix=%r",
                        owner,
                        repo,
                        branch,
                        prefix,
                    )
                    state.truncated_prefixes.append(prefix)

                for raw in payload.get("tree") or []:
                    if not isinstance(raw, dict):
                        continue
                    name = str(raw.get("path") or "")
                    if not name:
                        continue
                    full = f"{prefix}/{name}" if prefix else name
                    kind = raw.get("type")
                    if kind == "tree":
                        sha = str(raw.get("sha") or "")
                        if not sha:
                            continue
                        if ignore is not None and ignore.prunes_directory(full):
                            state.directories_skipped_by_ignore += 1
                            continue
                        state.pending.append({"sha": sha, "prefix": full})
                    elif kind == "blob":
                        if ignore is not None and ignore.ignores_file(full):
                            state.files_skipped_by_ignore += 1
                            continue
                        buffer.append(_blob_entry(raw, full, state))
                        if len(buffer) >= limit:
                            flush()

            flush()
            return outcome(True)
        except TransientScanError as exc:
            # Persist whatever was read before the failure so the resume cursor and
            # the written rows agree, then hand the position to the caller.
            try:
                flush()
            except Exception:  # pragma: no cover - sink failure masks the original
                _logger.exception("failed to flush buffered scan entries after a transient error")
            exc.cursor = state
            raise


def fetch_github_tree_blobs(owner: str, repo: str, branch: str, access_token: Optional[str]) -> List[Dict[str, Any]]:
    """Collect a branch's blobs into one list (unbounded convenience wrapper).

    Runs :func:`walk_github_tree_in_chunks` with no budget and accumulates every
    chunk, so it holds the whole tree in memory. Kept for callers that genuinely
    want the full list; the scan path uses the chunked walker directly.

    Args:
        owner: GitHub repository owner.
        repo: GitHub repository name.
        branch: The branch to walk.
        access_token: OAuth token for private repositories, or None.

    Returns:
        Every blob on the branch as an indexable file row.
    """
    out: List[Dict[str, Any]] = []
    walk_github_tree_in_chunks(owner, repo, branch, access_token, on_chunk=out.extend)
    return out


def fetch_github_repository_file_text(
    owner: str,
    repo: str,
    path: str,
    ref: str,
    access_token: Optional[str],
    *,
    max_bytes: int = 900_000,
) -> Tuple[str, bool]:
    """
    Download file bytes from GitHub (raw contents API).

    Returns ``(text, truncated)`` where ``text`` is UTF-8 with replacement for invalid bytes.
    ``truncated`` is True when the file exceeded ``max_bytes``.
    """
    headers: Dict[str, str] = {
        "User-Agent": UA,
        "Accept": "application/vnd.github.raw",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if access_token:
        headers["Authorization"] = f"Bearer {access_token}"

    owner_q = quote(owner, safe="")
    repo_q = quote(repo, safe="")
    ref_q = quote(ref, safe="")
    norm_path = path.strip().replace("\\", "/").lstrip("/")
    path_q = quote(norm_path, safe="/")

    url = f"https://api.github.com/repos/{owner_q}/{repo_q}/contents/{path_q}?ref={ref_q}"

    with httpx.Client(timeout=_HTTP_TIMEOUT) as client:
        with client.stream("GET", url, headers=headers) as resp:
            if resp.status_code == 404:
                raise ValueError("GitHub file not found (path or ref may be stale)")
            if resp.status_code == 403:
                raise ValueError("GitHub returned 403 (private repo needs a linked account token or rate limit)")
            if resp.status_code != 200:
                raise ValueError(f"GitHub contents API error: HTTP {resp.status_code}")

            chunks: List[bytes] = []
            total = 0
            truncated = False
            for chunk in resp.iter_bytes():
                if not chunk:
                    continue
                if total >= max_bytes:
                    truncated = True
                    break
                take = chunk[: max(0, max_bytes - total)]
                if take:
                    chunks.append(take)
                    total += len(take)
                if total >= max_bytes and len(chunk) > len(take):
                    truncated = True
                    break

    raw = b"".join(chunks)
    text = raw.decode("utf-8", errors="replace")
    return text, truncated


def read_scan_manifest_text(
    owner: str, repo: str, path: str, ref: str, access_token: Optional[str], *, max_bytes: int
) -> Tuple[str, bool]:
    """Read the scanner's ``.apiome/repo.yaml`` manifest (REPO-2.2).

    A thin seam over :func:`fetch_github_repository_file_text`, so tests that drive a whole
    scan can stub the manifest read without touching the generic file fetch.

    Args:
        owner: GitHub owner.
        repo: GitHub repository name.
        path: The manifest path.
        ref: Branch or commit SHA.
        access_token: Access token, if any.
        max_bytes: Read cap.

    Returns:
        ``(text, truncated)`` as :func:`fetch_github_repository_file_text` returns.
    """
    return fetch_github_repository_file_text(owner, repo, path, ref, access_token, max_bytes=max_bytes)


def _resolve_scan_token(db: Database, repo_row: Dict[str, Any]) -> Optional[str]:
    """Resolve the linked-account OAuth token to walk this repository with.

    Args:
        db: Database handle.
        repo_row: A ``tenant_repositories`` row.

    Returns:
        The stored access token, or None for a public repository registered
        without a linked account.

    Raises:
        ValueError: When the repository is private and no token is available.
    """
    token: Optional[str] = None
    linked = repo_row.get("linked_account_id")
    created_by = repo_row.get("created_by")
    if linked and created_by:
        oauth = db.get_external_auth_provider_for_user(str(linked), str(created_by))
        if oauth and oauth.get("access_token"):
            token = str(oauth["access_token"])

    if str(repo_row.get("visibility") or "").lower() == "private" and not token:
        raise ValueError("private repository requires a linked account token")
    return token


class ResumeState(NamedTuple):
    """A trusted resume position plus the progress already persisted for it.

    Attributes:
        cursor: The walker position to continue from.
        entries_indexed: Entries earlier passes already wrote for this branch.
        importable_indexed: Importable entries among them.
    """

    cursor: ScanCursor
    entries_indexed: int
    importable_indexed: int


def _load_resume_state(db: Database, repository_id: str, branch: str) -> Optional[ResumeState]:
    """Load a branch's stored resume cursor, dropping it when it cannot be trusted.

    A cursor is discarded (and the branch walked from scratch) when it is
    unreadable, or when it has aged past ``DEFAULT_CURSOR_MAX_AGE_SECONDS`` — the
    branch has almost certainly moved, so resuming would splice two snapshots.
    A cursor that has already been resumed more times than the attempt cap allows
    is both cleared and reported as an error, so a walk that can never finish
    cannot retry forever.

    Args:
        db: Database handle.
        repository_id: The repository being scanned.
        branch: The branch being scanned.

    Returns:
        The resume state, or None to start a fresh walk.

    Raises:
        ValueError: When the cursor exceeded its resume-attempt cap. The cursor is
            cleared first, so a later retry starts clean.
    """
    stored = db.get_repository_scan_cursor(repository_id, branch)
    if not stored:
        return None

    if should_abandon_cursor(stored.get("attempt_count")):
        db.clear_repository_scan_cursor(repository_id, branch)
        raise ValueError(
            "repository scan exceeded its resume attempt cap; "
            f"last error: {stored.get('last_error') or 'unknown'}"
        )

    if is_cursor_expired(stored.get("updated_at")):
        _logger.info(
            "discarding expired repository scan cursor repository_id=%s branch=%s",
            repository_id,
            branch,
        )
        db.clear_repository_scan_cursor(repository_id, branch)
        return None

    cursor = ScanCursor.from_json(stored.get("cursor_json"))
    if cursor is None:
        db.clear_repository_scan_cursor(repository_id, branch)
        return None

    return ResumeState(
        cursor=cursor,
        entries_indexed=int(stored.get("entries_indexed") or 0),
        importable_indexed=int(stored.get("importable_indexed") or 0),
    )


class ScanPass(NamedTuple):
    """Outcome of one scan pass over a branch (REPO-2.5).

    Attributes:
        total_files: Entries indexed for the branch so far (the final total when
            ``completed``).
        importable_count: Importable entries among them.
        completed: True when the branch's walk finished; False when the pass
            stopped on its wall-clock budget and a resume cursor was stored.
        resumed: True when this pass continued a stored cursor rather than
            starting a fresh walk.
        bytes_scanned: Bytes of repository content *this pass* indexed (REPO-7.3).
            Counted per pass, not per branch, so a resumed walk does not re-report
            the volume its earlier passes already recorded. Entries whose provider
            reports no size (sub-trees, submodules) contribute 0.
        files_skipped_by_ignore: Files the walk skipped on an ignore rule — the defaults,
            the manifest's ``ignore:`` — across every pass of this scan so far (REPO-2.2).
        directories_skipped_by_ignore: Directories the walk did not list because an ignore
            rule covers them (sparse walks only), across every pass so far (REPO-2.2).
    """

    total_files: int
    importable_count: int
    completed: bool
    resumed: bool
    bytes_scanned: int = 0
    files_skipped_by_ignore: int = 0
    directories_skipped_by_ignore: int = 0


def _record_scan_volume(db: Database, tenant_id: str, bytes_scanned: int) -> None:
    """Count one scan pass and its byte volume for the REPO-7.3 dashboard.

    Called from the single choke point every repository walk goes through, so the one-shot
    scan job and the auto-refresh sweep are counted identically without either path having
    to remember to.

    A pass counts whether it *finished* or paused on its wall-clock budget: both consumed
    the same provider calls and the same scan worker, which is the cost the metric exists
    to expose. Recording is best-effort — :func:`repository_quota_window.record_quota_usage`
    swallows write failures, so a telemetry problem can never fail a scan that succeeded.

    Args:
        db: Database handle.
        tenant_id: The tenant that owns the repository being scanned.
        bytes_scanned: Bytes this pass indexed; ``0`` records the pass but no volume.
    """
    from .repository_quota_window import (
        METRIC_BYTES_SCANNED,
        METRIC_SCANS,
        record_quota_usage,
    )

    record_quota_usage(db, tenant_id, METRIC_SCANS, 1)
    record_quota_usage(db, tenant_id, METRIC_BYTES_SCANNED, bytes_scanned)


def apply_codeowners(
    db: Database,
    repository_id: str,
    branch: str,
    owner: str,
    repo: str,
    token: Optional[str],
    *,
    fetch_text: Optional[Any] = None,
) -> int:
    """Match the branch's CODEOWNERS file to its spec files (CDG-2.2, #5961).

    Runs once a walk completes. The CODEOWNERS file is looked up where GitHub looks for it
    (``.github/``, the root, ``docs/``), parsed, and each spec-candidate or linked file gets the
    owners of the last matching rule in ``tenant_repository_files.codeowners``. apiome-db V285's
    trigger turns ``@org/<team-slug>`` owners into *suggested* owners of the project a linked path
    was imported into. With no CODEOWNERS file, every file's owners are cleared.

    Ownership is advisory, so any failure (a missing token, a GitHub error) is logged and the scan
    goes on.

    Args:
        db: Database handle.
        repository_id: The repository.
        branch: The scanned branch.
        owner: GitHub owner.
        repo: GitHub repository name.
        token: Access token, if any.
        fetch_text: Replaces :func:`fetch_github_repository_file_text` (tests).

    Returns:
        How many file rows changed owners.
    """
    from .entity_owners import codeowners_for_path, parse_codeowners

    fetch = fetch_text or fetch_github_repository_file_text
    try:
        path = db.find_tenant_repository_codeowners_path(repository_id, branch)
        rules = []
        if path:
            text, _ = fetch(owner, repo, path, branch, token, max_bytes=256_000)
            rules = parse_codeowners(text)
        updates = []
        for row in db.list_codeowner_candidate_files(repository_id, branch):
            owners = codeowners_for_path(rules, str(row["path"])) if rules else []
            if list(row.get("codeowners") or []) != owners:
                updates.append((str(row["path"]), owners))
        return db.set_tenant_repository_file_codeowners(repository_id, branch, updates)
    except Exception as exc:  # noqa: BLE001 - CODEOWNERS is advisory; never fail the scan
        _logger.warning(
            "CODEOWNERS matching skipped repository_id=%s branch=%s error=%s",
            repository_id,
            branch,
            f"{type(exc).__name__}: {exc}"[:300],
        )
        return 0


def apply_backstage(
    db: Database,
    tenant_id: str,
    repository_id: str,
    branch: str,
    owner: str,
    repo: str,
    token: Optional[str],
    *,
    fetch_text: Optional[Any] = None,
    record: Optional[Callable[..., Any]] = None,
    catalog: Optional[Callable[..., Any]] = None,
) -> Optional[Dict[str, int]]:
    """Read the branch's Backstage ``catalog-info.yaml`` files (CDG-3.2, CDG-5.5).

    Runs once a walk completes, after CODEOWNERS. Every indexed ``catalog-info.yaml`` /
    ``catalog-info.yml`` (at any depth) is downloaded and handed, in order, to

    1. :func:`app.catalog_migration_store.record_backstage_catalog` (CDG-5.5), which imports each
       ``kind: API`` definition as a catalog item and stages the branch's components, systems,
       domains and groups as suggestions on its import report; then
    2. :func:`app.declared_dependency_store.record_backstage_dependencies` (CDG-3.2), which
       attaches ``consumesApis`` / ``dependsOn`` to the APIs imported from this branch.

    With no such file, earlier Backstage declarations and the branch's report are removed.
    Advisory: any failure is logged and the scan goes on.

    Args:
        db: Database handle.
        tenant_id: The repository's tenant.
        repository_id: The repository.
        branch: The scanned branch.
        owner: GitHub owner.
        repo: GitHub repository name.
        token: Access token, if any.
        fetch_text: Replaces :func:`fetch_github_repository_file_text` (tests).
        record: Replaces ``record_backstage_dependencies`` (tests).
        catalog: Replaces ``record_backstage_catalog`` (tests).

    Returns:
        The declarations recorder's counts, or ``None`` when skipped.
    """
    from .catalog_migration_store import record_backstage_catalog
    from .declared_dependency_store import record_backstage_dependencies

    fetch = fetch_text or fetch_github_repository_file_text
    try:
        rows = db.execute_query(
            """
            SELECT path FROM apiome.tenant_repository_files
            WHERE repository_id = %s::uuid AND branch = %s
              AND path ~* '(^|/)catalog-info\\.ya?ml$'
            ORDER BY path
            LIMIT 50
            """,
            (repository_id, branch),
        )
        files: Dict[str, str] = {}
        for row in rows or []:
            text, _ = fetch(owner, repo, str(row["path"]), branch, token, max_bytes=256_000)
            files[str(row["path"])] = text
        creator = db.execute_query(
            "SELECT created_by::text AS created_by FROM apiome.tenant_repositories WHERE id = %s::uuid",
            (repository_id,),
        )
        (catalog or record_backstage_catalog)(
            tenant_id,
            repository_id,
            branch,
            files,
            label=f"{owner}/{repo} · {branch}",
            fetch_file=lambda path: fetch(owner, repo, path, branch, token, max_bytes=900_000)[0],
            actor_id=(creator[0].get("created_by") if creator else None),
        )
        return (record or record_backstage_dependencies)(tenant_id, repository_id, branch, files)
    except Exception as exc:  # noqa: BLE001 - declarations are advisory; never fail the scan
        _logger.warning(
            "Backstage declarations skipped repository_id=%s branch=%s error=%s",
            repository_id,
            branch,
            f"{type(exc).__name__}: {exc}"[:300],
        )
        return None


def scan_repository_branch_into_index(
    db: Database,
    repo_row: Dict[str, Any],
    branch: str,
    *,
    budget_seconds: Optional[int] = None,
    chunk_size: Optional[int] = None,
    manifest_fetch: Optional[Callable[..., Tuple[str, bool]]] = None,
) -> ScanPass:
    """Rescan one branch's Git tree into its indexed file rows (REPO-2 / REPO-2.5).

    The shared core of the repository walk: resolve the GitHub owner/repo and a
    linked-account token, walk the branch tree in bounded chunks (with the
    branch-tip recency signals, RAR-2.1), stream every blob into
    ``apiome.tenant_repository_files``, and update the repository's file counts /
    status. Used both by the one-shot scan job
    (``process_next_repository_file_scan_job``) and the periodic auto-refresh sweep
    (RAR-3.2), so the two paths walk the tree identically.

    REPO-2.5 makes the pass bounded and resumable:

    * A fresh walk clears the branch's existing rows first; a resumed walk appends
      to what earlier passes already wrote.
    * The pass runs under the tenant's wall-clock budget. When it runs out, the
      walker's position is stored in ``tenant_repository_scan_cursors``, the
      repository stays in ``scanning``, and ``completed`` comes back False.
    * A transient provider failure stores the same cursor before re-raising, so
      the caller can re-queue rather than discard the work.
    * On completion the cursor row is deleted and the stored counts are re-read
      from the persisted rows (rather than from in-flight counters), so a re-emitted
      chunk cannot inflate them.

    Every pass that reaches a return — completed or budget-paused — records one ``scans``
    and its ``bytes_scanned`` volume against the tenant's REPO-7.3 rolling-window counters
    (:func:`_record_scan_volume`). A pass that raises records nothing: it consumed provider
    calls, but reporting it as scan volume would make a failing repository look like a busy
    one on the dashboard.

    REPO-2.2 skips noise before it is indexed: the default ignore patterns plus the
    ``ignore:`` array of the repository's ``.apiome/repo.yaml``, with its ``specs:`` entries
    always indexed (:mod:`app.repository_scan_ignore`). The manifest is read at the pinned
    tip commit on a resumed pass, so every pass of one scan applies the same rules; a fresh
    pass reads it at the branch. The skip counts are logged and returned on the ScanPass.

    Unlike the job path this raises on any error rather than recording job/repo
    failure state; the caller owns failure bookkeeping.

    Args:
        db: Database handle.
        repo_row: A ``tenant_repositories`` row (must include ``id``,
            ``tenant_id``, ``provider``, ``visibility`` and the GitHub locators;
            ``linked_account_id`` / ``created_by`` are used for private repos).
        branch: The branch to rescan.
        budget_seconds: Overrides the tenant's configured wall-clock budget for
            this pass. None reads ``tenants.repository_scan_budget_seconds``.
        chunk_size: Overrides the streaming chunk size; always capped at 1000.
        manifest_fetch: Replaces :func:`read_scan_manifest_text` (tests).

    Returns:
        A :class:`ScanPass` describing this pass.

    Raises:
        ValueError: For an unsupported provider, an unresolvable owner/repo, a
            private repository with no token, an exhausted resume-attempt cap, or
            a fatal GitHub API error.
        TransientScanError: When a retryable provider failure interrupted the pass.
            A resume cursor has already been stored.
    """
    from .config import settings

    tenant_id = str(repo_row["tenant_id"])
    repository_id = str(repo_row["id"])

    provider = str(repo_row.get("provider") or "").lower()
    if provider != "github":
        raise ValueError(f"file scan not implemented for provider: {provider}")

    owner, repo = _github_owner_repo(repo_row)
    token = _resolve_scan_token(db, repo_row)

    resume = _load_resume_state(db, repository_id, branch)
    resumed = resume is not None
    if resume is not None:
        cursor: Optional[ScanCursor] = resume.cursor
        entries = resume.entries_indexed
        importable = resume.importable_indexed
    else:
        # A fresh walk owns the branch's index; drop the previous snapshot first.
        cursor = None
        db.delete_tenant_repository_files(repository_id, branch)
        entries = 0
        importable = 0

    manifest_ref = (cursor.tip_commit_sha if cursor is not None else None) or branch
    ignore_rules = load_scan_ignore_rules(
        manifest_fetch or read_scan_manifest_text, owner, repo, manifest_ref, token
    )

    configured = budget_seconds
    if configured is None:
        configured = db.get_tenant_repository_scan_budget_seconds(tenant_id)
    budget = ScanBudget(
        resolve_scan_budget_seconds(
            configured,
            default_seconds=settings.repository_scan_budget_seconds,
            floor_seconds=settings.repository_scan_budget_min_seconds,
            ceiling_seconds=settings.repository_scan_budget_max_seconds,
        )
    )
    limit = resolve_chunk_size(
        chunk_size if chunk_size is not None else settings.repository_scan_chunk_size
    )

    # "bytes" counts only what *this* pass walked, so a resumed walk reports the volume it
    # added rather than re-reporting what earlier passes already recorded (REPO-7.3).
    counts = {"entries": entries, "importable": importable, "bytes": 0}

    def _sink(chunk: Sequence[Dict[str, Any]]) -> None:
        """Persist one chunk and advance the running counters."""
        db.append_tenant_repository_files(repository_id, branch, chunk)
        counts["entries"] += len(chunk)
        counts["importable"] += sum(
            1 for e in chunk if _importable_hint(e.get("detected_kind"), str(e.get("path") or ""))
        )
        counts["bytes"] += sum(
            max(0, int(e["size_bytes"]))
            for e in chunk
            if isinstance(e.get("size_bytes"), int)
        )

    def _store_cursor(state: Optional[ScanCursor], error: Optional[str]) -> None:
        """Persist the walker position and leave the repository in ``scanning``."""
        if state is None:
            return
        db.save_repository_scan_cursor(
            repository_id,
            branch,
            cursor_json=state.to_json(),
            entries_indexed=counts["entries"],
            importable_indexed=counts["importable"],
            last_error=error,
        )
        db.update_tenant_repository_after_file_scan(
            tenant_id=tenant_id,
            repository_id=repository_id,
            total_files=counts["entries"],
            importable_count=counts["importable"],
            status="scanning",
            touch_last_scanned_at=False,
        )

    try:
        outcome = walk_github_tree_in_chunks(
            owner,
            repo,
            branch,
            token,
            on_chunk=_sink,
            cursor=cursor,
            budget=budget,
            chunk_size=limit,
            ignore=ignore_rules,
        )
    except TransientScanError as exc:
        _store_cursor(exc.cursor, str(exc)[:2000])
        raise

    if not outcome.completed:
        _store_cursor(outcome.cursor, None)
        _logger.info(
            "repository scan paused on its wall-clock budget repository_id=%s branch=%s "
            "budget_seconds=%s entries=%s files_skipped_by_ignore=%s",
            repository_id,
            branch,
            budget.seconds,
            counts["entries"],
            outcome.files_skipped_by_ignore,
        )
        _record_scan_volume(db, tenant_id, counts["bytes"])
        return ScanPass(
            counts["entries"],
            counts["importable"],
            False,
            resumed,
            counts["bytes"],
            outcome.files_skipped_by_ignore,
            outcome.directories_skipped_by_ignore,
        )

    db.clear_repository_scan_cursor(repository_id, branch)
    apply_codeowners(db, repository_id, branch, owner, repo, token)
    apply_backstage(db, tenant_id, repository_id, branch, owner, repo, token)
    total_files, importable_count = db.count_tenant_repository_files(repository_id, branch)
    db.update_tenant_repository_after_file_scan(
        tenant_id=tenant_id,
        repository_id=repository_id,
        total_files=total_files,
        importable_count=importable_count,
        status="ready",
        touch_last_scanned_at=True,
    )
    _record_scan_volume(db, tenant_id, counts["bytes"])
    _logger.info(
        "repository scan completed repository_id=%s branch=%s files=%s "
        "files_skipped_by_ignore=%s directories_skipped_by_ignore=%s",
        repository_id,
        branch,
        total_files,
        outcome.files_skipped_by_ignore,
        outcome.directories_skipped_by_ignore,
    )
    return ScanPass(
        total_files,
        importable_count,
        True,
        resumed,
        counts["bytes"],
        outcome.files_skipped_by_ignore,
        outcome.directories_skipped_by_ignore,
    )


def _branch_owns_repository_status(repo_row: Optional[Dict[str, Any]], branch: str) -> bool:
    """Whether a failed scan of ``branch`` should mark the whole repository errored.

    A repository's ``status`` / ``total_files`` / ``importable_count`` describe its *default*
    branch — that is what registration scans and what the dashboard shows. A side branch is a
    different question, and since REPO-4.3 the scan queue also carries genuinely ephemeral
    branches: a pull-request head that a merge-and-delete removes between the delivery and the
    walk. Letting that vanished branch flip a healthy repository to ``error`` and zero its file
    counts would be a lie about the repository.

    Unknown default branch (a row we could not read, or a caller that supplies a partial row)
    resolves to ``True``, preserving the pre-REPO-4.3 behaviour: when in doubt, surface the
    failure.

    Args:
        repo_row: The ``tenant_repositories`` row, when it could be read.
        branch: The branch whose scan failed.

    Returns:
        True when the failure should be reflected in the repository's own status.
    """
    if not repo_row:
        return True
    default_branch = str(repo_row.get("default_branch") or "").strip()
    if not default_branch:
        return True
    return branch == default_branch


def _fail_job_and_repo(
    db: Database,
    tenant_id: str,
    repository_id: str,
    job_id: str,
    message: str,
    *,
    fail_repository: bool = True,
) -> None:
    """Mark a scan job failed, and the repository with it when the branch owns its status.

    Args:
        db: Database handle.
        tenant_id: Owning tenant id.
        repository_id: The repository whose scan failed.
        job_id: The failed job.
        message: Short diagnostic recorded on the job.
        fail_repository: When False only the job is failed — see
            :func:`_branch_owns_repository_status`.
    """
    db.mark_repository_file_scan_job_failed(job_id, message)
    if not fail_repository:
        return
    _mark_repository_scan_error(db, tenant_id, repository_id)


def _mark_repository_scan_error(db: Database, tenant_id: str, repository_id: str) -> None:
    """Show a repository's failed default-branch scan on the repository itself.

    Args:
        db: Database handle.
        tenant_id: Owning tenant id.
        repository_id: The repository whose scan failed.
    """
    db.update_tenant_repository_after_file_scan(
        tenant_id=tenant_id,
        repository_id=repository_id,
        total_files=0,
        importable_count=0,
        status="error",
        touch_last_scanned_at=True,
    )


#: Most lost scan jobs one tick takes back; the rest wait for the next tick.
RECLAIM_BATCH = 100
#: ``error_message`` of a scan job whose lease ran out (#7538).
LEASE_EXPIRED_ERROR = (
    "lease expired: the worker running this scan stopped (restart, crash or deploy) "
    "before the pass finished"
)


def reclaim_lost_repository_file_scan_jobs(db: Database) -> int:
    """Take back scan jobs left ``running`` by a worker that stopped (#7538).

    The job contract's stuck-job rule (JOB-1.1) applied to ``tenant_repository_file_scan_jobs``.
    A job still ``running`` longer than its tenant's scan budget plus
    ``APIOME_REPOSITORY_FILE_SCAN_LEASE_MARGIN_SECONDS`` is re-queued when its branch has a resume
    cursor (the lost pass counts against the cursor's resume-attempt cap), and failed otherwise.
    A failed job whose branch owns the repository's status (:func:`_branch_owns_repository_status`)
    marks the repository ``error`` as well, as any other failed scan does, so it does not stay
    ``scanning``. Without this, the stuck job blocked every webhook-triggered scan of its branch.

    A fault here is logged and never stops the tick.

    Args:
        db: Database handle for this tick.

    Returns:
        How many jobs were taken back.
    """
    from .config import settings

    try:
        rows = db.reclaim_stale_repository_file_scan_jobs(
            default_budget_seconds=settings.repository_scan_budget_seconds,
            min_budget_seconds=settings.repository_scan_budget_min_seconds,
            max_budget_seconds=settings.repository_scan_budget_max_seconds,
            margin_seconds=settings.repository_file_scan_lease_margin_seconds,
            limit=RECLAIM_BATCH,
            error=LEASE_EXPIRED_ERROR,
        )
    except Exception:  # noqa: BLE001 - the claim still runs; the next tick tries again
        _logger.exception("repository file scan: could not take back lost scan jobs")
        return 0

    for row in rows or []:
        _logger.warning(
            "repository file scan: lease expired, job %s job_id=%s repository_id=%s branch=%s",
            "re-queued" if row.get("status") == "queued" else "failed",
            row.get("id"),
            row.get("repository_id"),
            row.get("branch"),
        )
        if row.get("status") != "failed":
            continue
        tenant_id = str(row["tenant_id"])
        repository_id = str(row["repository_id"])
        try:
            repo_row = db.get_tenant_repository(tenant_id, repository_id)
            if repo_row and _branch_owns_repository_status(repo_row, str(row["branch"])):
                _mark_repository_scan_error(db, tenant_id, repository_id)
        except Exception:  # noqa: BLE001 - the job is already failed; the status is best effort
            _logger.exception(
                "repository file scan: could not mark repository_id=%s errored", repository_id
            )
    return len(rows or [])


def process_next_repository_file_scan_job(db: Database) -> int:
    """Claim and run at most one queued file-scan job.

    A pass that stops early does not fail the job. When the walk paused on its
    wall-clock budget, or when a transient provider failure left a stored resume
    cursor behind (REPO-2.5), the job goes back to ``queued`` and the next sweep
    tick resumes it from that cursor. Only a fatal error — or a transient failure
    that produced no cursor to resume from — marks the job failed.

    Whether that failure also marks the *repository* failed depends on the branch
    (:func:`_branch_owns_repository_status`): the repository's status describes its
    default branch, so a side branch — including the ephemeral pull-request heads
    REPO-4.3 queues — fails its own job without zeroing the repository's counts.

    Before claiming, the tick takes back jobs left ``running`` by a worker that stopped
    (:func:`reclaim_lost_repository_file_scan_jobs`, #7538).

    Args:
        db: Database handle for this tick.

    Returns:
        1 if a job ran, 0 if the queue was empty.
    """
    reclaim_lost_repository_file_scan_jobs(db)
    job = db.claim_next_repository_file_scan_job()
    if not job:
        return 0

    job_id = str(job["id"])
    tenant_id = str(job["tenant_id"])
    repository_id = str(job["repository_id"])
    branch = str(job["branch"])
    repo_row: Optional[Dict[str, Any]] = None

    try:
        repo_row = db.get_tenant_repository(tenant_id, repository_id)
        if not repo_row:
            db.mark_repository_file_scan_job_failed(job_id, "repository row missing")
            return 1

        # Unsupported provider / private-without-token / fatal GitHub errors all
        # raise ValueError from the shared walker; retryable ones raise
        # TransientScanError. Both are recorded by the handlers below.
        result = scan_repository_branch_into_index(db, repo_row, branch)
        if result.completed:
            db.mark_repository_file_scan_job_succeeded(job_id)
            _logger.info(
                "repository file scan succeeded repository_id=%s branch=%s files=%s "
                "importable_hints=%s resumed=%s",
                repository_id,
                branch,
                result.total_files,
                result.importable_count,
                result.resumed,
            )
        else:
            db.requeue_repository_file_scan_job(
                job_id,
                "scan paused on its wall-clock budget; resuming from the stored cursor",
            )
            _logger.info(
                "repository file scan paused, re-queued for resume job_id=%s repository_id=%s "
                "branch=%s files_so_far=%s",
                job_id,
                repository_id,
                branch,
                result.total_files,
            )
    except TransientScanError as exc:
        msg = str(exc) or type(exc).__name__
        if db.get_repository_scan_cursor(repository_id, branch):
            # Resumable: keep the partial index and let the next tick continue.
            db.requeue_repository_file_scan_job(job_id, msg[:2000])
            _logger.warning(
                "repository file scan interrupted, re-queued for resume job_id=%s: %s",
                job_id,
                msg,
            )
        else:
            # Nothing to resume from (the failure preceded any progress); fail so a
            # permanently broken repository cannot re-queue itself forever.
            _logger.exception("repository file scan failed job_id=%s", job_id)
            _fail_job_and_repo(
                db,
                tenant_id,
                repository_id,
                job_id,
                msg[:2000],
                fail_repository=_branch_owns_repository_status(repo_row, branch),
            )
    except Exception as exc:
        _logger.exception("repository file scan failed job_id=%s", job_id)
        msg = str(exc) if str(exc) else type(exc).__name__
        _fail_job_and_repo(
            db,
            tenant_id,
            repository_id,
            job_id,
            msg[:2000],
            fail_repository=_branch_owns_repository_status(repo_row, branch),
        )
    return 1
