/** The start-up warning about a database role that can write (REL-8, #8096). */

import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { query } = vi.hoisted(() => ({ query: vi.fn() }));
vi.mock('../db/db', () => ({ default: { query } }));

import { register } from '../../src/instrumentation';
import { warnIfRoleCanWrite } from '../db/roleCheck';

describe('the start-up role check', () => {
  const warn = vi.spyOn(console, 'warn').mockImplementation(() => {});
  const error = vi.spyOn(console, 'error').mockImplementation(() => {});

  beforeEach(() => {
    query.mockReset();
    warn.mockClear();
    error.mockClear();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('warns once, naming the role, when it can write', async () => {
    query.mockResolvedValue({ rows: [{ role: 'postgres', can_write: true }] });
    await warnIfRoleCanWrite();
    expect(warn).toHaveBeenCalledTimes(1);
    expect(warn.mock.calls[0][0]).toContain('"postgres" can write');
    expect(warn.mock.calls[0][0]).toContain('apiome_browse_ro');
  });

  it('says nothing when the role only reads', async () => {
    query.mockResolvedValue({ rows: [{ role: 'apiome_browse_ro', can_write: false }] });
    await warnIfRoleCanWrite();
    expect(warn).not.toHaveBeenCalled();
  });

  it('logs and carries on when the database does not answer', async () => {
    query.mockRejectedValue(new Error('connect ECONNREFUSED'));
    await expect(warnIfRoleCanWrite()).resolves.toBeUndefined();
    expect(warn).not.toHaveBeenCalled();
    expect(error).toHaveBeenCalledTimes(1);
  });

  it('runs on a production Node.js server only', async () => {
    query.mockResolvedValue({ rows: [{ role: 'postgres', can_write: true }] });
    for (const [runtime, mode] of [['nodejs', 'development'], ['edge', 'production']]) {
      vi.stubEnv('NEXT_RUNTIME', runtime);
      vi.stubEnv('NODE_ENV', mode);
      await register();
    }
    expect(query).not.toHaveBeenCalled();
    vi.stubEnv('NEXT_RUNTIME', 'nodejs');
    vi.stubEnv('NODE_ENV', 'production');
    vi.stubEnv('NEXT_PUBLIC_REST_API_BASE_URL', 'https://api.example.com/v1');
    await register();
    await vi.waitFor(() => expect(warn).toHaveBeenCalledTimes(1));
  });
});
