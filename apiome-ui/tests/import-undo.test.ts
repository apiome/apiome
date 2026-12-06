/**
 * lib/import-undo — what "Undo import" says it removes (RCU-28, #7832).
 */

import { describe, expect, test } from '@jest/globals';
import { describeImportUndo } from '../lib/import-undo';

describe('describeImportUndo', () => {
  test('an import that created its project deletes the project, named', () => {
    const copy = describeImportUndo({ projectCreated: true, projectName: 'Shop', versionLabel: '1.0.0' });
    expect(copy.buttonLabel).toBe('Undo import');
    expect(copy.title).toBe('Delete project "Shop"?');
    expect(copy.confirmLabel).toBe('Delete project');
  });

  test('an import into an existing project removes only its version and keeps the project', () => {
    const copy = describeImportUndo({ projectCreated: false, projectName: 'Shop', versionLabel: '2.0.0' });
    expect(copy.buttonLabel).toBe('Remove imported version');
    expect(copy.title).toBe('Remove version "2.0.0" from "Shop"?');
    expect(copy.message).toContain('The project and its other versions are kept.');
    expect(copy.confirmLabel).toBe('Remove version');
    expect(`${copy.title} ${copy.message} ${copy.confirmLabel}`).not.toMatch(/delete project/i);
  });

  test('falls back to generic nouns without names', () => {
    const copy = describeImportUndo({ projectCreated: false, projectName: '  ', versionLabel: null });
    expect(copy.title).toBe('Remove the imported version from this project?');
  });
});
