/**
 * The CLI ↔ UI parity gate for Contracts (SCT-6.9, #7411).
 *
 * Fails CI when an `apiome contract` command has no ledger row, when a Contracts write route
 * (`POST` / `PUT` / `PATCH` / `DELETE` under `src/app/api/contracts`) has no ledger row, or when
 * either side of a row is missing without a written reason. The ledger is
 * `docs/contract-parity-ledger.json`; the commands come from `apiome-cli/contract-commands.json`,
 * which apiome-cli renders from Typer and checks fresh in `tests/test_contract_command_list.py`.
 *
 * The checker is the Pacts one (`helpers/pact-parity.ts`, PFX-8.2) given the Contracts group, and
 * its failure paths are tested in `pact-parity-ledger.test.ts`; here, the real tree, and one proof
 * per direction that a missing row fails with the Contracts wording.
 *
 * `otherCommands` (SCT-9.5, #7480) lists commands of another group that a Contracts page does too:
 * `apiome schema test` is the Check page's **A schema**.
 */

import { existsSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import { schemaCommandSurfaces } from '../lib/contracts-check-schema';
import {
  checkParity,
  CONTRACT_GROUP,
  exportedWriteMethods,
  MONOREPO_ROOT,
  PACKAGE_ROOT,
  readParityInputs,
  type ParityInputs,
} from './helpers/pact-parity';

const REAL = readParityInputs(CONTRACT_GROUP);

describe('the Contracts parity ledger', () => {
  it('agrees with the CLI, the pages and the Contracts write routes', () => {
    expect(checkParity(REAL, CONTRACT_GROUP)).toEqual([]);
  });

  it('reads every `apiome contract` command, `runs` ones included, and every Contracts write route', () => {
    const names = REAL.commands.map((command) => command.name);
    expect(names).toEqual(expect.arrayContaining(['check', 'trace', 'test', 'suite', 'push', 'pull', 'runs list', 'runs show']));
    expect(REAL.writeHandlers.length).toBeGreaterThanOrEqual(14);
    expect(REAL.writeHandlers).toContainEqual({ method: 'POST', bff: '/api/contracts/[slug]/runs' });
    expect(REAL.writeHandlers).toContainEqual({ method: 'DELETE', bff: '/api/contracts/[slug]/cases/[caseId]' });
  });

  it('lists `apiome contract suite` with its screen or its reason', () => {
    const suite = REAL.ledger.commands.find((row) => row.cli === 'suite');
    expect(suite?.ui ?? suite?.reason).toBeTruthy();
  });

  it('keeps Pacts and Contracts apart: no ledger names the other area', () => {
    for (const row of REAL.ledger.commands) expect(`${row.ui} ${row.rest}`).not.toMatch(/pact/i);
    for (const row of REAL.ledger.writeRoutes) expect(`${row.bff} ${row.ui} ${row.rest}`).not.toMatch(/pact/i);
  });
});

describe('commands outside `apiome contract` that a Contracts page does too (SCT-9.5, #7480)', () => {
  /** A row of the ledger's `otherCommands`. */
  interface OtherCommandRow {
    command: string;
    ui: string;
    bff: string;
    rest: string;
  }
  const rows = (REAL.ledger as unknown as { otherCommands?: OtherCommandRow[] }).otherCommands ?? [];

  it('lists `apiome schema test` on the Check page and in the case editor (SCT-9.8)', () => {
    for (const ui of ['/ade/dashboard/contracts/check', '/ade/dashboard/contracts/contracts/[slug]']) {
      expect(rows).toContainEqual({
        command: 'schema test',
        ui,
        bff: 'POST /api/schemas/validate',
        rest: 'POST /v1/tenants/{tenant}/schemas/{ref}/validate',
      });
    }
  });

  it('holds each row to a real page, a real route, the CLI reference and its own group', () => {
    for (const row of rows) {
      expect(REAL.pages).toContain(row.ui);
      expect(row.rest).toMatch(/^(GET|POST|PUT|PATCH|DELETE) \/v1\//);
      const [method, bff] = row.bff.split(' ');
      const route = join(PACKAGE_ROOT, 'src', 'app', ...bff.split('/').filter(Boolean), 'route.ts');
      expect(existsSync(route)).toBe(true);
      expect(exportedWriteMethods(readFileSync(route, 'utf8'))).toContain(method);
      // An `apiome contract` command belongs in `commands`, where the gate checks it in both directions.
      const [group, ...name] = row.command.split(' ');
      expect(group).not.toBe(CONTRACT_GROUP.name);
      const reference = join(MONOREPO_ROOT, 'apiome-docs', 'docs', 'reference', 'cli', `${group}.md`);
      expect(readFileSync(reference, 'utf8')).toContain(`## apiome ${[group, ...name].join(' ')} `);
      expect(`${row.ui} ${row.bff} ${row.rest}`).not.toMatch(/pact/i);
    }
  });

  it('is the command the Check page prints for a schema check', () => {
    const [apiome] = schemaCommandSurfaces({ ref: 'project/shop/2.0.0/Order', profile: 'strict', mode: 'provider', ignore: [], files: [] });
    expect(apiome.text.startsWith('apiome schema test ')).toBe(true);
  });
});

describe('each direction fails in the Contracts wording', () => {
  /** A small, agreeing world. */
  function world(): ParityInputs {
    return {
      commands: [{ name: 'test', summary: '', arguments: [], options: [] }],
      pages: ['/ade/dashboard/contracts/contracts'],
      writeHandlers: [{ method: 'POST', bff: '/api/contracts/[slug]/runs' }],
      ledger: {
        commands: [{ cli: 'test', ui: '/ade/dashboard/contracts/contracts', rest: 'POST /v1/tenants/{tenant}/contracts/{contract}/runs' }],
        writeRoutes: [
          {
            method: 'POST',
            bff: '/api/contracts/[slug]/runs',
            rest: 'POST /v1/tenants/{tenant}/contracts/{contract}/runs',
            ui: '/ade/dashboard/contracts/contracts',
            cli: 'test',
          },
        ],
      },
    };
  }

  it('passes the agreeing world', () => {
    expect(checkParity(world(), CONTRACT_GROUP)).toEqual([]);
  });

  it('fails a command added without a ledger row', () => {
    const inputs = world();
    inputs.commands.push({ name: 'diff', summary: '', arguments: [], options: [] });
    expect(checkParity(inputs, CONTRACT_GROUP)).toEqual([expect.stringContaining('`apiome contract diff` has no ledger row')]);
  });

  it('fails a write route added without a ledger row', () => {
    const inputs = world();
    inputs.writeHandlers.push({ method: 'POST', bff: '/api/contracts/export' });
    expect(checkParity(inputs, CONTRACT_GROUP)).toEqual([
      expect.stringContaining('POST /api/contracts/export is a Contracts write route with no ledger row'),
    ]);
  });

  it('fails a write route with no command and no reason', () => {
    const inputs = world();
    inputs.ledger.writeRoutes[0].cli = null;
    expect(checkParity(inputs, CONTRACT_GROUP)).toEqual([expect.stringContaining('has no `apiome contract` command and no reason')]);
  });
});
