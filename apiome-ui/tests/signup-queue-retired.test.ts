/**
 * The sign-up request queue is gone from the app (SGN-1.3 #5652; #7896).
 *
 * `apiome.signup` and `apiome.legacy_signup_invitation` are due to be dropped (#7787), so no app
 * code may read or write them: a query left behind would fail against the missing table.
 */

import fs from 'fs';
import path from 'path';

const ROOT = path.resolve(__dirname, '..');

/** A statement that reads or writes one of the retired tables (not `signup_policy` and friends). */
const RETIRED_TABLE = /(FROM|JOIN|INTO|UPDATE|TRUNCATE)\s+apiome\.(signup|legacy_signup_invitation)\b/i;

/** Every `.ts` / `.tsx` file under a directory. */
function sources(directory: string): string[] {
  return fs.readdirSync(directory, { withFileTypes: true }).flatMap((entry) => {
    const full = path.join(directory, entry.name);
    if (entry.isDirectory()) return entry.name === 'node_modules' ? [] : sources(full);
    return /\.tsx?$/.test(entry.name) ? [full] : [];
  });
}

describe('the retired sign-up queue', () => {
  it('is neither read nor written by app code', () => {
    const users = ['lib', 'src']
      .flatMap((directory) => sources(path.join(ROOT, directory)))
      .filter((file) => RETIRED_TABLE.test(fs.readFileSync(file, 'utf8')));
    expect(users).toEqual([]);
  });

  it('keeps the request and approval actions removed', () => {
    const helper = fs.readFileSync(path.join(ROOT, 'lib/db/helper.ts'), 'utf8');
    const admin = fs.readFileSync(path.join(ROOT, 'lib/db/admin-helper.ts'), 'utf8');
    expect(helper).not.toContain('createSignupRequest');
    for (const name of ['getAllSignups', 'getSignupStats', 'createUserFromSignup', 'deleteSignup']) {
      expect(admin).not.toContain(name);
    }
  });
});
