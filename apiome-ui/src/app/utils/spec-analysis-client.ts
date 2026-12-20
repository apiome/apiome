/**
 * Parse and analyze specifications without freezing the page (RCU-56, #7860).
 *
 * The work is done in a Web Worker (`spec-analysis.worker.ts`), started on first use and kept for
 * the page's lifetime. Where a worker cannot be started it is done on the main thread instead.
 */

import {
  analyzeSpecification,
  extractFileMetadata,
  type AnalysisResult,
  type FileMetadataPreview,
} from './openapi-analyzer';
import { createSpecAnalysisWorker } from './create-spec-analysis-worker';
import type { SpecAnalysisMessage, SpecAnalysisRequest } from './spec-analysis-requests';

/** A request without its id, which {@link ask} assigns. */
type Question = { type: 'metadata'; content: string } | { type: 'analyze'; content: string; fileName: string };

/** Thrown to the caller's fallback when the worker never loaded; nothing was wrong with the document. */
class WorkerUnavailableError extends Error {}

/** A request waiting for its answer. */
interface Pending {
  resolve: (result: AnalysisResult | FileMetadataPreview) => void;
  reject: (error: Error) => void;
}

const pending = new Map<number, Pending>();
let worker: Worker | null = null;
/** Whether the worker has loaded: an error before that is the worker's, after it the document's. */
let workerReady = false;
/** Set once a worker could not be started, so it is not tried again. */
let workerUnavailable = false;
let lastId = 0;

/** Stop the worker and fail every request it has not answered. */
function dropWorker(error: Error): void {
  worker?.terminate();
  worker = null;
  workerReady = false;
  const unanswered = Array.from(pending.values());
  pending.clear();
  for (const { reject } of unanswered) reject(error);
}

/** The running worker, started when there is none; null when workers are not available. */
function getWorker(): Worker | null {
  if (worker || workerUnavailable) return worker;
  try {
    worker = createSpecAnalysisWorker();
  } catch {
    worker = null;
  }
  if (!worker) {
    workerUnavailable = true;
    return null;
  }
  worker.onmessage = (event: MessageEvent<SpecAnalysisMessage>) => {
    const message = event.data;
    if (message.type === 'ready') {
      workerReady = true;
      return;
    }
    const request = pending.get(message.id);
    pending.delete(message.id);
    if (message.type === 'answer') request?.resolve(message.result);
    else request?.reject(new Error(message.message));
  };
  worker.onerror = (event) => {
    event.preventDefault?.();
    if (workerReady) {
      // It loaded, then died on a document (out of memory, say). Redoing that work on the main
      // thread would take the page down too; the next request starts a new worker.
      dropWorker(new Error('This document could not be analyzed. It may be too large for this browser.'));
    } else {
      workerUnavailable = true;
      dropWorker(new WorkerUnavailableError('The analysis worker could not be started.'));
    }
  };
  return worker;
}

/**
 * Ask the worker, or do the work here when there is no worker.
 *
 * @param question - the request.
 * @param fallback - the same work on the main thread.
 * @returns the result.
 */
async function ask<T extends AnalysisResult | FileMetadataPreview>(
  question: Question,
  fallback: () => T | Promise<T>
): Promise<T> {
  const target = getWorker();
  if (!target) return fallback();
  const id = ++lastId;
  try {
    return await new Promise<T>((resolve, reject) => {
      pending.set(id, { resolve: resolve as Pending['resolve'], reject });
      const request: SpecAnalysisRequest = { ...question, id };
      target.postMessage(request);
    });
  } catch (error) {
    if (error instanceof WorkerUnavailableError) return fallback();
    throw error;
  }
}

/**
 * {@link analyzeSpecification}, off the main thread.
 *
 * @param content - the source text.
 * @param fileName - its file name.
 * @returns the analysis. Rejects only when the worker died on the document.
 */
export function analyzeSpecificationInWorker(content: string, fileName: string): Promise<AnalysisResult> {
  return ask({ type: 'analyze', content, fileName }, () => analyzeSpecification(content, fileName));
}

/**
 * {@link extractFileMetadata}, off the main thread. Analyzing the same text next reuses its parse.
 *
 * @param content - the source text.
 * @returns what the text is, or why it cannot be read.
 */
export function extractFileMetadataInWorker(content: string): Promise<FileMetadataPreview> {
  return ask({ type: 'metadata', content }, () => extractFileMetadata(content));
}
