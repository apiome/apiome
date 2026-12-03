'use client';

/**
 * SchemaTestBench (IXH-5.3, #5115).
 *
 * The Test Bench panel mounted as a tab on catalog item detail and project version detail:
 * pick a schema (operation request/response body, component schema, registry type), paste or
 * generate a payload, validate it against the IXH-5.1 endpoint, and read the result as inline
 * editor markers plus a path-anchored findings list.
 *
 * The payload test itself — the picker's data, the picked schema, the payload, **Validate** and
 * **Generate** — is `useSchemaPayloadTest`, which **Check a payload → A schema** in Contracts
 * mounts too (SCT-9.5, #7480): one implementation, two screens. This panel adds what belongs to
 * the tab: the version select, saved payloads, the curl and fixture exports, and suites.
 *
 * **Strictness** and **Provider / Consumer** choose how a payload is judged (SCT-9.5); a judged
 * result shows **Spec expects** beside **You sent** and names the required properties left out.
 *
 * Data flow:
 *  - `/api/schemas/targets?ref={surface}/{artifact}/{version}` fills the picker's operation
 *    bodies + component schemas (IXH-5.3 REST listing); `/api/primitives` fills its registry
 *    types; both load lazily on first activation.
 *  - **Validate** posts the editor text to `/api/schemas/validate`; findings are anchored onto
 *    the payload via `jsonPointerRanges` (inline markers + clickable rows).
 *  - **Generate** posts to `/api/schemas/synthesize` (IXH-5.2); every returned instance is
 *    loadable in one click and stays labelled synthetic in the editor and on save.
 *  - Saved payloads are browser-local, scoped tenant + schema reference.
 *  - **Copy as curl** exports the current payload as a REST call (`$APIOME_API_KEY` auth,
 *    never an embedded credential); **Copy as fixture** exports a payload that just validated
 *    as an IXH-1.1 corpus manifest entry, so a validated payload becomes a corpus entry.
 *
 * **Use Contracts** opens **Check a payload** in a new tab with the picked schema, the strictness and
 * the reading in the address and the payload handed over (SCT-9.9, #7484).
 *
 * Bounds (IXH-3.6): payloads above `TEST_BENCH_PAYLOAD_MAX_BYTES` are refused with a stated
 * size; findings request `TEST_BENCH_MAX_FINDINGS` and any server truncation is stated; the
 * findings list windows above `TEST_BENCH_FINDINGS_VIRTUALIZE_ABOVE` rows.
 */

import { useCallback, useId, useRef, useState } from 'react';
import type { Mode, Profile } from '@lib/contracts-check';
import { PAYLOAD_MODE_HINT, schemaParam } from '@lib/contracts-check-schema';
import { FlaskConical, Play, Terminal, PackagePlus } from 'lucide-react';
import { ErrorBanner } from '@/app/components/ui/ErrorState';
import { Button } from '@/app/components/ui/Button';
import {
  buildCorpusFixture,
  buildCurlCommand,
  type BenchSurface,
} from '@/app/utils/schema-test-bench';
import {
  deleteBenchPayload,
  loadSavedBenchPayloads,
  saveBenchPayload,
  type SavedBenchPayload,
} from '@/app/utils/schema-test-bench-saved-payloads';
import { CheckHandoffLink } from '@/app/components/ade/contracts/CheckHandoffLink';
import { CheckOptions } from '@/app/components/ade/contractsCheck/CheckOptions';
import { SchemaTargetPicker } from './SchemaTargetPicker';
import { BenchPayloadEditor, type BenchPayloadEditorHandle } from './BenchPayloadEditor';
import { BenchFindingsList } from './BenchFindingsList';
import { BenchGeneratedPanel } from './BenchGeneratedPanel';
import { BenchSavedPayloads } from './BenchSavedPayloads';
import { BenchSuitesPanel } from './BenchSuitesPanel';
import { useSchemaPayloadTest } from './useSchemaPayloadTest';

const REST_API_BASE_URL = process.env.NEXT_PUBLIC_REST_API_BASE_URL || 'http://localhost:8000/v1';

/** A version the bench can address (label shown, value used in the reference). */
export interface BenchVersionOption {
  value: string;
  label: string;
}

export interface SchemaTestBenchProps {
  /** Which detail surface hosts the bench. */
  surface: BenchSurface;
  /** Artifact slug (preferred) or id. */
  artifact: string;
  /** Human name, for headings. */
  artifactName: string;
  /** Addressable versions; defaults to just `latest`. */
  versionOptions?: BenchVersionOption[];
  /** Initially selected version value; defaults to the first option. */
  initialVersion?: string;
  /** Current tenant id, for saved-payload scoping (`null` disables saving). */
  tenantId: string | null;
  /** Whether the hosting tab is active; loading is deferred until first activation. */
  active: boolean;
}

const DEFAULT_VERSIONS: BenchVersionOption[] = [{ value: 'latest', label: 'Latest revision' }];

/**
 * Render the Test Bench panel. All server data loads lazily on first activation so mounting
 * the (hidden) tab costs nothing.
 */
export function SchemaTestBench({
  surface,
  artifact,
  artifactName,
  versionOptions,
  initialVersion,
  tenantId,
  active,
}: SchemaTestBenchProps) {
  const versions = versionOptions && versionOptions.length > 0 ? versionOptions : DEFAULT_VERSIONS;
  const versionSelectId = useId();
  const [version, setVersion] = useState(initialVersion ?? versions[0].value);
  // How a payload is judged (SCT-9.5): the Check page's defaults.
  const [profile, setProfile] = useState<Profile>('balanced');
  const [mode, setMode] = useState<Mode>('provider');

  const editorRef = useRef<BenchPayloadEditorHandle | null>(null);
  const test = useSchemaPayloadTest({ surface, artifact, version, active, profile, mode, editorRef });
  const { targets, selection, payloadText, synthetic: syntheticContent, setStatus, show } = test;

  // --- Saved payloads --------------------------------------------------------------------
  const [savedPayloads, setSavedPayloads] = useState<SavedBenchPayload[]>([]);

  // Saved payloads follow the (tenant, schema) scope: they are read again when it changes.
  const savedScope = tenantId && selection ? `${tenantId}\n${selection.ref}` : null;
  const [loadedScope, setLoadedScope] = useState<string | null>(null);
  if (loadedScope !== savedScope) {
    setLoadedScope(savedScope);
    setSavedPayloads(tenantId && selection ? loadSavedBenchPayloads(tenantId, selection.ref) : []);
  }

  const handleSave = useCallback(
    (name: string) => {
      if (!tenantId || !selection) return;
      const next = saveBenchPayload(tenantId, selection.ref, {
        id: `sp-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
        name,
        payloadText,
        synthetic: syntheticContent,
        savedAt: Date.now(),
      });
      setSavedPayloads(next);
      setStatus(`Saved payload "${name}".`);
    },
    [tenantId, selection, payloadText, syntheticContent, setStatus],
  );

  const handleLoadSaved = useCallback(
    (payload: SavedBenchPayload) => {
      show(payload.payloadText, { synthetic: payload.synthetic });
      setStatus(`Loaded saved payload "${payload.name}".`);
    },
    [show, setStatus],
  );

  const handleDeleteSaved = useCallback(
    (payload: SavedBenchPayload) => {
      if (!tenantId || !selection) return;
      setSavedPayloads(deleteBenchPayload(tenantId, selection.ref, payload.id));
      setStatus(`Deleted saved payload "${payload.name}".`);
    },
    [tenantId, selection, setStatus],
  );

  const copyToClipboard = useCallback(
    async (text: string, done: string) => {
      try {
        await navigator.clipboard.writeText(text);
        setStatus(done);
      } catch {
        setStatus('Could not access the clipboard.');
      }
    },
    [setStatus],
  );

  const handleCopyCurl = useCallback(() => {
    if (!selection || !targets?.tenant_slug) return;
    void copyToClipboard(
      buildCurlCommand({
        restBaseUrl: REST_API_BASE_URL,
        tenantSlug: targets.tenant_slug,
        ref: selection.ref,
        payloadText,
      }),
      'curl command copied.',
    );
  }, [selection, targets, payloadText, copyToClipboard]);

  /** Fixture export is offered only for the exact text the last passing validation ran over. */
  const fixtureReady = test.validatedText !== null && test.validatedText === payloadText;

  const handleCopyFixture = useCallback(() => {
    if (!selection || !fixtureReady) return;
    const fixture = buildCorpusFixture({
      ref: selection.ref,
      payloadText,
      name: `${artifactName} ${selection.label}`,
      synthetic: syntheticContent,
    });
    void copyToClipboard(
      JSON.stringify({ manifest_entry: fixture.entry, file: { path: fixture.entry.path, content: fixture.payload } }, null, 2),
      'Corpus fixture copied (IXH-1.1 manifest entry + file content).',
    );
  }, [selection, fixtureReady, payloadText, artifactName, syntheticContent, copyToClipboard]);

  // What **Use Contracts** opens: the picked schema with the payload, else the version alone. A whole XML
  // document is named by its version, so without one (the latest revision) it cannot be named.
  const carried = payloadText.trim() === '' ? '' : payloadText;
  const unnamed = !selection || (selection.source === 'document' && version === 'latest');
  const contractsCheck = {
    project: artifact,
    version: version === 'latest' ? '' : version,
    profile,
    mode,
    ...(selection || carried
      ? { against: 'schema' as const, schema: unnamed ? '' : schemaParam(selection.ref, test.revisionRef) }
      : {}),
  };

  return (
    <section className="vdlg-panel vdlg-panel--pad vdlg-bench" data-testid="schema-test-bench">
      <div className="vdlg-bench__row vdlg-bench__row--between">
        <h2 className="vdlg-caps vdlg-bench__title">
          <FlaskConical aria-hidden />
          Schema test bench
        </h2>
        {versions.length > 1 ? (
          <div className="vdlg-bench__row">
            <label htmlFor={versionSelectId} className="vdlg-caps">
              Version
            </label>
            <select
              id={versionSelectId}
              data-testid="test-bench-version-select"
              className="vdlg-select vdlg-bench__version-select"
              value={version}
              onChange={(event) => setVersion(event.target.value)}
            >
              {versions.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </select>
          </div>
        ) : null}
      </div>

      {/* A contract check reads HTTP operations or named schemas, and a Catalog item may have neither. */}
      {surface === 'project' || targets?.operation_bodies?.some((body) => body.http_method) || targets?.component_schemas?.length ? (
        <p className="hive-quiet">
          A whole request or response, or a payload to keep as a contract case?{' '}
          <CheckHandoffLink check={contractsCheck} text={carried} what="payload" className="ctx-link" data-testid="test-bench-contracts-link">
            Use Contracts
          </CheckHandoffLink>
        </p>
      ) : null}

      {test.targetsError ? (
        <ErrorBanner
          title="Couldn't list this revision's schemas"
          description={test.targetsError}
          onRetry={test.retryTargets}
          data-testid="test-bench-targets-error"
        />
      ) : null}

      <SchemaTargetPicker
        refForType={test.refForType}
        operationBodies={targets?.operation_bodies ?? []}
        types={targets?.types ?? []}
        registryTypes={test.registryTypes}
        xmlDocumentRef={targets?.xml_document ? test.revisionRef : null}
        selectedRef={selection?.ref ?? ''}
        selectedLabel={selection?.label}
        onSelect={test.select}
        disabled={test.targetsLoading}
        disabledReason="Wait for the schemas to load."
      />

      {selection ? (
        <p className="vdlg-bench__ref mono" data-testid="test-bench-selected-ref">
          {selection.ref}
        </p>
      ) : null}

      <BenchPayloadEditor
        ref={editorRef}
        value={payloadText}
        onChange={test.edit}
        markers={test.markers}
        synthetic={syntheticContent}
        language={test.mediaType === 'application/xml' ? 'xml' : 'json'}
      />

      <CheckOptions
        profile={profile}
        mode={mode}
        onProfile={setProfile}
        onMode={setMode}
        modeLabel="Read the payload as"
        modeHint={PAYLOAD_MODE_HINT}
        idPrefix="test-bench"
      />

      <div className="vdlg-button-row">
        <Button
          type="button"
          size="sm"
          data-testid="test-bench-validate"
          onClick={() => void test.validate()}
          disabled={!selection || test.validating || payloadText.trim() === ''}
          title={!selection ? 'Select a schema first.' : payloadText.trim() === '' ? 'Type or paste a payload first.' : undefined}
        >
          <Play aria-hidden /> {test.validating ? 'Validating…' : 'Validate'}
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          data-testid="test-bench-copy-curl"
          onClick={handleCopyCurl}
          disabled={!selection || !targets?.tenant_slug || payloadText.trim() === ''}
          title="Copy a curl command that validates this payload against the REST endpoint (auth via $APIOME_API_KEY)."
        >
          <Terminal aria-hidden /> Copy as curl
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          data-testid="test-bench-copy-fixture"
          onClick={handleCopyFixture}
          disabled={!fixtureReady}
          title={
            fixtureReady
              ? 'Copy this validated payload as an IXH-1.1 corpus manifest entry plus file content.'
              : 'Validate the payload first — only a payload that just passed can become a corpus fixture.'
          }
        >
          <PackagePlus aria-hidden />
          Copy as fixture
        </Button>
      </div>

      {/* Screen-reader-audible progress/copy feedback. */}
      <p data-testid="test-bench-status-live" aria-live="polite" className="sr-only">
        {test.status}
      </p>

      <BenchFindingsList result={test.validation} onSelectFinding={test.reveal} />

      <BenchGeneratedPanel
        result={test.synthesis}
        generating={test.generating}
        enabled={Boolean(selection) && test.mediaType === 'application/json'}
        disabledReason={!selection ? 'Select a schema first.' : 'Payloads are generated for JSON schemas only.'}
        onGenerate={() => void test.generate()}
        onLoadInstance={test.loadInstance}
      />

      <BenchSavedPayloads
        payloads={savedPayloads}
        canSave={Boolean(tenantId && selection) && payloadText.trim() !== ''}
        onSave={handleSave}
        onLoad={handleLoadSaved}
        onDelete={handleDeleteSaved}
      />

      {/* Server-persisted suites (IXH-5.7): payloads + expected verdicts, run per revision,
          with regression tracking. Additive next to the browser-local saved payloads. */}
      <BenchSuitesPanel
        surface={surface}
        artifact={artifact}
        version={version}
        payloadText={payloadText}
        syntheticContent={syntheticContent}
        active={active}
      />
    </section>
  );
}
