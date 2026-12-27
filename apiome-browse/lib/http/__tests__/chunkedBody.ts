/**
 * Test helper: a request body without a `Content-Length`, which counts how much of it is read.
 *
 * @param chunkBytes - The size of each chunk.
 * @param chunks - How many chunks the body has.
 * @returns The stream, and the number of chunks read from it so far.
 */
export function chunkedBody(
  chunkBytes: number,
  chunks: number
): { stream: ReadableStream<Uint8Array>; pulled: () => number } {
  let pulled = 0;
  const stream = new ReadableStream<Uint8Array>({
    pull(controller) {
      if (pulled === chunks) {
        controller.close();
        return;
      }
      pulled += 1;
      controller.enqueue(new Uint8Array(chunkBytes).fill(0x20));
    },
  });
  return { stream, pulled: () => pulled };
}
