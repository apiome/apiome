/**
 * Specifications are parsed and analyzed in a Web Worker (RCU-56, #7860): the page's side of it, with
 * a fake worker that runs the real request handler, and the fallback when there is no worker.
 */

import type { SpecAnalysisMessage, SpecAnalysisRequest } from '../src/app/utils/spec-analysis-requests';

const SPEC = 'openapi: 3.1.0\ninfo: { title: Shop, version: 1.0.0 }\npaths: {}\n';

/** Stands in for the browser's worker; each test decides how it answers. */
class FakeWorker {
  onmessage: ((event: { data: SpecAnalysisMessage }) => void) | null = null;
  onerror: ((event: { preventDefault: () => void }) => void) | null = null;
  requests: SpecAnalysisRequest[] = [];
  terminated = false;
  postMessage(request: SpecAnalysisRequest) {
    this.requests.push(request);
  }
  terminate() {
    this.terminated = true;
  }
  ready() {
    this.onmessage?.({ data: { type: 'ready' } });
  }
  fail() {
    this.onerror?.({ preventDefault: () => undefined });
  }
}

/** Load the client afresh (it keeps its worker) with the given worker factory. */
function loadClient(createWorker: () => FakeWorker | null) {
  jest.resetModules();
  jest.doMock('../src/app/utils/create-spec-analysis-worker', () => ({ createSpecAnalysisWorker: createWorker }));
  // eslint-disable-next-line @typescript-eslint/no-require-imports
  return require('../src/app/utils/spec-analysis-client') as typeof import('../src/app/utils/spec-analysis-client');
}

describe('spec-analysis-client', () => {
  test('asks one worker for everything and matches answers to requests', async () => {
    const { handleSpecAnalysisRequest } = await import('../src/app/utils/spec-analysis-requests');
    const worker = new FakeWorker();
    const create = jest.fn(() => worker);
    const client = loadClient(create);

    const metadata = client.extractFileMetadataInWorker(SPEC);
    const analysis = client.analyzeSpecificationInWorker(SPEC, 'shop.yaml');
    worker.ready();
    expect(worker.requests.map((request) => request.type)).toEqual(['metadata', 'analyze']);
    for (const request of [...worker.requests].reverse()) {
      worker.onmessage?.({ data: await handleSpecAnalysisRequest(request) });
    }

    expect((await metadata).title).toBe('Shop');
    expect((await analysis).isValid).toBe(true);
    expect(create).toHaveBeenCalledTimes(1);
  });

  test('a failure answer rejects its request only', async () => {
    const worker = new FakeWorker();
    const client = loadClient(() => worker);
    const analysis = client.analyzeSpecificationInWorker(SPEC, 'shop.yaml');
    worker.onmessage?.({ data: { type: 'failure', id: worker.requests[0].id, message: 'boom' } });
    await expect(analysis).rejects.toThrow('boom');
    expect(worker.terminated).toBe(false);
  });

  test.each([
    ['there are no workers', () => null],
    ['starting one throws', () => { throw new Error('blocked'); }],
  ])('analyzes on the main thread when %s', async (_name, create) => {
    const client = loadClient(create);
    expect((await client.analyzeSpecificationInWorker(SPEC, 'shop.yaml')).isValid).toBe(true);
    expect((await client.extractFileMetadataInWorker(SPEC)).title).toBe('Shop');
  });

  test('analyzes on the main thread when the worker never loads, and does not try it again', async () => {
    const worker = new FakeWorker();
    const create = jest.fn(() => worker);
    const client = loadClient(create);
    const analysis = client.analyzeSpecificationInWorker(SPEC, 'shop.yaml');
    worker.fail();
    expect((await analysis).isValid).toBe(true);
    await client.extractFileMetadataInWorker(SPEC);
    expect(create).toHaveBeenCalledTimes(1);
  });

  test('a worker that dies on a document fails the request, and the next one gets a new worker', async () => {
    const workers = [new FakeWorker(), new FakeWorker()];
    let started = 0;
    const client = loadClient(() => workers[started++]);
    const analysis = client.analyzeSpecificationInWorker(SPEC, 'huge.yaml');
    workers[0].ready();
    workers[0].fail();
    await expect(analysis).rejects.toThrow(/too large for this browser/);
    expect(workers[0].terminated).toBe(true);

    void client.extractFileMetadataInWorker(SPEC);
    expect(workers[1].requests).toHaveLength(1);
  });
});

describe('handleSpecAnalysisRequest', () => {
  test('previewing a text and then analyzing it parses it once', async () => {
    jest.resetModules();
    const analyzer = await import('../src/app/utils/openapi-analyzer');
    const parse = jest.spyOn(analyzer, 'parseSpecification');
    const { handleSpecAnalysisRequest } = await import('../src/app/utils/spec-analysis-requests');

    await handleSpecAnalysisRequest({ id: 1, type: 'metadata', content: SPEC });
    const first = await handleSpecAnalysisRequest({ id: 2, type: 'analyze', content: SPEC, fileName: 'a.yaml' });
    expect(first).toMatchObject({ type: 'answer', id: 2, result: { isValid: true } });
    expect(parse).toHaveBeenCalledTimes(1);

    // The parsed text was handed over: analyzing again must not share it.
    await handleSpecAnalysisRequest({ id: 3, type: 'analyze', content: SPEC, fileName: 'a.yaml' });
    expect(parse).toHaveBeenCalledTimes(2);
  });
});
