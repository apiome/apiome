/**
 * The Git import panel's account and file gates (RCU-70, #7874).
 *
 * Every linked account used to be listed though only GitHub has repository routes, and the file
 * gate refused `.graphql` / `.proto` files that the panel's own text says are supported.
 */

import * as fs from 'fs';
import * as path from 'path';

import {
  GIT_IMPORT_PROVIDERS,
  describeGitImportExtensions,
  gitImportSpecExtensions,
  isGitImportAccount,
  isGitImportSpecFile,
} from '../src/app/components/ade/dashboard/gitImportModel';
import { FALLBACK_IMPORT_FILE_EXTENSIONS } from '../src/app/components/ade/dashboard/importSourceCatalog';

describe('which linked accounts the panel lists', () => {
  it('lists GitHub accounts, whatever the provider’s casing', () => {
    expect(isGitImportAccount({ provider: 'github' })).toBe(true);
    expect(isGitImportAccount({ provider: 'GitHub' })).toBe(true);
  });

  it.each(['google', 'gitlab', 'aws', 'microsoft', '', null, undefined])(
    'does not list a %p account',
    (provider) => {
      expect(isGitImportAccount({ provider })).toBe(false);
    },
  );

  it('names only providers that have repository routes', () => {
    const ssoRoutes = path.join(__dirname, '../src/app/api/sso');
    for (const provider of GIT_IMPORT_PROVIDERS) {
      for (const route of ['repos', 'files', 'content']) {
        expect(fs.existsSync(path.join(ssoRoutes, provider, route))).toBe(true);
      }
    }
  });
});

describe('which files the panel opens', () => {
  const extensions = gitImportSpecExtensions();

  it('derives the extensions from the supported formats, without archives', () => {
    expect(extensions).toEqual(FALLBACK_IMPORT_FILE_EXTENSIONS.filter((ext) => ext !== '.zip'));
    expect(gitImportSpecExtensions([])).toEqual(extensions);
    expect(gitImportSpecExtensions(null)).toEqual(extensions);
  });

  it('follows the registry list when one is given', () => {
    expect(gitImportSpecExtensions(['.YAML', '.wsdl', '.zip'])).toEqual(['.yaml', '.wsdl']);
  });

  it.each(['schema.graphql', 'schema.gql', 'service.proto', 'api.raml', 'user.avsc', 'svc.thrift'])(
    'opens %s, which the panel says is supported',
    (name) => {
      expect(isGitImportSpecFile(name, extensions)).toBe(true);
    },
  );

  it.each(['openapi.yaml', 'spec.yml', 'api.JSON', 'openapi', 'swagger.txt'])('still opens %s', (name) => {
    expect(isGitImportSpecFile(name, extensions)).toBe(true);
  });

  it.each(['README.md', 'logo.png', 'bundle.zip', 'Makefile'])('does not open %s', (name) => {
    expect(isGitImportSpecFile(name, extensions)).toBe(false);
  });

  it('describes the extensions for an error message', () => {
    expect(describeGitImportExtensions(['.yaml', '.yml', '.json'])).toBe('.yaml, .yml, .json');
    expect(describeGitImportExtensions(['.a', '.b', '.c'], 2)).toBe('.a, .b and 1 more');
  });
});
