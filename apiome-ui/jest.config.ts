import type { Config } from 'jest';

const config: Config = {
  preset: 'ts-jest',
  testEnvironment: 'jsdom', // Changed from 'node' to support React components
  roots: ['<rootDir>/tests'],
  testMatch: ['**/*.test.ts', '**/*.test.tsx'], // Added tsx
  moduleFileExtensions: ['ts', 'tsx', 'js', 'jsx', 'json', 'node'],
  collectCoverageFrom: [
    'lib/**/*.{ts,tsx}',
    'src/**/*.{ts,tsx}',
    '!lib/**/*.d.ts',
    '!lib/**/*.test.{ts,tsx}',
    '!src/**/*.test.{ts,tsx}',
  ],
  coverageDirectory: 'coverage',
  // `text-summary` gives a compact console table; `json-summary` writes
  // coverage/coverage-summary.json which CI parses into the job summary (RC1-3.1, #3616).
  coverageReporters: ['text', 'text-summary', 'json-summary', 'lcov', 'html'],
  // The coverage floor (RCU-67, #7871), checked whenever coverage is collected (`yarn test:coverage`,
  // which CI runs). Set about a point under main's totals on 2026-12-07 (statements 88.1 %,
  // branches 79.6 %, functions 85.7 %, lines 89.9 %): a change that drops coverage below it fails.
  // Raise it as coverage grows; never lower it to make a pull request pass. Running a few files with
  // `--coverage` reads as far below the floor, so pass `--coverage=false` (or use `yarn test`) there.
  coverageThreshold: {
    global: { statements: 87, branches: 78, functions: 84, lines: 89 },
  },
  transform: {
    '^.+\\.[tj]sx?$': ['ts-jest', {
      tsconfig: {
        jsx: 'react-jsx',
        allowJs: true,
        esModuleInterop: true,
        allowSyntheticDefaultImports: true,
      }
    }]
  },
  moduleNameMapper: {
    '^@/(.*)$': '<rootDir>/src/$1',
    '^@lib/(.*)$': '<rootDir>/lib/$1',
    // CSS modules resolve to an identity-object mock so styled components render in tests.
    '\\.module\\.css$': '<rootDir>/tests/__mocks__/css-module.ts',
    // Starting the specification worker needs `import.meta.url`, which CommonJS cannot compile (#7860).
    '(^|/)create-spec-analysis-worker$': '<rootDir>/tests/__mocks__/create-spec-analysis-worker.ts',
    // Plain stylesheet imports (vendor CSS such as `@xyflow/react/dist/style.css`) are a build-time
    // side effect with nothing to assert in jsdom. Must stay *after* the `.module.css` rule above:
    // moduleNameMapper is ordered, and first match wins.
    '\\.css$': '<rootDir>/tests/__mocks__/css-file.ts',
    '^react-markdown$': '<rootDir>/tests/__mocks__/react-markdown.tsx',
    '^remark-gfm$': '<rootDir>/tests/__mocks__/remark-gfm.ts',
    '^rehype-raw$': '<rootDir>/tests/__mocks__/rehype-raw.ts',
    // `lib/auth/server-session` is NOT mapped here (RCU-67, #7871): a mapper replaced it in every
    // suite, so server code was only ever tested signed out. Component tests (`*.test.tsx`) get the
    // signed-out stub from `tests/setup.ts`; a server test mocks the session it needs explicitly.
    // `better-auth` is ESM-only (ts-jest cannot require it). Component tests now transitively import
    // the Better Auth browser client via the OLO-10.12 session compat layer, so stub the two client
    // entrypoints. Server-side better-auth tests still `jest.mock` these, which takes precedence.
    '^better-auth/react$': '<rootDir>/tests/__mocks__/better-auth-react.ts',
    '^better-auth/client/plugins$': '<rootDir>/tests/__mocks__/better-auth-client-plugins.ts',
    // The server instance reaches these two through the OAuth second-factor hook (TFA-1.1 #5655).
    '^better-auth/cookies$': '<rootDir>/tests/__mocks__/better-auth-cookies.ts',
    '^better-auth/crypto$': '<rootDir>/tests/__mocks__/better-auth-crypto.ts',
    // SMS two-factor (OLO-9.51 #5071): the phoneNumber plugin the server instance registers.
    '^better-auth/plugins/phone-number$': '<rootDir>/tests/__mocks__/better-auth-phone-number.ts',
    // Enterprise SSO (EID-1.1 #5011): the plugin and its client are ESM-only too.
    '^@better-auth/sso$': '<rootDir>/tests/__mocks__/better-auth-sso.ts',
    '^@better-auth/sso/client$': '<rootDir>/tests/__mocks__/better-auth-sso-client.ts',
    // ESM-only; reached through the SSO id-token check (`lib/auth/sso-resolution.ts`).
    '^jose$': '<rootDir>/tests/__mocks__/jose.ts',
    // ESM-only; the server instance's database option (`lib/auth/better-auth-database.ts`, #8251).
    '^kysely$': '<rootDir>/tests/__mocks__/kysely.ts',
  },
  transformIgnorePatterns: [
    'node_modules/(?!(react-markdown|remark-gfm|unified|bail|is-plain-obj|trough|vfile|unist-.*|unified|remark-.*|mdast-.*|micromark.*|decode-named-character-reference|character-entities|property-information|hast-util-whitespace|space-separated-tokens|comma-separated-tokens|pretty-bytes|uuid|@xyflow/[^/]+|d3-[^/]+)/)',
  ],
  setupFilesAfterEnv: ['<rootDir>/tests/setup.ts'],
  testTimeout: 30000,

  // Verbose output configuration - provides detailed pass/fail info per test
  verbose: true,
  bail: false,
  notify: false,
  notifyMode: 'failure-change',

  // Built-in reporter with verbose output
  reporters: [
    [
      'default',
      {
        verbose: true,
      }
    ]
  ],

  // Test name pattern for verbose logging
  testNamePattern: '.*',
};

export default config;

