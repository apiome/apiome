'use client';

/**
 * **Settings → Mock capture** — RMK-6 (#7730).
 *
 * A mock call tagged `X-Mock-Capture` is recorded for its consumer only with an API key of the workspace,
 * through a capture URL, or from an address listed here. The list is empty until somebody fills it. A
 * list that lets every address record asks for a confirmation first. The tab also says how long
 * captured calls are kept. **Save capture settings** is its one primary.
 */

import * as React from 'react';
import { Button, CommandBlock, LoadingState } from '@/app/components/ui';
import { pactCommandSurfaces, unsupportedLines } from '@lib/pact-commands';
import {
  addressList,
  asksToConfirm,
  captureBodyOf,
  captureCommandAction,
  captureFormOf,
  coversEveryAddress,
  sameCaptureSettings,
  type CaptureForm,
  type CaptureSettings,
} from '@lib/pact-capture-settings';
import { describeFailure } from '../pactPacticipants/describeFailure';
import { SectionError } from '../pactVerification/PactVerificationClient';
import { fetchCaptureSettings, saveCaptureSettings } from './contractSettingsApi';
import { ReadOnlyNote } from './ReadOnlyNote';

/**
 * The Mock capture tab.
 *
 * @returns The tab's content.
 */
export default function CaptureTab() {
  const [saved, setSaved] = React.useState<CaptureSettings | null>(null);
  const [form, setForm] = React.useState<CaptureForm | null>(null);
  const [loadError, setLoadError] = React.useState<string | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [message, setMessage] = React.useState<{ tone: 'ok' | 'error'; text: string } | null>(null);
  /** REST found that the list adds up to every address. */
  const [asked, setAsked] = React.useState(false);
  const [confirmed, setConfirmed] = React.useState(false);
  /** Counts reads: only the last one may fill the form, so a slower one never undoes what was typed. */
  const loadSeq = React.useRef(0);

  const show = (settings: CaptureSettings) => {
    setSaved(settings);
    setForm(captureFormOf(settings));
    setAsked(false);
    setConfirmed(false);
  };

  const load = React.useCallback(async () => {
    const seq = ++loadSeq.current;
    setSaved(null);
    setLoadError(null);
    try {
      const settings = await fetchCaptureSettings();
      if (seq === loadSeq.current) show(settings);
    } catch (caught) {
      if (seq === loadSeq.current) setLoadError(describeFailure(caught, 'Could not load the mock capture settings'));
    }
  }, []);

  React.useEffect(() => {
    void load();
  }, [load]);

  const edit = (change: Partial<CaptureForm>) => {
    setForm((current) => (current ? { ...current, ...change } : current));
    setMessage(null);
    if (change.addresses !== undefined) {
      setAsked(false);
      setConfirmed(false);
    }
  };

  const checked = saved && form ? captureBodyOf(form, saved.limits) : null;
  const everyone = form !== null && (asked || coversEveryAddress(addressList(form.addresses)));
  const unchanged = saved !== null && checked !== null && checked.ok && sameCaptureSettings(checked.body, saved);
  const body = checked?.ok ? { ...checked.body, ...(everyone && confirmed ? { confirm_any_address: true } : {}) } : null;
  const waiting = saving
    ? 'Saving the settings…'
    : unchanged
      ? 'Nothing has changed'
      : checked && !checked.ok
        ? checked.error
        : everyone && !confirmed
          ? 'Confirm that every address may record'
          : undefined;

  const save = async () => {
    if (!body) return;
    setSaving(true);
    setMessage(null);
    try {
      show(await saveCaptureSettings(body));
      setMessage({ tone: 'ok', text: 'Mock capture settings saved.' });
    } catch (caught) {
      const text = describeFailure(caught, 'Could not save the mock capture settings');
      if (asksToConfirm(text)) setAsked(true);
      else setMessage({ tone: 'error', text });
    } finally {
      setSaving(false);
    }
  };

  const readOnly = saved !== null && !saved.can_edit;
  const action = body ? captureCommandAction(body) : null;

  return (
    <div className="pcx" data-testid="pact-settings-capture">
      {readOnly ? <ReadOnlyNote what="who may record mock calls" /> : null}
      <div className="pcx-split">
        <div className="pcx-split__main">
          <section className="ppx__panel" aria-labelledby="pcs-title" data-testid="pcs-panel">
            <div className="ppx__panel-head">
              <h2 id="pcs-title" className="ppx__title">
                Who may record mock calls
              </h2>
            </div>
            <p className="ppx__muted">
              A call tagged <code>X-Mock-Capture</code> is recorded when it carries an API key of this workspace, or goes
              through a capture URL. Any other tagged call is answered as usual but not recorded, unless its address is
              listed here.
            </p>
            {loadError ? (
              <SectionError title="The settings could not be read" error={loadError} onRetry={() => void load()} />
            ) : !saved || !form ? (
              <LoadingState message="Reading the settings…" minHeightClassName="min-h-[4rem]" />
            ) : (
              <>
                <div className="pmx-field">
                  <label className="ppx__field-label" htmlFor="pcs-addresses">
                    Addresses that may record without an API key
                  </label>
                  <textarea
                    id="pcs-addresses"
                    className="pmx-input pcx-addresses"
                    value={form.addresses}
                    onChange={(event) => edit({ addresses: event.target.value })}
                    rows={5}
                    spellCheck={false}
                    placeholder="203.0.113.0/24"
                    aria-describedby="pcs-addresses-hint"
                    disabled={readOnly || saving}
                  />
                  <p className="ppx__muted" id="pcs-addresses-hint">
                    One address or network (CIDR) per line, at most {saved.limits.max_allowed_cidrs}. Empty: nobody. Anyone
                    behind a listed address can write into any consumer’s session, so list only networks you control.
                  </p>
                </div>
                {everyone && !readOnly ? (
                  <div className="pcx-callout pcx-callout--warn" role="alert" data-testid="pcs-everyone">
                    <label className="pmx-check" htmlFor="pcs-confirm">
                      <input
                        id="pcs-confirm"
                        type="checkbox"
                        checked={confirmed}
                        onChange={(event) => setConfirmed(event.target.checked)}
                        disabled={saving}
                      />
                      This list covers every address. Let anyone who can reach the mock record without an API key
                    </label>
                  </div>
                ) : null}
                <div className="pmx-field pcx-window">
                  <label className="ppx__field-label" htmlFor="pcs-days">
                    Days to keep captured calls
                  </label>
                  <input
                    id="pcs-days"
                    className="pmx-input pcx-inline-number"
                    inputMode="numeric"
                    value={form.days}
                    onChange={(event) => edit({ days: event.target.value })}
                    disabled={readOnly || saving}
                  />
                </div>
                {checked && !checked.ok && !readOnly ? (
                  <p className="ppx__error" role="alert" data-testid="pcs-form-error">
                    {checked.error}
                  </p>
                ) : null}
                {message ? (
                  <p
                    className={message.tone === 'ok' ? 'ppx__muted' : 'ppx__error'}
                    role={message.tone === 'ok' ? 'status' : 'alert'}
                    data-testid="pcs-message"
                  >
                    {message.text}
                  </p>
                ) : null}
                {!readOnly ? (
                  <div className="ppx__actions">
                    <Button
                      onClick={() => void save()}
                      disabled={waiting !== undefined}
                      title={waiting}
                      data-testid="pcs-save"
                    >
                      {saving ? 'Saving…' : 'Save capture settings'}
                    </Button>
                  </div>
                ) : null}
              </>
            )}
          </section>
        </div>
        <aside className="pcx-split__aside" aria-label="Mock capture from anywhere">
          {action ? (
            <section className="ppx__panel" aria-labelledby="pcs-command-title">
              <h2 id="pcs-command-title" className="pcx-caps">
                The same, from anywhere
              </h2>
              <CommandBlock
                surfaces={pactCommandSurfaces(action)}
                unsupported={unsupportedLines(action)}
                footnote="Replace {tenant} with your workspace’s handle in the REST path."
                data-testid="pcs-command-block"
              />
            </section>
          ) : null}
        </aside>
      </div>
    </div>
  );
}
