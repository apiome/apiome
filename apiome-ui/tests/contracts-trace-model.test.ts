/**
 * The workflow trace page's model — SCT-6.6 (#7408): the address, reading a trace or a HAR, what the check
 * sends, and how a report reads, against REST answers **recorded from the real routes**
 * (`tests/fixtures/contracts-trace-answers.json`, `apiome-rest/tests/test_contract_trace_ui_answers.py`).
 */

import recordedAnswers from './fixtures/contracts-trace-answers.json';
import { parseArazzoWorkflows } from '../src/app/components/ade/workflows/arazzoWorkflowModel';
import type { Json } from '../lib/contracts-check-payload';
import {
  firstStep,
  harExchange,
  mappingRows,
  readInputs,
  readTrace,
  readTraceQuery,
  readTraceReport,
  resultHeading,
  stepRail,
  traceBody,
  traceCase,
  traceCommandSurfaces,
  traceDocument,
  traceProblem,
  traceRoute,
  unsupportedReason,
  type TraceReport,
  type TraceRequest,
  type TraceSource,
} from '../lib/contracts-trace';

type Answer = { trace: Json; body: unknown };
const recorded = recordedAnswers as unknown as Record<string, Answer> & { har: { capture: Json; steps: Json[] } };
const STEPS = parseArazzoWorkflows(recorded.workflows.body).workflows[0].steps;
const sourceOf = (name: string): TraceSource => readTrace(JSON.stringify(recorded[name].trace), `${name}.json`).source!;
const reportOf = (name: string): TraceReport => readTraceReport(recorded[name].body, sourceOf(name).calls)!;
const HAR_TEXT = JSON.stringify(recorded.har.capture);

const request = (source: TraceSource, patch: Partial<TraceRequest> = {}): TraceRequest => ({
  source,
  kept: source.items.map((_, index) => index),
  fixes: new Map(),
  inputs: {},
  workflowId: 'checkout-flow',
  workflowRef: 'project/checkout-flows/1.0.0',
  spec: '',
  ...patch,
});

describe('the address', () => {
  it('keeps the choices and names what it cannot use', () => {
    const state = { project: 'flows', version: '1.0.0', workflow: 'checkout', apiProject: 'shop', apiVersion: '2.0.0' };
    const route = traceRoute(state);
    expect(route).toBe('/ade/dashboard/contracts/workflows?project=flows&version=1.0.0&workflow=checkout&apiProject=shop&apiVersion=2.0.0');
    expect(readTraceQuery(Object.fromEntries(new URL(route, 'http://x').searchParams))).toEqual({ ...state, problems: [] });
    expect(traceRoute({ version: '1.0.0', workflow: 'x' })).toBe('/ade/dashboard/contracts/workflows');
    expect(readTraceQuery({ project: ['a', 'b'], workflow: 'x'.repeat(301) })).toMatchObject({
      project: 'a',
      workflow: '',
      problems: ['The project parameter was given more than once; the first one is used.', 'The workflow parameter is too long to use.'],
    });
  });
});

describe('reading a HAR entry', () => {
  it('makes the exchanges apiome-rest’s own reader makes', () => {
    const entries = (recorded.har.capture.log as { entries: Json[] }).entries;
    // REST adds its defaults when it normalizes; everything else must be the same.
    expect(entries.map((entry) => ({ expect: 'valid', protocol: 'http', ...harExchange(entry) }))).toEqual(recorded.har.steps);
  });
});

describe('the trace given', () => {
  it('reads a trace document and a HAR, and refuses anything else with the reason', () => {
    expect(sourceOf('mapped')).toMatchObject({ kind: 'trace', workflowId: 'checkout-flow', calls: [{ method: 'POST', target: '/carts', status: 201 }, {}, {}] });
    expect(readTrace(HAR_TEXT, 'run.har').source).toMatchObject({ kind: 'har', workflowId: null });
    const problem = (text: string) => readTrace(text, 'x.json').problem;
    expect(readTrace('  ', 'x.json')).toEqual({ source: null, problem: null });
    expect(problem('{')).toMatch(/^x\.json is not JSON/);
    expect(problem('[]')).toBe('x.json is neither a HAR capture nor a trace document.');
    expect(problem('{}')).toContain('it has no “log” and no “steps”');
    expect(problem('{"workflow":"w","steps":[]}')).toBe('x.json holds no calls.');
    expect(problem('{"workflow":"w","steps":[1]}')).toBe('x.json holds a call that is not an object.');
    expect(problem('{"steps":[{}]}')).toBe('x.json does not name its workflow.');
  });

  it('says what stops the check', () => {
    const source = sourceOf('mapped');
    const state = { workflow: 'checkout-flow', source, kept: [0], inputsProblem: 'bad inputs' };
    expect(traceProblem(state)).toBeNull();
    expect(traceProblem({ ...state, source: null })).toBe('Pick a workflow and add a trace.');
    expect(traceProblem({ ...state, workflow: 'other' })).toBe('This trace ran “checkout-flow”. Pick that workflow.');
    expect(traceProblem({ ...state, kept: [] })).toBe('Keep at least one call.');
    expect(traceProblem({ ...state, kept: Array.from({ length: 5001 }, (_, index) => index) })).toBe('A check takes at most 5,000 calls.');
    expect(traceProblem({ ...state, source: readTrace(HAR_TEXT, 'run.har').source })).toBe('bad inputs');
    expect(readInputs('')).toEqual({ inputs: {}, problem: null });
    expect(readInputs('[1]').problem).toBe('The workflow inputs must be a JSON object.');
    expect(readInputs('{').problem).toMatch(/not JSON/);
  });
});

describe('what the check sends', () => {
  it('sends the text as given until a step is fixed', () => {
    const trace = sourceOf('mapped');
    expect(traceBody(request(trace))).toEqual({ workflow: 'project/checkout-flows/1.0.0', workflow_id: 'checkout-flow', input: trace.text });
    const har = readTrace(HAR_TEXT, 'run.har').source!;
    expect(traceBody(request(har, { inputs: { sku: 'A' }, spec: 'project/shop/1.0.0' }))).toMatchObject({ input: HAR_TEXT, inputs: { sku: 'A' }, spec: 'project/shop/1.0.0' });
    const part = JSON.parse(traceBody(request(har, { kept: [1, 3] })).input as string) as { log: { entries: Json[] } };
    expect(part.log.entries).toEqual([har.items[1], har.items[3]]);
  });

  it('sends a trace document with stepId once a step is fixed, and can take a name away', () => {
    const har = readTrace(HAR_TEXT, 'run.har').source!;
    const body = traceBody(request(har, { kept: [0, 4], fixes: new Map([[4, 'addItem']]), inputs: { sku: 'A' } }));
    expect(body.input).toBeUndefined();
    expect(body.trace).toMatchObject({ format: 'apiome.contract.trace/v1', workflow: 'checkout-flow', inputs: { sku: 'A' }, steps: [{ request: { method: 'POST' } }, { stepId: 'addItem' }] });
    expect((body.trace as { steps: Json[] }).steps[0]).not.toHaveProperty('stepId');
    const retried = sourceOf('retried');
    const steps = traceDocument(request(retried, { fixes: new Map([[1, '']]) })).steps as Json[];
    expect(steps[1]).not.toHaveProperty('stepId');
    expect(traceDocument(request(retried))).toEqual(recorded.retried.trace);
  });

  it('keeps a trace as a case that names where its workflow is', () => {
    expect(traceCase(recorded.mapped.trace, 'checkout-flow', 'project/checkout-flows/1.0.0', ' Checkout ')).toEqual({
      kind: 'trace',
      name: 'Checkout',
      trace: { ...recorded.mapped.trace, workflow: { id: 'checkout-flow', revision: 'project/checkout-flows/1.0.0' } },
    });
  });
});

describe('a report', () => {
  const railText = (name: string) => stepRail(STEPS, reportOf(name)).map((step) => `${step.stepId}: ${step.badge.label} — ${step.detail}`);

  it('reads a mapped trace, and says which step is not supported', () => {
    expect(railText('mapped')).toEqual([
      'createCart: Passed — call 1',
      'addItem: Passed — call 2',
      'checkout: Passed — call 3',
      'sendReceipt: Not supported — calls another workflow',
    ]);
    expect(STEPS.map(unsupportedReason)).toEqual([null, null, null, 'sendReceipt calls another workflow (notify).']);
    const report = reportOf('mapped');
    expect(resultHeading(report, stepRail(STEPS, report))).toEqual({ label: 'Passed', status: 'passed' });
    expect(mappingRows(report, sourceOf('mapped').calls, new Set([2])).map((row) => [row.stepId, row.how])).toEqual([
      ['createCart', 'by operation'],
      ['addItem', 'by operation'],
      ['checkout', 'named'],
    ]);
  });

  it('lists a call no step expects and a step no call reached', () => {
    const report = reportOf('unmapped');
    expect(mappingRows(report, sourceOf('unmapped').calls, new Set())[1]).toMatchObject({
      mapped: false,
      stepId: null,
      how: 'No step expects this call here. The call lands on no operation: no path template fits /health.',
    });
    expect(report.order.missing).toEqual(['checkout']);
    expect(railText('unmapped')[2]).toBe('checkout: Failed — missing: no call reached it');
    expect(firstStep(stepRail(STEPS, report))).toBe('checkout');
    expect(resultHeading(report, stepRail(STEPS, report)).label).toBe('Failed — 1 of 4 steps');
  });

  it('reads a failed criterion with what was expected and what came', () => {
    const step = reportOf('criterion').steps[2];
    expect(step.criteria.map((item) => [item.expected, item.actual, item.outcome])).toEqual([
      ['$statusCode == 201', '201 == 201', 'passed'],
      ['jsonpath $.order on $response.body', '{}', 'failed'],
    ]);
    expect(railText('criterion')[2]).toBe('checkout: Failed — call 3 · success criteria');
    // The tables hold the criteria and data flow; only the output that cannot be read is left to list.
    expect(step.findings.map((item) => item.code)).toEqual(['workflow.outputs.unresolved']);
    expect(step.operation?.verdict).toBe('passed');
  });

  it('reads every value passed between steps, equal ones too', () => {
    const step = reportOf('dataflow').steps[1];
    expect(step.dataflow.map((row) => [row.target, row.outcome, row.expected, row.actual])).toEqual([
      ['path parameter id', 'failed', '7', '8'],
      ['header parameter X-Trace', 'passed', 't-1', 't-1'],
      ['body value /sku', 'passed', 'A-1', 'A-1'],
      ['body value /cart', 'passed', 7, 7],
    ]);
    expect(step.dataflow[0].expression).toBe('$steps.createCart.outputs.cartId');
    expect(step.findings).toEqual([]);
    expect(railText('dataflow')[1]).toBe('addItem: Failed — call 2 · data flow');
  });

  it('judges a retried step by its last attempt', () => {
    expect(railText('retried')[0]).toBe('createCart: Passed — calls 1–2 · retried once');
    expect(mappingRows(reportOf('retried'), sourceOf('retried').calls, new Set([1]))[1].how).toBe('named, attempt 2');
  });

  it('names the tied steps of an ambiguous call, and refuses an answer that is no report', () => {
    const report = reportOf('mapped');
    const tied: TraceReport = { ...report, steps: [], order: { ...report.order, unmapped: [{ exchange: 0, reason: 'ambiguous', message: 'm', candidates: ['a', 'b'] }] } };
    expect(mappingRows(tied, sourceOf('mapped').calls, new Set())[0].how).toBe('It fits a and b; pick one.');
    expect(stepRail(STEPS, { ...tied, order: { ...tied.order, missing: [] } })[0].badge.label).toBe('Not taken');
    expect(readTraceReport({ verdict: 'passed' }, [])).toBeNull();
  });
});

describe('the command block', () => {
  it('gives the same check as a command, never the trace', () => {
    const har = readTrace(HAR_TEXT, 'checkout run.har').source;
    const [cli, rest] = traceCommandSurfaces({ project: 'flows', version: '1.0.0', workflow: 'checkout', spec: 'project/shop/1.0.0', source: har, hasInputs: true });
    expect(cli.text).toContain("apiome contract trace 'checkout run.har'");
    for (const part of ['--project flows --version 1.0.0 --workflow checkout', '--spec project/shop/1.0.0', '--inputs inputs.json', '--from har']) expect(cli.text).toContain(part);
    expect(rest.text).toContain('POST /v1/tenants/{tenant}/contracts/check-trace');
    expect(cli.text + rest.text).not.toContain('shop.example.com');
    expect(traceCommandSurfaces({ project: '', version: '', workflow: '', spec: '', source: null, hasInputs: false })[0].text).toContain('--workflow \'<workflow>\'');
  });
});
