/**
 * Redirects for pages that moved (`redirects.json`, read by `docusaurus.config.ts`).
 *
 * SCP-2 (#8021) renamed the Catalog pages to API Library; every old URL must still answer.
 */
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import {describe, it} from 'node:test';
import {fileURLToPath} from 'node:url';

import {docRoute} from '../scripts/lib/links.mjs';
import {listPages} from '../scripts/lib/pages.mjs';

const SITE = path.join(path.dirname(fileURLToPath(import.meta.url)), '..');
const DOCS = path.join(SITE, 'docs');

/** The redirects the site serves. */
const REDIRECTS = JSON.parse(fs.readFileSync(path.join(SITE, 'redirects.json'), 'utf8')).redirects;

/** Every route a doc page is served at. */
const ROUTES = new Set(listPages(DOCS).map((file) => docRoute(path.relative(DOCS, file), fs.readFileSync(file, 'utf8'))));

/** The URLs the Catalog pages had before they were renamed to API Library. */
const OLD_CATALOG_URLS = [
  '/bring-in/catalog',
  '/bring-in/catalog-and-projects',
  '/bring-in/catalog-format-details',
  '/bring-in/catalog-refresh',
  '/getting-started/projects-catalog-openapi-arazzo',
  '/reference/catalog-journey',
  '/ship/export-catalog-items',
];

describe('redirects.json', () => {
  it('sends every redirect to a page that exists', () => {
    for (const {from, to} of REDIRECTS) {
      assert.ok(ROUTES.has(to), `${from} redirects to ${to}, which is not a page`);
    }
  });

  it('never redirects from a URL a page still has', () => {
    for (const {from} of REDIRECTS) {
      assert.ok(!ROUTES.has(from), `${from} is still a page, so it cannot redirect`);
    }
  });

  it('lists each old URL once, with no chain', () => {
    const sources = REDIRECTS.map(({from}) => from);
    assert.equal(new Set(sources).size, sources.length, 'a `from` is listed twice');
    for (const {from, to} of REDIRECTS) {
      assert.ok(!sources.includes(to), `${from} redirects to ${to}, which redirects again`);
    }
  });

  it('writes site-absolute paths with no trailing slash', () => {
    for (const {from, to} of REDIRECTS) {
      for (const url of [from, to]) {
        assert.match(url, /^\/[a-z0-9/-]+[a-z0-9]$/, `${url} is not a site path`);
      }
    }
  });

  it('redirects every old Catalog URL to its API Library page (#8021)', () => {
    const byFrom = new Map(REDIRECTS.map(({from, to}) => [from, to]));
    for (const url of OLD_CATALOG_URLS) {
      assert.ok(byFrom.has(url), `${url} has no redirect`);
      assert.doesNotMatch(byFrom.get(url), /catalog/, `${url} redirects to a URL that still says catalog`);
    }
  });

  it('is what the site config serves', () => {
    const config = fs.readFileSync(path.join(SITE, 'docusaurus.config.ts'), 'utf8');
    assert.match(config, /@docusaurus\/plugin-client-redirects/);
    assert.match(config, /redirects\.json/);
  });
});
