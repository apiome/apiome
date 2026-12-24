/**
 * The path / method / query allowlist of a catch-all proxy route (RCU-37, #7841).
 *
 * A catch-all (`/api/style-guides/[[...path]]`) used to forward every sub-path, the raw query
 * string and the raw body for every method it exports. It now names the REST routes it serves,
 * as rules, and refuses the rest before any call to apiome-rest:
 *
 * - a path no rule names is a `404`;
 * - a path a rule names, but not with this method, is a `405`;
 * - a query parameter the rule does not list is a `400` that names it.
 *
 * A rule's `path` is what the browser asks for below the proxy's own prefix. `{name}` stands for
 * one segment chosen by the caller, and `{name:uuid}` for one that must be a UUID; both are
 * refused when they are `.`, `..` or hold a slash (see `@lib/rest-call`). Anything else is a
 * literal. `to` is the REST path the rule forwards to, when it differs from `path`.
 */

import { isSafeRestSegment, isUuid } from '@lib/rest-call';

/** One REST route a catch-all proxy serves. */
export interface RestRouteRule {
  /** The HTTP method, upper case. */
  method: string;
  /** The browser path below the proxy's prefix, e.g. `{guide}/rules`; empty for the prefix itself. */
  path: string;
  /** The REST path it forwards to, with the same `{name}` placeholders; `path` when omitted. */
  to?: string;
  /** The query parameters forwarded. Any other parameter is refused. */
  query?: readonly string[];
}

/** A request a rule allows: the REST path segments (not yet encoded) and the query to forward. */
export interface RestRouteMatch {
  ok: true;
  /** The REST path segments below the proxy's upstream prefix. */
  path: string[];
  /** The allowed query parameters the request carried. */
  query: URLSearchParams;
}

/** A request no rule allows, with the status and message to answer. */
export interface RestRouteRefusal {
  ok: false;
  status: 400 | 404 | 405;
  error: string;
}

const PLACEHOLDER = /^\{([A-Za-z]\w*)(:uuid)?\}$/;

/**
 * Split a rule pattern into its segments.
 *
 * @param pattern A pattern such as `{guide}/assignments/projects/{project}`.
 * @returns The segments; none for an empty pattern.
 */
function patternSegments(pattern: string): string[] {
  return pattern === '' ? [] : pattern.split('/');
}

/**
 * Match request segments against one rule's path.
 *
 * @param pattern The rule's `path`.
 * @param segments The request's path segments below the proxy's prefix.
 * @returns The placeholder values, or `null` when the path is not this rule's.
 */
function matchPath(pattern: string, segments: readonly string[]): Record<string, string> | null {
  const parts = patternSegments(pattern);
  if (parts.length !== segments.length) return null;
  const values: Record<string, string> = {};
  for (let index = 0; index < parts.length; index += 1) {
    const segment = segments[index];
    const placeholder = PLACEHOLDER.exec(parts[index]);
    if (!placeholder) {
      if (parts[index] !== segment) return null;
      continue;
    }
    if (!isSafeRestSegment(segment)) return null;
    if (placeholder[2] && !isUuid(segment)) return null;
    values[placeholder[1]] = segment;
  }
  return values;
}

/**
 * Find the rule that allows a request, and what to forward.
 *
 * @param rules The proxy's allowlist.
 * @param method The request's HTTP method.
 * @param segments The request's path segments below the proxy's prefix.
 * @param search The request's query parameters.
 * @returns The REST path and query to forward, or the refusal to answer.
 */
export function matchRestRoute(
  rules: readonly RestRouteRule[],
  method: string,
  segments: readonly string[],
  search: URLSearchParams
): RestRouteMatch | RestRouteRefusal {
  const verb = method.toUpperCase();
  let pathKnown = false;
  for (const rule of rules) {
    const values = matchPath(rule.path, segments);
    if (!values) continue;
    pathKnown = true;
    if (rule.method.toUpperCase() !== verb) continue;

    const allowed = rule.query ?? [];
    const query = new URLSearchParams();
    for (const [name, value] of search.entries()) {
      if (!allowed.includes(name)) {
        return { ok: false, status: 400, error: `Unknown query parameter: ${name}` };
      }
      query.append(name, value);
    }
    const path = patternSegments(rule.to ?? rule.path).map((part) => {
      const placeholder = PLACEHOLDER.exec(part);
      return placeholder ? values[placeholder[1]] : part;
    });
    return { ok: true, path, query };
  }
  return pathKnown
    ? { ok: false, status: 405, error: 'Method not allowed' }
    : { ok: false, status: 404, error: 'Not found' };
}
