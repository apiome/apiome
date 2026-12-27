/**
 * Read a request body without ever holding more than a cap of it (RCB-7, #7586).
 *
 * `Content-Length` alone is no limit: a chunked request has none, and `request.json()` /
 * `request.text()` then buffer whatever is sent. This counts the bytes as they arrive.
 */

/**
 * Read a request's body as UTF-8 text, giving up at `maxBytes`.
 *
 * @param request - The request; its body is consumed, or cancelled when it is too large.
 * @param maxBytes - The largest body accepted, in bytes.
 * @returns The text (empty for a request without a body), or null when the body is larger than
 *   `maxBytes`. Rejects when the body cannot be read, as `request.text()` does.
 */
export async function readBodyCapped(request: Request, maxBytes: number): Promise<string | null> {
  if (Number(request.headers.get('content-length')) > maxBytes) return null;
  if (!request.body) return '';

  const reader = request.body.getReader();
  const decoder = new TextDecoder();
  let total = 0;
  let text = '';
  for (;;) {
    const { done, value } = await reader.read();
    if (done) return text + decoder.decode();
    total += value.byteLength;
    if (total > maxBytes) {
      // Not awaited: the answer must not wait for the sender.
      reader.cancel().catch(() => {});
      return null;
    }
    text += decoder.decode(value, { stream: true });
  }
}
