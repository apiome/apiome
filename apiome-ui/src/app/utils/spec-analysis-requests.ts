/**
 * What the specification worker is asked and how it answers (RCU-56, #7860). Kept apart from the
 * worker file, which can only run inside a worker.
 */

import {
  analyzeSpecification,
  extractFileMetadata,
  parseSpecification,
  type AnalysisResult,
  type FileMetadataPreview,
  type ParsedSpecification,
} from './openapi-analyzer';

/** A question for the worker. `id` comes back in the answer. */
export type SpecAnalysisRequest =
  | { id: number; type: 'metadata'; content: string }
  | { id: number; type: 'analyze'; content: string; fileName: string };

/** What the worker posts: one `ready` when it has loaded, then one answer per request. */
export type SpecAnalysisMessage =
  | { type: 'ready' }
  | { type: 'answer'; id: number; result: AnalysisResult | FileMetadataPreview }
  | { type: 'failure'; id: number; message: string };

/**
 * The document last previewed. Picking a file previews it and Analyze then reads the same text, so
 * keeping it saves the second parse. Analysis may keep parts of it, so it is handed over, not shared.
 */
let previewed: { content: string; parsed: ParsedSpecification } | null = null;

/**
 * Take the parsed form of a text: the previewed one when it is the same text, else a fresh parse.
 *
 * @param content - the source text.
 * @returns the parsed text. Nothing stays remembered.
 */
function takeParsed(content: string): ParsedSpecification {
  const remembered = previewed;
  previewed = null;
  return remembered?.content === content ? remembered.parsed : parseSpecification(content);
}

/**
 * Answer one request.
 *
 * @param request - the request.
 * @returns the message to post back. Never rejects.
 */
export async function handleSpecAnalysisRequest(request: SpecAnalysisRequest): Promise<SpecAnalysisMessage> {
  const { id, content } = request;
  try {
    const parsed = takeParsed(content);
    if (request.type === 'analyze') {
      return { type: 'answer', id, result: await analyzeSpecification(content, request.fileName, parsed) };
    }
    const result = extractFileMetadata(content, parsed);
    previewed = { content, parsed };
    return { type: 'answer', id, result };
  } catch (error) {
    return { type: 'failure', id, message: error instanceof Error ? error.message : 'Analysis failed' };
  }
}
