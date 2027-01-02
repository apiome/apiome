/**
 * The server's side: check a report, limit it and pass it on to REST: re-export of the module shared with apiome-ui (OPS-1.15, #8188).
 *
 * `apiome-ui/lib/browser-timings/endpoint.ts` is the one source, so the web app and Browse send and accept the same
 * report. This file is a re-export and never a fork: nothing may be added here.
 */

export * from '../../../apiome-ui/lib/browser-timings/endpoint';
