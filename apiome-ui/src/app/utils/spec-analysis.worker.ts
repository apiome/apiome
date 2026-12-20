/**
 * The Web Worker that parses and analyzes specifications off the main thread (RCU-56, #7860).
 * `spec-analysis-client.ts` is the page's side of it.
 */

import { handleSpecAnalysisRequest, type SpecAnalysisMessage, type SpecAnalysisRequest } from './spec-analysis-requests';

/** The worker's global scope; the app compiles against the DOM library, which types it as a window. */
const scope = globalThis as unknown as {
  postMessage: (message: SpecAnalysisMessage) => void;
  onmessage: ((event: MessageEvent<SpecAnalysisRequest>) => void) | null;
};

scope.onmessage = (event) => {
  void handleSpecAnalysisRequest(event.data).then((message) => scope.postMessage(message));
};

scope.postMessage({ type: 'ready' });
