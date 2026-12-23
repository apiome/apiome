'use client';

/**
 * An agreement's **Renewal** tab — CAG-2.3 (#6983), Expiration & Renewal Management.
 *
 * * **Banner** — where the renewal stands: an automatic renewal scheduled (with **Opt out** while
 *   its window is open), a renewal draft being negotiated, a party that opted out, the agreement
 *   that renewed this one, or the one this agreement renews.
 * * **Dates** — the end date and the days left, the renewal decision deadline, and the next period
 *   a renewal covers.
 * * **Settings** — the mode (**Manual renewal** / **Automatic renewal**, a radio group), the notice
 *   lead times (number inputs, up to six) and the decision deadline in days; **Save settings**.
 * * **Renew now** — copies the agreement into a successor draft for the next period and opens it.
 * * **Renewal history** — every renewal of this agreement, and the one it is the successor of.
 */

import * as React from 'react';
import Link from 'next/link';
import { useRouter } from 'next/navigation';
import { CalendarClock, Plus, RefreshCw, RotateCw, Trash2, UserX } from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  EmptyState,
  FormField,
  Input,
  RadioGroup,
  RadioGroupItem,
} from '@/app/components/ui';
import { Stat, StatGrid } from '@/app/components/ui/metrics';
import {
  DEFAULT_NOTICE_DAYS,
  MAX_LEAD_DAYS,
  MAX_NOTICES,
  RENEWAL_MODES,
  RENEWAL_MODE_IDS,
  RENEWAL_STATUSES,
  RENEWAL_TYPES,
  checkRenewalForm,
  daysLeftText,
  formFromState,
  formatRenewalDay,
  noticeDaysText,
  periodText,
  renewalBanner,
  renewalDetail,
  sameSettings,
  toRenewalBody,
  type Renewal,
  type RenewalForm,
  type RenewalMode,
  type RenewalState,
} from '@lib/agreement-renewal';
import { agreementTabHref } from '@lib/agreements';
import type { AgreementFrameApi } from './AgreementFrame';
import { fetchRenewalState, fetchRenewals, saveRenewalSettings } from './agreementsApi';
import { OptOutDialog } from './OptOutDialog';
import { RenewDialog } from './RenewDialog';

/** What the tab has read. */
type Loaded =
  | { phase: 'loading' }
  | { phase: 'failed'; message: string }
  | { phase: 'ready'; state: RenewalState; history: Renewal[]; more: boolean };

/** The link to another agreement's Renewal tab. */
const renewalHref = (id: string) => agreementTabHref(id, 'renewal');

/**
 * The renewal history's table.
 *
 * @param props - The renewals and the agreement whose tab is open.
 * @returns The table.
 */
function RenewalHistory({ renewals, agreementId }: { renewals: Renewal[]; agreementId: string }) {
  return (
    <div className="agr-table-wrap">
      <table className="agr-table" data-testid="agr-renewal-history">
        <caption className="sr-only">Renewals of this agreement, newest first</caption>
        <thead>
          <tr>
            <th scope="col">Started</th>
            <th scope="col">Kind</th>
            <th scope="col">Status</th>
            <th scope="col">Next period</th>
            <th scope="col">Details</th>
          </tr>
        </thead>
        <tbody>
          {renewals.map((renewal) => {
            const status = RENEWAL_STATUSES[renewal.status];
            const other =
              renewal.new_agreement_id === agreementId
                ? renewal.agreement_id
                : renewal.new_agreement_id && renewal.new_agreement_id !== agreementId
                  ? renewal.new_agreement_id
                  : null;
            return (
              <tr key={renewal.id} data-testid={`agr-renewal-row-${renewal.id}`}>
                <td className="agr-num">{formatRenewalDay(renewal.created_at)}</td>
                <td>{RENEWAL_TYPES[renewal.renewal_type]}</td>
                <td>
                  <Badge status={status.badge} dot>
                    {status.label}
                  </Badge>
                </td>
                <td className="agr-num">
                  {periodText(renewal.new_effective_start, renewal.new_effective_end)}
                </td>
                <td>
                  <span className="agrn-detail">
                    <span>{renewalDetail(renewal, agreementId)}</span>
                    {other ? (
                      <Link href={renewalHref(other)} className="agrn-detail__link">
                        Open agreement
                      </Link>
                    ) : null}
                  </span>
                </td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/**
 * The settings form: mode, notice lead times and the decision deadline.
 *
 * @param props - The saved state; `disabled` when the agreement has ended; `onSaved` with the new state.
 * @returns The form.
 */
function SettingsForm({
  state,
  onSaved,
}: {
  state: RenewalState;
  onSaved: (next: RenewalState) => void;
}) {
  const [form, setForm] = React.useState<RenewalForm>(() => formFromState(state));
  const [tried, setTried] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [saved, setSaved] = React.useState(false);

  React.useEffect(() => {
    setForm(formFromState(state));
  }, [state]);

  const locked = !state.can_configure;
  const problems = checkRenewalForm(form);
  const shown = tried ? problems : {};
  const unchanged = sameSettings(form, state);
  const set = <K extends keyof RenewalForm>(key: K, value: RenewalForm[K]) => {
    setSaved(false);
    setForm((before) => ({ ...before, [key]: value }));
  };
  const setDay = (index: number, value: string) =>
    set(
      'noticeDays',
      form.noticeDays.map((day, at) => (at === index ? value : day)),
    );

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setTried(true);
    if (Object.keys(problems).length) return;
    setBusy(true);
    setFailure(null);
    const answer = await saveRenewalSettings(state.agreement_id, toRenewalBody(form));
    setBusy(false);
    if (!answer.ok) {
      setFailure(answer.message);
      return;
    }
    setTried(false);
    setSaved(true);
    onSaved(answer.state);
  };

  return (
    <form onSubmit={submit} noValidate className="agrn-form" data-testid="agr-renewal-form">
      {failure ? (
        <Alert variant="danger" data-testid="agr-renewal-save-failure">
          {failure}
        </Alert>
      ) : null}
      {locked ? (
        <p className="agr-note" data-testid="agr-renewal-locked">
          The agreement has ended: its renewal settings are kept as they were.
        </p>
      ) : null}
      <fieldset className="agr-fieldset" disabled={locked} data-testid="agr-renewal-mode">
        <legend className="agr-legend">How it renews</legend>
        <RadioGroup
          aria-label="How it renews"
          value={form.mode}
          onValueChange={(value) => set('mode', value as RenewalMode)}
        >
          {RENEWAL_MODE_IDS.map((mode) => (
            <RadioGroupItem
              key={mode}
              name="agr-renewal-mode"
              value={mode}
              disabled={locked}
              label={
                <span className="agr-choice">
                  <span>{RENEWAL_MODES[mode].label}</span>
                  <span className="agr-note">{RENEWAL_MODES[mode].hint}</span>
                </span>
              }
              data-testid={`agr-renewal-mode-${mode}`}
            />
          ))}
        </RadioGroup>
      </fieldset>

      <fieldset className="agr-fieldset" disabled={locked} data-testid="agr-renewal-notices">
        <legend className="agr-legend">Renewal notices (days before the end)</legend>
        <p className="agr-note">
          Everyone on the agreement is emailed at each lead time. Default:{' '}
          {noticeDaysText(DEFAULT_NOTICE_DAYS)}.
        </p>
        <ul className="agrn-days">
          {form.noticeDays.map((day, index) => (
            <li key={index} className="agrn-days__item">
              <Input
                type="number"
                inputMode="numeric"
                min={1}
                max={MAX_LEAD_DAYS}
                value={day}
                aria-label={`Notice ${index + 1}, days before the end`}
                className="agrn-days__input"
                onChange={(event) => setDay(index, event.target.value)}
                data-testid={`agr-renewal-notice-${index}`}
              />
              <Button
                type="button"
                variant="ghost"
                size="sm"
                disabled={locked || form.noticeDays.length <= 1}
                title={locked ? 'You cannot change the renewal settings' : form.noticeDays.length <= 1 ? 'Keep at least one notice' : undefined}
                aria-label={`Remove notice ${index + 1}`}
                onClick={() =>
                  set(
                    'noticeDays',
                    form.noticeDays.filter((_, at) => at !== index),
                  )
                }
                data-testid={`agr-renewal-notice-remove-${index}`}
              >
                <Trash2 aria-hidden />
              </Button>
            </li>
          ))}
        </ul>
        {shown.noticeDays ? (
          <p className="agr-error" data-testid="agr-renewal-notices-problem">
            {shown.noticeDays}
          </p>
        ) : null}
        <div>
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={locked || form.noticeDays.length >= MAX_NOTICES}
            title={locked ? 'You cannot change the renewal settings' : form.noticeDays.length >= MAX_NOTICES ? `At most ${MAX_NOTICES} notices` : undefined}
            onClick={() => set('noticeDays', [...form.noticeDays, ''])}
            data-testid="agr-renewal-notice-add"
          >
            <Plus aria-hidden />
            Add notice
          </Button>
        </div>
      </fieldset>

      <FormField
        label="Decision deadline (days before the end)"
        htmlFor="agr-renewal-decision"
        helperText={
          form.mode === 'auto'
            ? 'The renewal is scheduled that day and the 14-day opt-out window opens. At least 14.'
            : 'When the parties should have decided on a renewal.'
        }
        error={shown.decisionDays}
      >
        <Input
          id="agr-renewal-decision"
          type="number"
          inputMode="numeric"
          min={1}
          max={MAX_LEAD_DAYS}
          value={form.decisionDays}
          disabled={locked}
          className="agrn-days__input"
          onChange={(event) => set('decisionDays', event.target.value)}
          data-testid="agr-renewal-decision"
        />
      </FormField>

      {locked ? null : (
        <div className="agrn-form__actions">
          <p className="agr-note" role="status" data-testid="agr-renewal-save-status">
            {saved
              ? 'Renewal settings saved.'
              : state.custom
                ? `Last saved by ${state.updated_by ?? 'someone'} on ${formatRenewalDay(state.updated_at)}.`
                : 'This agreement uses the default settings.'}
          </p>
          <Button
            type="submit"
            disabled={busy || unchanged}
            title={unchanged ? 'Nothing to save' : busy ? 'Saving…' : undefined}
            data-testid="agr-renewal-save"
          >
            Save settings
          </Button>
        </div>
      )}
    </form>
  );
}

/**
 * The tab.
 *
 * @param props - The agreement from the frame.
 * @returns The tab's content.
 */
export function RenewalSettings({ agreement, update }: AgreementFrameApi) {
  const router = useRouter();
  const [loaded, setLoaded] = React.useState<Loaded>({ phase: 'loading' });
  const [renewing, setRenewing] = React.useState(false);
  const [optingOut, setOptingOut] = React.useState(false);

  const load = React.useCallback(async () => {
    const [state, history] = await Promise.all([
      fetchRenewalState(agreement.id),
      fetchRenewals(agreement.id),
    ]);
    if (!state.ok) setLoaded({ phase: 'failed', message: state.message });
    else if (!history.ok) setLoaded({ phase: 'failed', message: history.message });
    else
      setLoaded({
        phase: 'ready',
        state: state.state,
        history: history.renewals,
        more: history.more,
      });
  }, [agreement.id]);

  React.useEffect(() => {
    void load();
  }, [load]);

  if (loaded.phase === 'loading') {
    return (
      <p className="agr-note" data-testid="agr-renewal-loading">
        Reading the renewal settings…
      </p>
    );
  }
  if (loaded.phase === 'failed') {
    return (
      <EmptyState
        variant="compact"
        surface={false}
        tone="danger"
        title="The renewal settings could not be read"
        description={loaded.message}
        action={
          <Button variant="soft" onClick={() => void load()}>
            <RefreshCw aria-hidden />
            Try again
          </Button>
        }
      />
    );
  }

  const { state, history, more } = loaded;
  const banner = renewalBanner(state, renewalHref);
  const renewHint = state.can_renew
    ? undefined
    : state.current
      ? 'A renewal is already in progress.'
      : 'Only an agreement in effect or expired can be renewed.';

  return (
    <div className="agrn-page" data-testid="agr-renewal">
      <div className="agc-head">
        <div className="agc-head__text">
          <h2 className="agr-section-title">Renewal</h2>
          <p className="agr-note">
            When the agreement ends, how it renews and who is told. An expired agreement’s data
            sharing is disabled.
          </p>
        </div>
        <div className="agc-head__actions">
          {state.can_opt_out && !banner?.optOut ? (
            <Button
              variant="outline"
              onClick={() => setOptingOut(true)}
              data-testid="agr-renewal-opt-out"
            >
              <UserX aria-hidden />
              Opt out
            </Button>
          ) : null}
          <Button
            onClick={() => setRenewing(true)}
            disabled={!state.can_renew}
            title={renewHint}
            data-testid="agr-renewal-renew"
          >
            <RotateCw aria-hidden />
            Renew now
          </Button>
        </div>
      </div>

      {banner ? (
        <Alert variant={banner.tone} data-testid="agr-renewal-banner">
          <div className="agr-problem">
            <span>{banner.text}</span>
            {banner.optOut ? (
              <Button
                size="sm"
                variant="soft"
                onClick={() => setOptingOut(true)}
                data-testid="agr-renewal-banner-opt-out"
              >
                <UserX aria-hidden />
                Opt out
              </Button>
            ) : null}
            {banner.link ? (
              <Button asChild size="sm" variant="soft">
                <Link href={banner.link.href} data-testid="agr-renewal-banner-link">
                  {banner.link.label}
                </Link>
              </Button>
            ) : null}
          </div>
        </Alert>
      ) : null}

      <StatGrid columns={3} role="group" aria-label="Renewal dates" data-testid="agr-renewal-dates">
        <Stat
          label="End date"
          value={formatRenewalDay(state.effective_end)}
          footnote={daysLeftText(state.days_left)}
          data-testid="agr-renewal-end"
        />
        <Stat
          label="Decision deadline"
          value={formatRenewalDay(state.decision_deadline)}
          footnote={`${state.decision_days} days before the end`}
          data-testid="agr-renewal-deadline"
        />
        <Stat
          label="Next period"
          value={
            state.next_period ? periodText(state.next_period.start, state.next_period.end) : '—'
          }
          footnote={
            state.next_period
              ? 'The same length as this one.'
              : 'Set a start and an end date to renew for a period.'
          }
          data-testid="agr-renewal-next"
        />
      </StatGrid>

      <section className="agc-section" aria-labelledby="agrn-settings-title">
        <h3 id="agrn-settings-title" className="agr-section-title">
          <CalendarClock className="agrn-title__glyph" aria-hidden />
          Settings
        </h3>
        <SettingsForm
          state={state}
          onSaved={(next) => {
            setLoaded({ ...loaded, state: next });
            void load();
          }}
        />
      </section>

      <section className="agc-section" aria-labelledby="agrn-history-title">
        <h3 id="agrn-history-title" className="agr-section-title">
          Renewal history
        </h3>
        {history.length ? (
          <RenewalHistory renewals={history} agreementId={agreement.id} />
        ) : (
          <EmptyState
            variant="compact"
            title="No renewals yet"
            description="Renewals, opt-outs and renewal drafts of this agreement are listed here."
            data-testid="agr-renewal-history-empty"
          />
        )}
        {more ? (
          <p className="agr-note" data-testid="agr-renewal-more">
            Showing the newest 200 renewals.
          </p>
        ) : null}
      </section>

      <RenewDialog
        open={renewing}
        onOpenChange={setRenewing}
        state={state}
        onRenewed={(successor) => router.push(agreementTabHref(successor.id, 'terms'))}
      />
      <OptOutDialog
        open={optingOut}
        onOpenChange={setOptingOut}
        state={state}
        onOptedOut={(next) => {
          setLoaded({ ...loaded, state: next });
          update();
          void load();
        }}
      />
    </div>
  );
}
