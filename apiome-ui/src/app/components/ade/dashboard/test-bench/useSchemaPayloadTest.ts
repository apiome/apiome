'use client';

/**
 * The payload test (IXH-5.3, #5115; shared since SCT-9.5, #7480): everything the Test bench does
 * to check one payload against one schema, as a hook, so two screens mount the same test and
 * neither has a copy of it —
 *
 *  - the **Test bench** tab of a version or a Catalog item (`SchemaTestBench`);
 *  - **Check a payload → Against → A schema** in Contracts (`contractsCheck/SchemaCheck`).
 *
 * It owns the picker's data (`/api/schemas/targets`, `/api/primitives`), the picked schema, the
 * payload text, **Validate** (`/api/schemas/validate`, with the strictness, the reading and any
 * ignore rules, so the answer carries a Contracts `report`), the editor marks of the result and
 * **Generate** (`/api/schemas/synthesize`). The host owns the editor's ref and draws the parts (`SchemaTargetPicker`,
 * `BenchPayloadEditor`, `BenchFindingsList`, `BenchGeneratedPanel`) where its layout wants them.
 *
 * {@link validatePayload} is the one call both screens send, so the same payload gets the same
 * result in both.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import type { IgnoreRule, Mode, Profile } from '@lib/contracts-check';
import { judgedEntry, type SchemaEntry } from '@lib/contracts-check-schema';
import { TEST_BENCH_MAX_FINDINGS, TEST_BENCH_PAYLOAD_MAX_BYTES } from '@/app/utils/preview-budgets';
import {
  MARKER_SEVERITY_ERROR,
  buildSchemaRef,
  checkPayloadBudget,
  findingsToMarkers,
  jsonPointerRanges,
  registryRefFromPrimitive,
  schemaTargetOptions,
  type BenchFinding,
  type BenchMarker,
  type BenchSchemaSelection,
  type BenchSurface,
  type BenchSynthesisPayload,
  type BenchSynthesizedInstance,
  type BenchValidationPayload,
  type EditorRange,
  type RegistryTargetOption,
  type SchemaTargetsPayload,
} from '@/app/utils/schema-test-bench';
import type { BenchPayloadEditorHandle } from './BenchPayloadEditor';

/** Monaco `MarkerSeverity.Warning`. */
const MARKER_SEVERITY_WARNING = 4;

/** A minimal primitive row as returned by `/api/primitives`. */
interface PrimitiveRow {
  id?: string;
  name?: string;
  namespace?: string | null;
  schema_id?: string | null;
}

/** How one payload is judged. */
export interface PayloadTestPolicy {
  /** The strictness profile. */
  profile: Profile;
  /** How the payload is read: by the provider, or as the fields a consumer relies on. */
  mode: Mode;
  /** This check's ignore rules (the Contracts page only). */
  ignore?: readonly IgnoreRule[];
}

/**
 * Check one payload against one schema: the call both screens send.
 *
 * Never throws. A payload over the Test bench bound is refused here, with its size; a refusal or
 * a network failure comes back as `{ success: false, ok: false, error }`.
 *
 * @param ref - The schema's whole reference.
 * @param payloadText - The payload exactly as it was typed or read.
 * @param mediaType - How the text is read.
 * @param policy - Strictness, reading and ignore rules.
 * @param options - `detect`: `ref` is a whole version, and the answer suggests schemas of it instead
 *   of a verdict (SCT-9.12).
 * @returns The validate answer.
 */
export async function validatePayload(
  ref: string,
  payloadText: string,
  mediaType: string,
  policy: PayloadTestPolicy,
  options: { detect?: boolean } = {},
): Promise<BenchValidationPayload> {
  const refused = (message: string): BenchValidationPayload => ({ success: false, ok: false, error: { message } });
  const budget = checkPayloadBudget(payloadText, TEST_BENCH_PAYLOAD_MAX_BYTES);
  if (!budget.withinBudget) return refused(budget.message ?? 'The payload is too large to check.');
  try {
    const res = await fetch('/api/schemas/validate', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        ref,
        instance_text: payloadText,
        media_type: mediaType,
        max_findings: TEST_BENCH_MAX_FINDINGS,
        profile: policy.profile,
        mode: policy.mode,
        ...(policy.ignore && policy.ignore.length > 0 ? { ignore: policy.ignore.map((rule) => ({ ...rule })) } : {}),
        ...(options.detect ? { detect: true } : {}),
      }),
    });
    const data = (await res.json()) as BenchValidationPayload & { detail?: { message?: string } | string };
    if (!res.ok || !data.success) {
      const detail = typeof data.detail === 'string' ? data.detail : data.detail?.message;
      return refused(detail || (typeof data.error === 'string' ? data.error : data.error?.message) || 'Validation failed.');
    }
    return data;
  } catch (e) {
    return refused(e instanceof Error ? e.message : 'Validation failed.');
  }
}

/**
 * The editor marks of a result: the judged findings when the contract rules applied (an ignored
 * one leaves no mark), else the validation's own.
 *
 * A finding about something the payload does not have (a missing required property) is marked on
 * the nearest value that holds it.
 *
 * @param answer - The validate answer.
 * @param payloadText - The text the answer is about.
 * @returns One mark per finding.
 */
export function resultMarkers(answer: BenchValidationPayload, payloadText: string): BenchMarker[] {
  const entry = judgedEntry(answer);
  if (!entry) return findingsToMarkers(answer.findings ?? [], payloadText);
  const ranges = jsonPointerRanges(payloadText);
  const top: EditorRange = { startLine: 1, startColumn: 1, endLine: 1, endColumn: 2 };
  return entry.findings.flatMap((finding) => {
    if (finding.ignored) return [];
    let pointer = finding.exchangePointer;
    let range = ranges.get(pointer);
    while (!range && pointer !== '') {
      pointer = pointer.slice(0, pointer.lastIndexOf('/'));
      range = ranges.get(pointer);
    }
    return [
      {
        ...(range ?? top),
        severity: finding.severity === 'error' ? MARKER_SEVERITY_ERROR : MARKER_SEVERITY_WARNING,
        message: `${finding.message} (${finding.code})`,
      },
    ];
  });
}

/**
 * What a result says in one line, for the screen-reader status.
 *
 * @param answer - The validate answer.
 * @returns E.g. `Failed: 2 errors.` or `Payload is valid.`
 */
export function resultStatus(answer: BenchValidationPayload): string {
  if (answer.ok === false) return 'Validation failed.';
  const entry = judgedEntry(answer);
  if (entry) {
    const errors = entry.findings.filter((finding) => !finding.ignored && finding.severity === 'error').length;
    if (entry.verdict === 'passed') return 'The payload passed.';
    if (entry.verdict === 'failed') return `The payload failed: ${errors} error${errors === 1 ? '' : 's'}.`;
    return 'The payload could not be checked.';
  }
  if (answer.valid === true) return 'Payload is valid.';
  if (answer.valid === false) return `Payload is invalid — ${answer.total_findings ?? answer.findings?.length ?? 0} findings.`;
  return 'Validity was not checked.';
}

/** What the hook is told. */
export interface SchemaPayloadTestOptions extends PayloadTestPolicy {
  /** Which kind of artifact the schemas are read from. */
  surface: BenchSurface;
  /** Artifact slug (preferred) or id; `''` while none is chosen. */
  artifact: string;
  /** Version label, revision id or `latest`; `''` while none is chosen. */
  version: string;
  /** Whether the host is on screen; nothing loads until it first is. */
  active: boolean;
  /**
   * The host's ref to its `BenchPayloadEditor`, so a finding can be shown in it. The host owns it —
   * a hook that returned a ref beside its state would make every read of that state a ref read.
   */
  editorRef: React.RefObject<BenchPayloadEditorHandle | null>;
}

/** The payload test, as a host reads and drives it. */
export interface SchemaPayloadTest {
  /** The revision's reference (`project/shop/2.0.0`), or `''` while none is chosen. */
  revisionRef: string;
  /** The revision's targets, or `null` while loading, on failure or with no revision. */
  targets: SchemaTargetsPayload | null;
  targetsError: string | null;
  targetsLoading: boolean;
  /** List the same revision again (after a failure). */
  retryTargets: () => void;
  registryTypes: RegistryTargetOption[];
  /** Whether the registry types were asked for and answered (with types or without). */
  registryRead: boolean;
  /** The picker's options (`schemaTargetOptions`), for a host that selects by reference. */
  options: Map<string, BenchSchemaSelection>;
  /** Builds the full reference of a type key of this revision. */
  refForType: (typeKey: string) => string;
  selection: BenchSchemaSelection | null;
  /** Pick a schema (or clear the pick); the result on screen is forgotten. */
  select: (selection: BenchSchemaSelection | null) => void;
  /** How the picked schema's payloads are read. */
  mediaType: 'application/json' | 'application/xml';
  payloadText: string;
  /** The editor's own change: the content becomes hand-written and its marks are dropped. */
  edit: (text: string) => void;
  /** Put a payload in the editor, with the result it already has (or none). */
  show: (text: string, options?: { synthetic?: boolean; validation?: BenchValidationPayload | null }) => void;
  /** Whether the content came from **Generate**. */
  synthetic: boolean;
  /** The last answer, or `null`. */
  validation: BenchValidationPayload | null;
  /** The last answer's judged entry, when the contract rules applied. */
  entry: SchemaEntry | null;
  markers: BenchMarker[];
  validating: boolean;
  /** The exact text the last passing validation ran over, or `null`. */
  validatedText: string | null;
  /** The exact text the result on screen is about, whatever its verdict, or `null` without a result. */
  checkedText: string | null;
  /**
   * Check the editor's payload against the picked schema.
   *
   * @param changed - Ignore rules that replace the hook's own for this call (a rule just added).
   * @returns The answer, or `null` when no schema is picked.
   */
  validate: (changed?: { ignore?: readonly IgnoreRule[] }) => Promise<BenchValidationPayload | null>;
  /** Forget the result on screen (what it was checked against changed). */
  forget: () => void;
  synthesis: BenchSynthesisPayload | null;
  generating: boolean;
  generate: () => Promise<void>;
  loadInstance: (instance: BenchSynthesizedInstance) => void;
  /** The line a screen reader hears. */
  status: string;
  setStatus: (status: string) => void;
  /** Show where a finding is in the editor: by its pointer, else by its line. */
  reveal: (finding: Pick<BenchFinding, 'pointer' | 'line' | 'column'>) => void;
}

/**
 * Run the payload test for one revision.
 *
 * @param options - The revision, whether the host is on screen, and how payloads are judged.
 * @returns The test's state and actions.
 */
export function useSchemaPayloadTest({ surface, artifact, version, active, profile, mode, ignore, editorRef }: SchemaPayloadTestOptions): SchemaPayloadTest {
  const [activated, setActivated] = useState(false);
  const [targets, setTargets] = useState<SchemaTargetsPayload | null>(null);
  const [targetsError, setTargetsError] = useState<string | null>(null);
  const [targetsLoading, setTargetsLoading] = useState(false);
  // RC6-H3 (#6210): bumped by the targets error's retry, to list the same revision again.
  const [targetsAttempt, setTargetsAttempt] = useState(0);
  const [registryTypes, setRegistryTypes] = useState<RegistryTargetOption[]>([]);
  const [registryRead, setRegistryRead] = useState(false);

  const [selection, setSelection] = useState<BenchSchemaSelection | null>(null);
  const [payloadText, setPayloadText] = useState('');
  const [synthetic, setSynthetic] = useState(false);

  const [validation, setValidation] = useState<BenchValidationPayload | null>(null);
  const [markers, setMarkers] = useState<BenchMarker[]>([]);
  const [validating, setValidating] = useState(false);
  const [validatedText, setValidatedText] = useState<string | null>(null);
  const [checkedText, setCheckedText] = useState<string | null>(null);
  const [synthesis, setSynthesis] = useState<BenchSynthesisPayload | null>(null);
  const [generating, setGenerating] = useState(false);
  const [status, setStatus] = useState('');
  /** Counts checks, so an answer that arrives after a newer one (or after a change) is dropped. */
  const run = useRef(0);

  const revisionRef = useMemo(() => (artifact && version ? buildSchemaRef(surface, artifact, version) : ''), [surface, artifact, version]);
  const refForType = useCallback((typeKey: string) => buildSchemaRef(surface, artifact, version, typeKey), [surface, artifact, version]);
  const mediaType = selection?.mediaType ?? 'application/json';

  // Defer all loading until the host is first shown.
  useEffect(() => {
    if (active) setActivated(true);
  }, [active]);

  const forget = useCallback(() => {
    run.current += 1;
    setValidation(null);
    setMarkers([]);
    setValidatedText(null);
    setCheckedText(null);
    setValidating(false);
  }, []);

  // Another revision has other schemas: the pick, its result and its generated payloads go.
  const lastRevision = useRef(revisionRef);
  useEffect(() => {
    if (lastRevision.current === revisionRef) return;
    lastRevision.current = revisionRef;
    setSelection(null);
    setSynthesis(null);
    forget();
  }, [revisionRef, forget]);

  // Targets for the revision.
  useEffect(() => {
    if (!activated || !revisionRef) {
      setTargets(null);
      setTargetsError(null);
      return undefined;
    }
    let cancelled = false;
    // The last revision's schemas are not this one's: nothing is offered until these are read.
    setTargets(null);
    setTargetsLoading(true);
    setTargetsError(null);
    (async () => {
      try {
        const res = await fetch(`/api/schemas/targets?ref=${encodeURIComponent(revisionRef)}`);
        const data = (await res.json()) as SchemaTargetsPayload & { detail?: { message?: string } };
        if (cancelled) return;
        if (!res.ok || !data.success) {
          setTargets(null);
          setTargetsError(data.detail?.message || data.error || 'Could not list this revision’s schemas.');
        } else {
          setTargets(data);
        }
      } catch (e) {
        if (!cancelled) {
          setTargets(null);
          setTargetsError(e instanceof Error ? e.message : 'Could not list this revision’s schemas.');
        }
      } finally {
        if (!cancelled) setTargetsLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activated, revisionRef, targetsAttempt]);

  // Registry types, once.
  useEffect(() => {
    if (!activated) return undefined;
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch('/api/primitives');
        const data = await res.json();
        if (cancelled || !res.ok || !data?.success) return;
        const rows: PrimitiveRow[] = Array.isArray(data.primitives) ? data.primitives : [];
        const found = rows
          .map((row) => {
            const ref = row.name ? registryRefFromPrimitive({ ...row, name: row.name }) : null;
            return ref ? { ref, label: row.namespace ? `${row.namespace}/${row.name}` : String(row.name) } : null;
          })
          .filter((option): option is RegistryTargetOption => option !== null)
          .sort((a, b) => a.label.localeCompare(b.label));
        setRegistryTypes(found);
      } catch {
        // Registry types are one of three sources; the picker still works without them.
      } finally {
        if (!cancelled) setRegistryRead(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [activated]);

  const options = useMemo(
    () =>
      schemaTargetOptions({
        refForType,
        operationBodies: targets?.operation_bodies ?? [],
        types: targets?.types ?? [],
        registryTypes,
        xmlDocumentRef: targets?.xml_document ? revisionRef : null,
      }),
    [refForType, targets, registryTypes, revisionRef],
  );

  const select = useCallback(
    (next: BenchSchemaSelection | null) => {
      setSelection(next);
      setSynthesis(null);
      forget();
    },
    [forget],
  );

  const edit = useCallback((next: string) => {
    setPayloadText(next);
    // A manual edit makes the content user-authored; the synthetic label must not overclaim.
    setSynthetic(false);
    // Stale markers on edited text would point at the wrong ranges.
    setMarkers([]);
  }, []);

  const show = useCallback<SchemaPayloadTest['show']>((text, shown = {}) => {
    run.current += 1;
    setValidating(false);
    setPayloadText(text);
    setSynthetic(shown.synthetic === true);
    const answer = shown.validation ?? null;
    setValidation(answer);
    setMarkers(answer && answer.ok !== false ? resultMarkers(answer, text) : []);
    setValidatedText(answer?.valid === true ? text : null);
    setCheckedText(answer ? text : null);
  }, []);

  const validate = useCallback<SchemaPayloadTest['validate']>(
    async (changed = {}) => {
      if (!selection) return null;
      const mine = (run.current += 1);
      setValidating(true);
      setStatus('Validating…');
      const answer = await validatePayload(selection.ref, payloadText, mediaType, { profile, mode, ignore: changed.ignore ?? ignore });
      if (mine !== run.current) return answer;
      setValidating(false);
      setValidation(answer);
      setCheckedText(payloadText);
      if (answer.ok === false) {
        setMarkers([]);
        setValidatedText(null);
        setStatus(checkPayloadBudget(payloadText, TEST_BENCH_PAYLOAD_MAX_BYTES).withinBudget ? 'Validation failed.' : 'Payload exceeds the Test Bench bound; validation refused.');
        return answer;
      }
      setMarkers(resultMarkers(answer, payloadText));
      setValidatedText(answer.valid === true ? payloadText : null);
      setStatus(resultStatus(answer));
      return answer;
    },
    [selection, payloadText, mediaType, profile, mode, ignore],
  );

  const generate = useCallback(async () => {
    if (!selection) return;
    setGenerating(true);
    setStatus('Generating payloads…');
    try {
      const res = await fetch('/api/schemas/synthesize', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ ref: selection.ref }),
      });
      const data = (await res.json()) as BenchSynthesisPayload & { detail?: { message?: string } };
      if (!res.ok || !data.success) {
        setSynthesis({ success: false, ok: false, error: { message: data.detail?.message || 'Generation failed.' }, diagnostics: data.diagnostics });
        setStatus('Generation failed.');
        return;
      }
      setSynthesis(data);
      setStatus(`Generated ${data.instances?.length ?? 0} payloads (all synthetic).`);
    } catch (e) {
      setSynthesis({ success: false, ok: false, error: { message: e instanceof Error ? e.message : 'Generation failed.' } });
      setStatus('Generation failed.');
    } finally {
      setGenerating(false);
    }
  }, [selection]);

  const loadInstance = useCallback(
    (instance: BenchSynthesizedInstance) => {
      show(JSON.stringify(instance.instance ?? null, null, 2), { synthetic: true });
      setStatus(`Loaded generated payload "${instance.title}" (synthetic).`);
    },
    [show],
  );

  const reveal = useCallback<SchemaPayloadTest['reveal']>(
    (finding) => {
      const ranges = jsonPointerRanges(payloadText);
      let pointer = finding.pointer;
      let range = ranges.get(pointer);
      while (!range && pointer !== '') {
        pointer = pointer.slice(0, pointer.lastIndexOf('/'));
        range = ranges.get(pointer);
      }
      if (range && (pointer === finding.pointer || typeof finding.line !== 'number')) {
        editorRef.current?.reveal(range);
      } else if (typeof finding.line === 'number' && finding.line > 0) {
        const column = typeof finding.column === 'number' && finding.column > 0 ? finding.column : 1;
        editorRef.current?.reveal({ startLine: finding.line, startColumn: column, endLine: finding.line, endColumn: column + 1 });
      }
    },
    [payloadText, editorRef],
  );

  const entry = useMemo(() => judgedEntry(validation), [validation]);

  return {
    revisionRef,
    targets,
    targetsError,
    targetsLoading,
    retryTargets: useCallback(() => setTargetsAttempt((count) => count + 1), []),
    registryTypes,
    registryRead,
    options,
    refForType,
    selection,
    select,
    mediaType,
    payloadText,
    edit,
    show,
    synthetic,
    validation,
    entry,
    markers,
    validating,
    validatedText,
    checkedText,
    validate,
    forget,
    synthesis,
    generating,
    generate,
    loadInstance,
    status,
    setStatus,
    reveal,
  };
}
