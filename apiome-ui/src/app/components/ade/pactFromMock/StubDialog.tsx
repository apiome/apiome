'use client';

/**
 * **Serve pacts as a mock** — the dialog of Generate a pact from a mock (PFX-9.7, #7325).
 *
 * Built to the `stub-dialog` of `docs/mockups/pacts/pact-from-mock.html`: a hosted stub that
 * answers with what the chosen pacts promise, each provider state a scenario. **Provider** and
 * **Pacts to serve** (every consumer's latest on main, the page's consumer version, whatever is
 * deployed to an environment), **When no interaction matches** (*Answer from the spec* — the page's
 * mock — or *Return 501*), the stub's URL, then **Create stub**. The answer says what is served —
 * pacts, provider states for `X-Mock-Scenario`, a ready `curl` — and everything that is not, with
 * the reason. **The same, from anywhere** shows `apiome pact stub` and the REST request.
 */

import * as React from 'react';
import { Server } from 'lucide-react';
import {
  Alert,
  Button,
  CommandBlock,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Label,
  Segmented,
  SegmentedItem,
} from '@/app/components/ui';
import { pactCommandSurfaces } from '@lib/pact-commands';
import {
  FALLBACK_HINT,
  FALLBACK_LABELS,
  NO_SPEC_MOCK,
  STUB_FALLBACKS,
  defaultStubName,
  stubBody,
  stubChoices,
  stubCommandAction,
  stubExample,
  stubHeadline,
  stubPathPreview,
  type StubAnswer,
  type StubFallback,
} from '@lib/pact-stub';
import { fetchCompareEnvironments } from '../pactPublish/publishApi';
import { saveStub } from './stubApi';

/** What {@link StubDialog} needs from the page. */
export interface StubDialogProps {
  open: boolean;
  onClose: () => void;
  /** The provider the page names (or the landing row's); the dialog starts on it. */
  provider: string;
  /** The workspace's pacticipant names, for the Provider list. */
  providers: string[];
  /** The page's consumer and consumer version: offered as one of the pacts to serve. */
  consumer: string;
  consumerVersion: string;
  /** The page's mock (project slug and version label), whose spec answers when nothing matches. */
  project: string;
  version: string;
  /** Why this viewer cannot create a stub (no `pacts:create`), or `null`. */
  cannotCreate: string | null;
  /** For tests and the fixture renderer: environments and an answer to start from. */
  initialEnvironments?: string[];
  initialAnswer?: StubAnswer | null;
}

/**
 * The dialog.
 *
 * @param props - The page's context.
 * @returns The dialog.
 */
export function StubDialog(props: StubDialogProps) {
  const { open, project, version, cannotCreate } = props;
  const [provider, setProvider] = React.useState(props.provider);
  const [environments, setEnvironments] = React.useState<string[]>(props.initialEnvironments ?? []);
  const [choiceId, setChoiceId] = React.useState('main');
  const hasMock = Boolean(project.trim() && version.trim());
  const [fallback, setFallback] = React.useState<StubFallback>(
    hasMock ? 'spec' : 'not-implemented',
  );
  const [busy, setBusy] = React.useState(false);
  const [problem, setProblem] = React.useState<string | null>(null);
  const [answer, setAnswer] = React.useState<StubAnswer | null>(props.initialAnswer ?? null);

  // Each opening starts from the page as it is now.
  React.useEffect(() => {
    if (!open) return;
    setProvider(props.provider);
    setFallback(hasMock ? 'spec' : 'not-implemented');
    setProblem(null);
    if (props.initialAnswer === undefined) setAnswer(null);
  }, [open, props.provider, hasMock, props.initialAnswer]);

  // The environments, read once the dialog first opens.
  const asked = React.useRef(Boolean(props.initialEnvironments));
  React.useEffect(() => {
    if (!open || asked.current) return;
    asked.current = true;
    void fetchCompareEnvironments().then((list) => {
      if (Array.isArray(list)) setEnvironments(list.map((item) => item.name));
    });
  }, [open]);

  const choices = stubChoices({
    consumer: props.consumer,
    consumerVersion: props.consumerVersion,
    environments,
  });
  const choice = choices.find((item) => item.id === choiceId) ?? choices[0];
  const name = defaultStubName([choice.source]);
  const providers =
    props.providers.includes(provider) || !provider
      ? props.providers
      : [provider, ...props.providers];
  const action = stubCommandAction({ provider, source: choice.source, fallback, project, version });
  const blocked =
    cannotCreate ?? (provider.trim() ? null : 'Choose the provider whose pacts the stub serves.');

  const create = async () => {
    const body = stubBody({ source: choice.source, fallback, project, version });
    if (!body.ok) {
      setProblem(body.error);
      return;
    }
    setBusy(true);
    setProblem(null);
    const saved = await saveStub(provider.trim(), name, body.value);
    setBusy(false);
    if ('error' in saved) setProblem(saved.error);
    else setAnswer(saved);
  };

  const example = answer ? stubExample(answer) : null;
  return (
    <Dialog open={open} onOpenChange={(next) => !next && props.onClose()}>
      <DialogContent size="lg" data-testid="pfm-stub">
        <DialogHeader className="pfm-stub__head">
          <span className="pfm-stub__tile" aria-hidden>
            <Server />
          </span>
          <div>
            <DialogTitle>Serve pacts as a mock</DialogTitle>
            <DialogDescription>
              A hosted stub that answers with what the pacts promise. Each provider state becomes a
              scenario.
            </DialogDescription>
          </div>
        </DialogHeader>
        <DialogBody>
          <div className="ppub-grid">
            <div className="ppub-field">
              <Label htmlFor="pfm-stub-provider">Provider</Label>
              <select
                id="pfm-stub-provider"
                className="ppub-select"
                value={provider}
                onChange={(event) => {
                  setProvider(event.target.value);
                  setAnswer(null);
                }}
                data-testid="pfm-stub-provider"
              >
                {!provider ? <option value="">Choose the provider</option> : null}
                {providers.map((item) => (
                  <option key={item} value={item}>
                    {item}
                  </option>
                ))}
              </select>
            </div>
            <div className="ppub-field">
              <Label htmlFor="pfm-stub-pacts">Pacts to serve</Label>
              <select
                id="pfm-stub-pacts"
                className="ppub-select"
                value={choice.id}
                onChange={(event) => {
                  setChoiceId(event.target.value);
                  setAnswer(null);
                }}
                data-testid="pfm-stub-pacts"
              >
                {choices.map((item) => (
                  <option key={item.id} value={item.id}>
                    {item.label}
                  </option>
                ))}
              </select>
            </div>
          </div>
          <div className="ppub-field">
            <span className="ppub-field__label" id="pfm-stub-fallback-label">
              When no interaction matches
            </span>
            <Segmented
              size="sm"
              aria-labelledby="pfm-stub-fallback-label"
              value={fallback}
              onValueChange={(value) => {
                setFallback(value as StubFallback);
                setAnswer(null);
              }}
              data-testid="pfm-stub-fallback"
            >
              {STUB_FALLBACKS.map((id) => (
                <SegmentedItem
                  key={id}
                  value={id}
                  disabled={id === 'spec' && !hasMock}
                  title={id === 'spec' && !hasMock ? NO_SPEC_MOCK : undefined}
                >
                  {FALLBACK_LABELS[id]}
                </SegmentedItem>
              ))}
            </Segmented>
            <p className="ppub-hint">
              {fallback === 'spec'
                ? `${FALLBACK_HINT} The spec mock of ${project} ${version} answers.`
                : hasMock
                  ? 'A request no pact covers gets a 501 that says why.'
                  : `${NO_SPEC_MOCK} Until then, a request no pact covers gets a 501.`}
            </p>
          </div>
          <pre className="pfm-code" aria-label="Stub URL" data-testid="pfm-stub-url">
            {answer ? answer.url : stubPathPreview(provider, name)}
          </pre>
          {answer ? <StubResult answer={answer} example={example} /> : null}
          {blocked && !answer ? (
            <Alert variant="warn" data-testid="pfm-stub-blocked">
              {blocked}
            </Alert>
          ) : null}
          {problem ? (
            <Alert variant="danger" data-testid="pfm-stub-problem">
              {problem}
            </Alert>
          ) : null}
          <section aria-label="The same, from anywhere" className="pfm-stub__cli">
            <span className="ppub-field__label">The same, from anywhere</span>
            <CommandBlock
              className="ppub-command-block"
              surfaces={pactCommandSurfaces(action)}
              footnote="Re-running replaces the stub of the same name. In the REST request, replace {tenant} with your workspace’s handle."
            />
          </section>
        </DialogBody>
        <DialogFooter>
          <Button variant="outline" onClick={props.onClose}>
            {answer ? 'Done' : 'Cancel'}
          </Button>
          <Button
            onClick={() => void create()}
            disabled={busy || Boolean(blocked)}
            title={busy ? 'Saving the stub…' : (blocked ?? undefined)}
            data-testid="pfm-stub-create"
          >
            {busy ? 'Creating…' : answer ? 'Update stub' : 'Create stub'}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * What the saved stub serves, and what it does not.
 *
 * @param props - The answer and the example call.
 * @returns The result.
 */
function StubResult({ answer, example }: { answer: StubAnswer; example: string | null }) {
  return (
    <div className="pfm-stub__result" data-testid="pfm-stub-result">
      <Alert variant={answer.interactions.length ? 'success' : 'warn'}>
        {answer.created ? 'Stub created. ' : 'Stub updated. '}
        {stubHeadline(answer)}
      </Alert>
      {answer.pacts.length ? (
        <ul className="pfm-held__list" aria-label="Pacts served">
          {answer.pacts.map((pact) => (
            <li key={`${pact.consumer}@${pact.consumerVersion}`} className="pfm-held__row">
              <span className="pfm-held__what">
                <b>{pact.consumer}</b> {pact.consumerVersion}
              </span>
              <span className="ppub-hint">
                {pact.interactions} {pact.interactions === 1 ? 'interaction' : 'interactions'}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {answer.scenarios.length ? (
        <p className="ppub-hint">
          Provider states — send one as <span className="ppx__mono">X-Mock-Scenario</span>:{' '}
          {answer.scenarios.map((state, index) => (
            <React.Fragment key={state}>
              {index ? ', ' : null}
              <span className="ppx__mono">{state}</span>
            </React.Fragment>
          ))}
        </p>
      ) : null}
      {example ? (
        <pre className="pfm-code" aria-label="Try it" data-testid="pfm-stub-example">
          {example}
        </pre>
      ) : null}
      {answer.skipped.length ? (
        <Alert variant="warn" data-testid="pfm-stub-skipped">
          <span>Not served ({answer.skipped.length}):</span>
          <ul className="pfm-stub__skipped">
            {answer.skipped.map((item, index) => (
              <li key={index}>
                {item.what ? <b>{item.what}</b> : null} {item.reason}
              </li>
            ))}
          </ul>
        </Alert>
      ) : null}
      {answer.notes.map((note) => (
        <p key={note} className="ppub-hint">
          {note}
        </p>
      ))}
      <p className="ppub-hint">
        Every answer carries <span className="ppx__mono">X-Mock-Stub</span>: <b>pact</b>,{' '}
        <b>fallback-spec</b> or <b>no-match</b>. Callers send a workspace API key as{' '}
        <span className="ppx__mono">X-Api-Key</span>.
      </p>
    </div>
  );
}
