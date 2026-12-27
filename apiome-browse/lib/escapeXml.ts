/**
 * Escape the five XML-significant characters, so text can sit in an XML or HTML element or a
 * quoted attribute without ending it.
 *
 * @param raw - The text to interpolate.
 * @returns The text with `&`, `<`, `>`, `"` and `'` as entities.
 */
export function escapeXml(raw: string): string {
  return raw
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&apos;');
}
