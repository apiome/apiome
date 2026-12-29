'use client';

/**
 * **Suggest a schema** — Check a payload → Against → A schema (SCT-9.12, #7487).
 *
 * For a payload whose schema the user does not know. The payload in the editor goes to the validate
 * call with `detect`, which tries it against every named schema of the version and ranks them. The
 * list suggests and never picks: choosing one is the user's click, and the payload stays unchecked
 * until **Check** runs against it.
 *
 * A list is about the payload, version, strictness, reading and ignore rules it was asked for: it is
 * shown only while all of them are unchanged.
 */

import * as React from 'react';
import { WandSparkles } from 'lucide-react';
import { Badge, Button, ErrorBanner } from '@/app/components/ui';
import type { IgnoreRule, Mode, Profile } from '@lib/contracts-check';
import { count } from '@lib/contracts-check-payload';
import { detectCommand, judgedEntry, readSuggestions, suggestionOutcome, type SchemaSuggestions as Suggestions } from '@lib/contracts-check-schema';
import { selectionForName, selectionForRef, type BenchSchemaSelection } from '@/app/utils/schema-test-bench';
import { validatePayload, type SchemaPayloadTest } from '../dashboard/test-bench/useSchemaPayloadTest';

/** What the last question answered, and what it was about. */
interface Asked {
  about: string;
  /** `null` while the answer is awaited. */
  found: Suggestions | null;
  /** apiome-rest's sentence on what was found. */
  reason: string | null;
  failure: string | null;
}

/** Props for {@link SchemaSuggestions}. */
export interface SchemaSuggestionsProps {
  test: SchemaPayloadTest;
  profile: Profile;
  mode: Mode;
  ignore: readonly IgnoreRule[];
  /** Why there is no version to look in yet, or `null`. */
  waitingFor: string | null;
  /** The user chose a suggested schema. */
  onPick: (selection: BenchSchemaSelection) => void;
}

/**
 * The button and, once asked, the ranked schemas.
 *
 * @param props - The payload test, how payloads are judged, and what to do with a choice.
 * @returns The row and the list.
 */
export function SchemaSuggestions({ test, profile, mode, ignore, waitingFor, onPick }: SchemaSuggestionsProps) {
  const [asked, setAsked] = React.useState<Asked | null>(null);
  const about = JSON.stringify([test.revisionRef, test.payloadText, profile, mode, ignore]);
  // The latest question, so an answer to an older one is dropped.
  const latest = React.useRef('');
  const current = asked?.about === about ? asked : null;
  const asking = current !== null && current.found === null && current.failure === null;
  const reason =
    waitingFor ??
    (test.targetsLoading ? 'Wait for the schemas to load.' : test.payloadText.trim() === '' ? 'Type, paste or upload a payload first.' : null);

  const ask = async () => {
    latest.current = about;
    setAsked({ about, found: null, reason: null, failure: null });
    const answer = await validatePayload(test.revisionRef, test.payloadText, 'application/json', { profile, mode, ignore }, { detect: true });
    if (latest.current !== about) return;
    const found = readSuggestions(answer);
    const failure = typeof answer.error === 'string' ? answer.error : answer.error?.message;
    setAsked({
      about,
      found,
      reason: judgedEntry(answer)?.reason ?? null,
      failure: found ? null : (failure ?? 'The schemas could not be tried.'),
    });
  };

  return (
    <div className="ctk-schema" data-testid="ctk-suggest">
      <div className="ctk-schema__row">
        <Button
          variant="outline"
          size="sm"
          disabled={reason !== null || asking}
          title={reason ?? (asking ? 'Wait for the schemas to be tried.' : undefined)}
          onClick={() => void ask()}
          data-testid="ctk-suggest-ask"
        >
          <WandSparkles aria-hidden />
          {asking ? 'Trying the schemas…' : 'Suggest a schema'}
        </Button>
        <span className="ppub-hint">{reason ?? 'Tries the payload against every named schema of this version. You choose.'}</span>
      </div>
      <div aria-live="polite">
        {current?.reason && current.found ? (
          <p className="ppub-hint" data-testid="ctk-suggest-reason">
            {current.reason}
          </p>
        ) : null}
      </div>
      {current?.failure ? (
        <ErrorBanner
          title="No schema could be suggested."
          description={current.failure}
          onRetry={() => void ask()}
          retryLabel="Try again"
          data-testid="ctk-suggest-error"
        />
      ) : null}
      {current?.found ? (
        <>
          <ol className="ctk-suggest" aria-label="Suggested schemas, best first">
            {current.found.schemas.map((item) => {
              const selection = (item.ref ? selectionForRef(test.options, item.ref) : null) ?? selectionForName(test.options, item.name);
              const chosen = selection !== null && selection.ref === test.selection?.ref;
              const outcome = suggestionOutcome(item);
              return (
                <li key={`${item.ref ?? ''}:${item.pointer ?? ''}:${item.name}`} className="ctk-suggest__item" data-testid="ctk-suggestion">
                  <span className="ctk-finding__message">{item.name}</span>
                  <Badge variant={outcome.tone} dot>
                    {outcome.label}
                  </Badge>
                  {item.acceptsNearlyAnything ? <Badge variant="outline">Accepts nearly anything</Badge> : null}
                  <span className="ppub-hint" title={item.reason ?? undefined}>
                    Declares {item.declared} of {count(item.properties, 'property')}
                  </span>
                  <Button
                    className="ctk-suggest__use"
                    variant={chosen ? 'soft' : 'ghost'}
                    size="sm"
                    disabled={selection === null || chosen}
                    title={chosen ? 'This schema is chosen.' : selection === null ? 'The Schema list of this version does not have it.' : undefined}
                    aria-label={chosen ? `${item.name} is chosen` : `Use this schema: ${item.name}`}
                    onClick={() => selection && onPick(selection)}
                    data-testid="ctk-suggestion-use"
                  >
                    {chosen ? 'Chosen' : 'Use this schema'}
                  </Button>
                </li>
              );
            })}
          </ol>
          {current.found.tried > current.found.schemas.length ? (
            <p className="ppub-hint" data-testid="ctk-suggest-more">
              The best {current.found.schemas.length} of {current.found.tried.toLocaleString('en-US')} schemas are listed.
            </p>
          ) : null}
          <p className="ppub-hint ctk-mono" data-testid="ctk-suggest-command">
            {detectCommand(test.revisionRef, profile, mode)}
          </p>
        </>
      ) : null}
    </div>
  );
}
