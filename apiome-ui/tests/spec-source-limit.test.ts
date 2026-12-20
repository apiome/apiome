/** The size check before the import wizard reads a file (RCU-56, #7860). */

import { MAX_SPEC_SOURCE_BYTES, parseByteSize, specFileTooLarge } from '../src/app/utils/spec-source-limit';

describe('spec source limit', () => {
  test.each([
    ['25mb', 25 * 1024 * 1024],
    ['1.5 MB', 1.5 * 1024 * 1024],
    ['512kb', 512 * 1024],
    ['1gb', 1024 ** 3],
    ['100', 100],
    ['lots', null],
    ['', null],
  ])('reads %p', (size, bytes) => {
    expect(parseByteSize(size)).toBe(bytes);
  });

  test('accepts a file at the limit and names the sizes of a larger one', () => {
    expect(MAX_SPEC_SOURCE_BYTES).toBe(25 * 1024 * 1024);
    expect(specFileTooLarge({ name: 'a.yaml', size: MAX_SPEC_SOURCE_BYTES })).toBeNull();
    expect(specFileTooLarge({ name: 'a.yaml', size: 40.25 * 1024 * 1024 })).toBe(
      'a.yaml is 40.3 MB. The import wizard reads files up to 25 MB.'
    );
  });
});
