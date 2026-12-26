/** `kysely` is ESM-only; the server auth config needs only the Postgres dialect (#8251). */
export class PostgresDialect {
  constructor(readonly config: unknown) {}
}
