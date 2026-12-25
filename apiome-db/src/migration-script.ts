/**
 * Reading migration scripts that run outside a transaction (#7777).
 *
 * A script whose leading comment block holds the line `-- apiome:no-transaction` is run one
 * statement at a time in autocommit, which is what `CREATE INDEX CONCURRENTLY`, `DROP INDEX
 * CONCURRENTLY` and `REINDEX … CONCURRENTLY` need. Such a script can stop half-way, so every
 * statement in it must be safe to run again: {@link noTransactionProblems} checks that, and the
 * convention test runs it over every script.
 */

/** The header line that marks a script as one to run outside a transaction. */
export const NO_TRANSACTION_HEADER = "-- apiome:no-transaction";

/**
 * Whether `sql` asks to run outside a transaction: the header line appears among the comment and
 * blank lines the script opens with (before its first statement).
 *
 * @param sql - Script text.
 * @returns True when the leading comment block holds `-- apiome:no-transaction`.
 */
export function isNoTransactionScript(sql: string): boolean {
  for (const raw of sql.replace(/\r\n?/g, "\n").split("\n")) {
    const line = raw.trim();
    if (line === "") continue;
    if (!line.startsWith("--")) return false;
    if (line.toLowerCase() === NO_TRANSACTION_HEADER) return true;
  }
  return false;
}

/**
 * Split a script into its statements at top-level semicolons.
 *
 * Semicolons inside `'…'` strings (including `E'…'` escapes), `"…"` identifiers, `$tag$…$tag$`
 * bodies, `--` line comments and (nested) block comments do not split. Comments stay part of the
 * statement that follows them; a piece holding only comments and whitespace is dropped.
 *
 * @param sql - Script text.
 * @returns The statements, trimmed, without their terminating semicolons.
 */
export function splitStatements(sql: string): string[] {
  const statements: string[] = [];
  let start = 0;
  let i = 0;
  const n = sql.length;

  const push = (end: number): void => {
    const text = sql.slice(start, end).trim();
    if (stripComments(text).trim() !== "") statements.push(text);
  };

  while (i < n) {
    const ch = sql[i];
    const next = sql[i + 1];
    if (ch === "-" && next === "-") {
      const eol = sql.indexOf("\n", i);
      i = eol < 0 ? n : eol + 1;
    } else if (ch === "/" && next === "*") {
      i = skipBlockComment(sql, i);
    } else if (ch === "'") {
      const escaped = i > 0 && /[eE]/.test(sql[i - 1] ?? "") && !/[\w$]/.test(sql[i - 2] ?? "");
      i = skipQuoted(sql, i, "'", escaped);
    } else if (ch === '"') {
      i = skipQuoted(sql, i, '"', false);
    } else if (ch === "$") {
      const tag = /^\$(?:[A-Za-z_][A-Za-z0-9_]*)?\$/.exec(sql.slice(i));
      if (tag && !/[\w$]/.test(sql[i - 1] ?? "")) {
        const close = sql.indexOf(tag[0], i + tag[0].length);
        i = close < 0 ? n : close + tag[0].length;
      } else {
        i += 1;
      }
    } else if (ch === ";") {
      push(i);
      i += 1;
      start = i;
    } else {
      i += 1;
    }
  }
  push(n);
  return statements;
}

/** Index just past the block comment opening at `i` (block comments nest in PostgreSQL). */
function skipBlockComment(sql: string, i: number): number {
  let depth = 0;
  while (i < sql.length) {
    if (sql[i] === "/" && sql[i + 1] === "*") {
      depth += 1;
      i += 2;
    } else if (sql[i] === "*" && sql[i + 1] === "/") {
      depth -= 1;
      i += 2;
      if (depth === 0) return i;
    } else {
      i += 1;
    }
  }
  return i;
}

/** Index just past the quoted run opening at `i`; a doubled quote stays inside it. */
function skipQuoted(sql: string, i: number, quote: string, backslashEscapes: boolean): number {
  i += 1;
  while (i < sql.length) {
    const ch = sql[i];
    if (backslashEscapes && ch === "\\") {
      i += 2;
    } else if (ch === quote) {
      if (sql[i + 1] === quote) i += 2;
      else return i + 1;
    } else {
      i += 1;
    }
  }
  return i;
}

/**
 * Remove `--` line comments and block comments, leaving strings untouched only approximately:
 * used to tell whether a piece holds anything but comments, and to classify a statement by its
 * leading keywords.
 */
function stripComments(text: string): string {
  return text.replace(/\/\*[\s\S]*?\*\//g, " ").replace(/--[^\n]*/g, " ");
}

/**
 * Statement shapes that may be run again after a partial run with the same result. Matched
 * against the statement with comments removed and whitespace collapsed, case-insensitively.
 */
const IDEMPOTENT_STATEMENTS: readonly RegExp[] = [
  /^set\s+(?:session\s+)?[a-z_.]+\s*(?:to\b|=)/,
  /^reset\s/,
  /^drop\s+(?:index|table|view|materialized\s+view|function|procedure|trigger|type|sequence)\s+(?:concurrently\s+)?if\s+exists\s/,
  /^create\s+(?:unique\s+)?index\s+concurrently\s+if\s+not\s+exists\s/,
  /^create\s+(?:table|schema|sequence|extension)\s+if\s+not\s+exists\s/,
  /^create\s+or\s+replace\s+(?:function|procedure|view)\s/,
  /^reindex\s+(?:\(\s*[^)]*\)\s*)?(?:index|table)\s+concurrently\s/,
  /^alter\s+type\s+\S+\s+add\s+value\s+if\s+not\s+exists\s/,
  /^alter\s+table\s+(?:if\s+exists\s+)?\S+\s+(?:add\s+column\s+if\s+not\s+exists|drop\s+column\s+if\s+exists|drop\s+constraint\s+if\s+exists)\s/,
  /^comment\s+on\s/,
  /^(?:vacuum|analyze)\b/,
];

/** `CREATE [UNIQUE] INDEX CONCURRENTLY IF NOT EXISTS <name>`: the index name, lower-cased. */
const CREATE_INDEX_CONCURRENTLY = /^create\s+(?:unique\s+)?index\s+concurrently\s+if\s+not\s+exists\s+("?[\w.]+"?)/;

/** `DROP INDEX CONCURRENTLY IF EXISTS <name>`: the index name, lower-cased. */
const DROP_INDEX_CONCURRENTLY = /^drop\s+index\s+concurrently\s+if\s+exists\s+("?[\w.]+"?)/;

/** Transaction control, which a no-transaction script must not issue. */
const TRANSACTION_CONTROL = /^(?:begin|start\s+transaction|commit|end|rollback|savepoint|release)\b/;

/**
 * Collapse a statement for classification: comments out, whitespace single, lower case.
 *
 * @param statement - One statement from {@link splitStatements}.
 * @returns The normalised text followed by one space (so every pattern can end in `\s`).
 */
function normalise(statement: string): string {
  return `${stripComments(statement).replace(/\s+/g, " ").trim().toLowerCase()} `;
}

/** An index name without quotes and without its schema, for matching a DROP to its CREATE. */
function bareIndexName(name: string): string {
  const parts = name.replace(/"/g, "").split(".");
  return parts[parts.length - 1] ?? "";
}

/**
 * The indexes a no-transaction script drops with `DROP INDEX CONCURRENTLY IF EXISTS`. An INVALID
 * index among them is one an interrupted run of the script left, which its next run repairs.
 *
 * @param sql - Script text.
 * @returns Bare index names, lower-cased; empty for a script that runs in a transaction.
 */
export function concurrentlyDroppedIndexes(sql: string): Set<string> {
  const names = new Set<string>();
  if (!isNoTransactionScript(sql)) return names;
  for (const statement of splitStatements(sql)) {
    const drop = DROP_INDEX_CONCURRENTLY.exec(normalise(statement));
    if (drop?.[1]) names.add(bareIndexName(drop[1]));
  }
  return names;
}

/**
 * Why a no-transaction script is not safe to run again, or nothing when it is.
 *
 * Every statement must have one of the idempotent shapes above, and the script must not control
 * transactions itself. A `CREATE INDEX CONCURRENTLY IF NOT EXISTS` must follow a `DROP INDEX
 * CONCURRENTLY IF EXISTS` of the same index: a build that fails or is cancelled leaves an INVALID
 * index behind, and `IF NOT EXISTS` alone would keep it on the next run.
 *
 * @param sql - Script text.
 * @returns One message per problem, naming the statement; empty when the script is acceptable.
 */
export function noTransactionProblems(sql: string): string[] {
  const problems: string[] = [];
  const dropped = new Set<string>();
  const statements = splitStatements(sql);
  if (statements.length === 0) problems.push("the script has no statements");
  for (const statement of statements) {
    const text = normalise(statement);
    const head = text.slice(0, 80).trim();
    if (TRANSACTION_CONTROL.test(text)) {
      problems.push(`controls the transaction itself: ${head}`);
      continue;
    }
    if (!IDEMPOTENT_STATEMENTS.some((pattern) => pattern.test(text))) {
      problems.push(`not safe to run twice: ${head}`);
      continue;
    }
    const drop = DROP_INDEX_CONCURRENTLY.exec(text);
    if (drop?.[1]) dropped.add(bareIndexName(drop[1]));
    const create = CREATE_INDEX_CONCURRENTLY.exec(text);
    if (create?.[1] && !dropped.has(bareIndexName(create[1]))) {
      problems.push(
        `builds index ${bareIndexName(create[1])} without first running DROP INDEX CONCURRENTLY IF EXISTS on it ` +
          "(an interrupted build leaves an INVALID index that IF NOT EXISTS would keep)",
      );
    }
  }
  return problems;
}
