/**
 * `POST /api/repositories/test-public-url` — the Add repository dialog's Test button.
 *
 * Body `{ "url": "https://…" }`. Answers `{ ok, message }`: whether the clone URL looks like a
 * reachable repository. GitHub, Bitbucket Cloud and gitlab.com URLs are checked against the host's
 * public API (fixed hosts); any other URL gets a reachability probe.
 *
 * The URL is user-supplied, so the route is guarded against server-side request forgery
 * (RCU-38, #7842):
 *
 * - **Role:** the caller needs `imports:create` in the current workspace, the permission REST
 *   enforces to register a repository (401 signed out, 404 outside the workspace, 403 without it).
 * - **Generic probe:** {@link probeHttpsUrl} checks every hop's host against private and
 *   metadata addresses, follows only HTTPS redirects, reads no body and times out.
 * - **GitLab:** only `gitlab.com` is asked for project metadata; a self-hosted GitLab gets the
 *   generic probe, so no host the user names has its JSON echoed back.
 * - **Timeouts:** every provider API call is aborted after {@link PROBE_TIMEOUT_MS}.
 */
import { NextRequest, NextResponse } from 'next/server';
import { NOT_FOUND, requireTenantPermission, UNAUTHORIZED } from '@lib/auth/action-guard';
import { getAuthSession } from '@lib/auth/server-session';
import { PROBE_TIMEOUT_MS, PROBE_USER_AGENT, probeHttpsUrl } from '@lib/outbound-https-probe';
import { parseGitHubRepoUrl } from '@/app/utils/git-repo-url';

/** The permission REST requires to register a repository (`Resource.IMPORTS`, `Action.CREATE`). */
const REGISTER_PERMISSION = 'imports:create';

/** The GitLab hosts whose project API is asked; any other host gets the generic probe. */
const GITLAB_API_HOSTS = new Set(['gitlab.com', 'www.gitlab.com']);

/**
 * Parse a gitlab.com project URL.
 *
 * @param input The clone URL.
 * @returns The project path (`group/project`, subgroups allowed), or `null` for any other host.
 */
function parseGitLabProjectPath(input: string): { projectPath: string } | null {
  try {
    const u = new URL(input.trim());
    if (!GITLAB_API_HOSTS.has(u.hostname.toLowerCase())) return null;
    const path = u.pathname
      .replace(/^\/+/, '')
      .replace(/\.git$/i, '')
      .replace(/\/$/, '');
    if (!path || path.split('/').length < 2) return null;
    return { projectPath: path };
  } catch {
    return null;
  }
}

/**
 * Parse a Bitbucket Cloud repository URL.
 *
 * @param input The clone URL.
 * @returns The workspace and repository, or `null` for any other host.
 */
function parseBitbucketRepo(input: string): { workspace: string; repo: string } | null {
  try {
    const u = new URL(input.trim());
    const host = u.hostname.toLowerCase();
    if (host !== 'bitbucket.org' && host !== 'www.bitbucket.org') return null;
    const parts = u.pathname.split('/').filter(Boolean);
    if (parts.length < 2) return null;
    const workspace = parts[0];
    const repo = parts[1].replace(/\.git$/i, '');
    if (!workspace || !repo) return null;
    return { workspace, repo };
  } catch {
    return null;
  }
}

/**
 * GET a fixed provider API URL with a timeout.
 *
 * @param url The API URL (always on a fixed public host).
 * @param headers Extra request headers.
 * @returns The response, or `null` on a network error or timeout.
 */
async function providerGet(url: string, headers: Record<string, string> = {}): Promise<Response | null> {
  try {
    return await fetch(url, {
      headers: { 'User-Agent': PROBE_USER_AGENT, ...headers },
      signal: AbortSignal.timeout(PROBE_TIMEOUT_MS),
    });
  } catch {
    return null;
  }
}

/** The answer when a provider API could not be reached in time. */
function providerUnreachable(provider: string): NextResponse {
  return NextResponse.json({ ok: false, message: `Could not reach the ${provider} API (network error or timeout).` });
}

/**
 * Check a URL with the guarded generic probe.
 *
 * @param url The clone URL.
 * @returns The `{ ok, message }` answer.
 */
async function genericCheck(url: string): Promise<{ ok: boolean; message: string }> {
  const result = await probeHttpsUrl(url);
  if (result.kind !== 'response') return { ok: false, message: result.message };
  const { status } = result;
  if ((status >= 200 && status < 300) || status === 206) {
    return { ok: true, message: 'URL responded successfully (reachability check only).' };
  }
  if (status >= 400 && status < 500) {
    return { ok: false, message: `Server returned HTTP ${status}. The URL may be private or invalid.` };
  }
  return { ok: false, message: `Unexpected HTTP ${status} from server.` };
}

/**
 * The HTTP status for an action-guard refusal.
 *
 * @param refusal The refusal message.
 * @returns 401, 404 or 403.
 */
function refusalStatus(refusal: string): number {
  if (refusal === UNAUTHORIZED) return 401;
  if (refusal === NOT_FOUND) return 404;
  return 403;
}

export async function POST(request: NextRequest) {
  const session = await getAuthSession();
  const user = session?.user as { user_id?: string; current_tenant_id?: string } | undefined;
  if (!user?.user_id) {
    return NextResponse.json({ ok: false, message: 'Unauthorized' }, { status: 401 });
  }
  if (!user.current_tenant_id) {
    return NextResponse.json({ ok: false, message: 'No workspace selected.' }, { status: 400 });
  }
  const refusal = await requireTenantPermission(user.current_tenant_id, REGISTER_PERMISSION);
  if (refusal) {
    return NextResponse.json({ ok: false, message: refusal }, { status: refusalStatus(refusal) });
  }

  let body: unknown;
  try {
    body = await request.json();
  } catch {
    return NextResponse.json({ ok: false, message: 'Invalid JSON body' }, { status: 400 });
  }
  const urlStr = typeof body === 'object' && body && 'url' in body ? String((body as { url: unknown }).url).trim() : '';
  if (!urlStr) {
    return NextResponse.json({ ok: false, message: 'URL is required.' }, { status: 400 });
  }
  if (!/^https:\/\//i.test(urlStr)) {
    return NextResponse.json({ ok: false, message: 'Only HTTPS clone URLs are supported for public registration.' }, { status: 400 });
  }

  try {
    void new URL(urlStr);
  } catch {
    return NextResponse.json({ ok: false, message: 'Invalid URL format.' }, { status: 400 });
  }

  const gh = parseGitHubRepoUrl(urlStr);
  if (gh) {
    const apiUrl = `https://api.github.com/repos/${encodeURIComponent(gh.owner)}/${encodeURIComponent(gh.repo)}`;
    const r = await providerGet(apiUrl, {
      Accept: 'application/vnd.github+json',
      'X-GitHub-Api-Version': '2022-11-28',
    });
    if (!r) return providerUnreachable('GitHub');
    if (r.status === 200) {
      const j = (await r.json()) as { full_name?: string; private?: boolean; default_branch?: string };
      const vis = j.private ? 'private' : 'public';
      return NextResponse.json({
        ok: true,
        message: `GitHub repository found: ${j.full_name ?? gh.fullName} (${vis}). Default branch: ${j.default_branch ?? 'main'}.`,
      });
    }
    if (r.status === 404) {
      return NextResponse.json({
        ok: false,
        message: 'GitHub returned 404 — repository may not exist, may be private, or may require authentication.',
      });
    }
    if (r.status === 403) {
      return NextResponse.json({
        ok: false,
        message: 'GitHub blocked the request (rate limit or forbidden). Try again in a minute or use a linked account.',
      });
    }
    return NextResponse.json({ ok: false, message: `GitHub API error: HTTP ${r.status}` });
  }

  const bb = parseBitbucketRepo(urlStr);
  if (bb) {
    const apiUrl = `https://api.bitbucket.org/2.0/repositories/${encodeURIComponent(bb.workspace)}/${encodeURIComponent(bb.repo)}`;
    const r = await providerGet(apiUrl);
    if (!r) return providerUnreachable('Bitbucket');
    if (r.status === 200) {
      const j = (await r.json()) as { full_name?: string; is_private?: boolean };
      return NextResponse.json({
        ok: true,
        message: `Bitbucket repository found: ${j.full_name ?? `${bb.workspace}/${bb.repo}`} (${j.is_private ? 'private' : 'public'}).`,
      });
    }
    if (r.status === 404) {
      return NextResponse.json({
        ok: false,
        message: 'Bitbucket returned 404 — repository may not exist or may be private.',
      });
    }
    return NextResponse.json({ ok: false, message: `Bitbucket API error: HTTP ${r.status}` });
  }

  const gl = parseGitLabProjectPath(urlStr);
  if (gl) {
    const apiUrl = `https://gitlab.com/api/v4/projects/${encodeURIComponent(gl.projectPath)}`;
    const r = await providerGet(apiUrl);
    if (!r) return providerUnreachable('GitLab');
    if (r.status === 200) {
      const j = (await r.json()) as { path_with_namespace?: string; visibility?: string; default_branch?: string };
      return NextResponse.json({
        ok: true,
        message: `GitLab project found: ${j.path_with_namespace ?? gl.projectPath} (${j.visibility ?? 'unknown'}). Default branch: ${j.default_branch ?? 'main'}.`,
      });
    }
    if (r.status === 404) {
      return NextResponse.json({
        ok: false,
        message: 'GitLab returned 404 — project may not exist or may be private.',
      });
    }
    return NextResponse.json({ ok: false, message: `GitLab API error: HTTP ${r.status}` });
  }

  return NextResponse.json(await genericCheck(urlStr));
}
