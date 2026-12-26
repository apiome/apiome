# Tests

## Import Validation Test Suite

The import validation test suite (`import-validation.test.ts`) ensures data integrity and prevents regressions in the import pipeline.

### Overview

This test suite:
- ✅ Imports all OpenAPI examples from `examples/openapi/`
- ✅ Re-exports the imported data from the database
- ✅ Validates data integrity (schemas, properties, relationships)
- ✅ Detects regressions in the import functionality
- ✅ Uses isolated test database for fast, reliable testing

### Running Tests

```bash
# Run all tests
yarn test

# Run import validation tests only
yarn test import-validation

# Run with coverage
yarn test --coverage

# Run in watch mode
yarn test --watch

# Run with verbose output
yarn test --verbose
```

### Test Categories

#### 1. Basic Examples
Tests fundamental import features:
- Numeric constraints
- Array constraints
- Object properties
- Constants and negation

#### 2. Advanced Features
Tests complex OpenAPI 3.1 features:
- Discriminator mapping
- Prefix items (tuples)
- Comprehensive features
- Conditional schemas

#### 3. Composition Features
Tests schema composition:
- allOf (inheritance)
- oneOf (polymorphism)
- anyOf (flexible composition)
- Combined composition

#### 4. Regression Tests
Tests specific bug fixes and edge cases:
- Property conflicts
- Property edge cases
- Mixed properties
- Property reuse

#### 5. Data Integrity Tests
Validates data preservation:
- Schema properties
- Property descriptions
- Extension properties (x-*)
- Relationship integrity

#### 6. Smoke Tests
Imports all examples to ensure none fail

### Test Database

Most suites mock the database pool. The **real-PostgreSQL suites** run against a database migrated
to head by the apiome-db CLI; each names the variable that holds its URL through
`tests/helpers/database-suite.ts` (RCU-67, #7871):

| Suite | Variable |
|---|---|
| `action-guard-db.test.ts` | `ACTION_GUARD_TEST_DATABASE_URL` |
| `home-membership-db.test.ts` | `HOME_MEMBERSHIP_TEST_DATABASE_URL` |
| `import-staging-db.test.ts` | `IMPORT_STAGING_TEST_DATABASE_URL` |
| `import-tenant-scope-db.test.ts` | `TENANT_SCOPE_TEST_DATABASE_URL` |
| `plan-limits-db.test.ts` | `PLAN_LIMITS_TEST_DATABASE_URL` |
| `project-edit-delete-db.test.ts` | `PROJECT_WRITES_TEST_DATABASE_URL` |

```bash
createdb apiome_ui_test
node apiome-db/dist/cli.js migrate --database-url postgresql://localhost:5432/apiome_ui_test
U=postgresql://localhost:5432/apiome_ui_test
ACTION_GUARD_TEST_DATABASE_URL=$U IMPORT_STAGING_TEST_DATABASE_URL=$U TENANT_SCOPE_TEST_DATABASE_URL=$U \
PLAN_LIMITS_TEST_DATABASE_URL=$U PROJECT_WRITES_TEST_DATABASE_URL=$U HOME_MEMBERSHIP_TEST_DATABASE_URL=$U \
  yarn workspace apiome-ui jest tests/action-guard-db.test.ts tests/import-staging-db.test.ts \
  tests/import-tenant-scope-db.test.ts tests/plan-limits-db.test.ts \
  tests/project-edit-delete-db.test.ts tests/home-membership-db.test.ts
```

Without its variable a suite is skipped locally. CI sets `APIOME_UI_REQUIRE_DB_SUITES=1`, which turns
a missing variable into a failure, and `tests/ci-gates.test.ts` checks that the workflow sets every
variable a suite names. Each suite creates its own workspaces and users and removes what it wrote.

### The session in tests

`lib/auth/server-session` is not mapped to a stub for every suite. A component test (`*.test.tsx`)
gets the signed-out stub (`tests/__mocks__/server-session.ts`) from `tests/setup.ts`; a server test
(`*.test.ts`) gets the real module, so it must mock the session it runs as:

```typescript
jest.mock('../lib/auth/server-session', () => jest.requireActual('./__mocks__/server-session'));
```

### Adding New Tests

When adding new example files to `examples/openapi/`:

1. The smoke test will automatically include it
2. Add specific validation tests if the file demonstrates unique features
3. Follow the existing test structure:

```typescript
test('should import XX-feature-name.yaml', async () => {
  const filePath = path.join(EXAMPLES_DIR, 'XX-feature-name.yaml');
  const result = await importOpenApiFile(filePath);

  expect(result.errors).toBe(0);
  expect(result.classesCreated).toBeGreaterThan(0);

  // Export and validate specific features
  const exported = await exportClasses(result.versionId);
  // Add assertions...
});
```

### Continuous Integration

`.github/workflows/apiome-ui.yml` runs on every pull request that touches apiome-ui (RCU-67, #7871):

1. `yarn install --immutable` — a `yarn.lock` out of step with the `package.json` files fails.
2. `yarn lint --max-warnings=0` — every rule is an error. The violations that existed when the gate
   was switched on are listed in `eslint-suppressions.json`, so only a new one fails. After fixing
   listed ones, run `yarn lint --prune-suppressions` and commit the smaller file; never run
   `--suppress-all` to let a new violation through.
3. The apiome-db migrations are applied to the job's PostgreSQL container, and the real-PostgreSQL
   suites above run against it.
4. `yarn test:coverage` — every suite, with the coverage floor in `jest.config.ts`
   (`coverageThreshold`). Raise the floor as coverage grows; do not lower it to pass a pull request.
5. `yarn build` with Next's production configuration.

The browser suites run in their own workflows: see `e2e/README.md`.

### Troubleshooting

**Database connection errors:**
- Ensure PostgreSQL is running
- Check environment variables
- Verify test database exists

**Import failures:**
- Check example file syntax
- Review import logs
- Validate schema structure

**Test timeout:**
- Increase timeout in `jest.config.ts`
- Optimize import operations
- Check database performance

## Other Tests Directory

This directory contains test files for the Apiome UI utilities.

## Running Tests

The test files in this directory are excluded from the Next.js build process.

### TypeScript DTO Generator Test

To run the TypeScript DTO generator test:

```bash
npx ts-node tests/test-typescript-dto.ts
```

Or with Node.js directly:

```bash
node -r ts-node/register tests/test-typescript-dto.ts
```

## Test Files

- `test-typescript-dto.ts` - Tests the TypeScript DTO generator utility
  - Validates interface generation
  - Tests nested object handling
  - Verifies composition types (allOf, oneOf, anyOf)
  - Checks enum generation
  - Validates required vs optional properties

## Note

These test files are excluded from the TypeScript compilation in `tsconfig.json` to prevent them from being included in the Next.js build process.

