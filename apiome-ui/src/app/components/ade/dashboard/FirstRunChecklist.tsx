'use client';

/**
 * Dashboard first-run checklist (#3614; redrawn for Hive by HIVE-4.6, #5300; its steps replaced
 * by REL-21, #8113).
 *
 * Five steps, the same with or without a Designer: import an API, see its score, fix the top
 * finding, publish it, view it in Browse. The sample project counts for nothing, so a new
 * workspace opens on 0 of 5 with "Import an API" next (see `./firstRunChecklist`).
 *
 * Kept from the Hive card: the honey skin, the five-column grid, exactly one step marked **Next**
 * (the first incomplete one, the only step with a button), the dismissal under
 * `ade.dashboard.firstRunChecklist.dismissed`, and a finished card that offers "Open Browse".
 */

import { useState } from 'react';
import Link from 'next/link';
import { ArrowRight, CircleCheck, Circle, ExternalLink, Rocket, X } from 'lucide-react';

import { Badge } from '../../ui/Badge';
import { Button } from '../../ui/Button';
import { Card } from '../../ui/Card';
import { cn } from '../../../../../lib/utils';
import { BROWSE_APP_URL } from '../../../../../lib/app-urls';
import { OPEN_ACTIONS, openActionHref } from '../../shell/openActions';
import { HexProgress } from './home/HexProgress';
import {
  type ChecklistSignal,
  type PersonalProgress,
  type StepId,
  deriveCompletion,
  isDismissed,
  readPersonalProgress,
  recordBrowseOpened,
  setDismissed,
} from './firstRunChecklist';

/** One step of the path to a published, browsable spec. */
interface StepDef {
  id: StepId;
  label: string;
  hint: string;
  href: string;
  /**
   * The button's own words, when this is the Next step.
   *
   * Deliberately not the step's `label`: a button repeating the heading directly above it says
   * the same thing twice to a screen reader working through the card, and names the *state*
   * ("Publish it") where a button should name the *destination* ("Go to versions").
   */
  cta: string;
  /** True when the step leaves the app, so the button is an `<a>` with an external glyph. */
  external?: boolean;
}

/** The projects page, where an API is imported and its report opened. */
const PROJECTS_HREF = '/ade/dashboard/projects';

/** The five steps, in the order a person takes them. */
const STEPS: StepDef[] = [
  { id: 'import', label: 'Import an API', hint: 'Bring in a spec you already have.', href: openActionHref(PROJECTS_HREF, OPEN_ACTIONS.importSpec), cta: 'Import a spec' },
  { id: 'score', label: 'See its score', hint: 'Open its lint and quality report.', href: PROJECTS_HREF, cta: 'Go to projects' },
  { id: 'fix', label: 'Fix the top finding', hint: 'Raise the score above where it started.', href: PROJECTS_HREF, cta: 'Go to projects' },
  { id: 'publish', label: 'Publish it', hint: 'Publish a version so it becomes browsable.', href: '/ade/dashboard/versions', cta: 'Go to versions' },
  { id: 'browse', label: 'View it in Browse', hint: 'See your published spec render publicly.', href: BROWSE_APP_URL, cta: 'Open Browse', external: true },
];

/** Props for {@link FirstRunChecklist}. */
interface FirstRunChecklistProps {
  /** The dashboard counts completion is derived from. */
  stats: ChecklistSignal;
}

/**
 * Draw the checklist.
 *
 * @param props See {@link FirstRunChecklistProps}.
 * @returns The honey card, or `null` once the reader has dismissed it.
 */
export function FirstRunChecklist({ stats }: FirstRunChecklistProps) {
  // Lazily read the dismissal flag. Safe because this component is only mounted client-side after
  // the dashboard finishes loading (the parent gates on !isLoading), so it is never server-rendered
  // and there is no hydration mismatch; isDismissed() also returns false when storage is absent.
  const [dismissed, setDismissedState] = useState<boolean>(() => isDismissed());

  // What this reader has done, read once like the dismissal flag: storage is the browser's, and
  // this component is only mounted client-side (see above).
  const [personal, setPersonal] = useState<PersonalProgress>(() => readPersonalProgress());

  if (dismissed) return null;

  const steps = STEPS;
  const done = deriveCompletion(stats, personal);
  // Opening Browse counts only after publishing: the flag is never set before then.
  const handleBrowseOpened = () => {
    if (!done.publish) return;
    recordBrowseOpened();
    setPersonal((current) => ({ ...current, browseOpened: true }));
  };
  const completed = steps.filter((step) => done[step.id]).length;
  const finished = completed === steps.length;
  // The one step that gets a button. `findIndex` rather than "the first not done" computed twice,
  // so the card and the grid cannot disagree about which step is next.
  const nextIndex = steps.findIndex((step) => !done[step.id]);

  const handleDismiss = () => {
    setDismissed();
    setDismissedState(true);
  };

  return (
    <Card variant="honey" className="home-checklist" role="group" aria-labelledby="home-checklist-title">
      <div className="home-checklist__head">
        <div className="home-checklist__lede">
          <span className="home-checklist__mark" aria-hidden>
            <Rocket />
          </span>
          <div className="home-checklist__text">
            <div className="home-checklist__titlerow">
              <h2 id="home-checklist-title">
                {finished ? "You're all set" : 'Get to your first published spec'}
              </h2>
              <Badge variant={finished ? 'ok' : 'honey'}>
                {completed} / {steps.length} done
              </Badge>
            </div>
            <p className="home-checklist__desc">
              {finished
                ? 'You have published a browsable spec — explore Browse, or dismiss this.'
                : 'Reach a published, browsable spec in a few steps. Dismiss anytime.'}
            </p>
          </div>
        </div>
        <div className="home-checklist__aside">
          {finished ? (
            <Button variant="honey" size="sm" asChild>
              <a href={BROWSE_APP_URL} target="_blank" rel="noopener noreferrer" onClick={handleBrowseOpened}>
                Open Browse
                <ExternalLink aria-hidden />
              </a>
            </Button>
          ) : null}
          <HexProgress done={completed} total={steps.length} />
          <Button
            variant="ghost"
            size="icon"
            onClick={handleDismiss}
            aria-label="Dismiss getting-started checklist"
          >
            <X aria-hidden />
          </Button>
        </div>
      </div>

      <ol className="home-steps" data-steps={steps.length}>
        {steps.map((step, index) => {
          const isDone = done[step.id];
          const isNext = index === nextIndex;
          const StepIcon = isDone ? CircleCheck : Circle;
          const GoIcon = step.external ? ExternalLink : ArrowRight;

          return (
            <li
              key={step.id}
              className={cn('home-step', isDone && 'home-step--done', isNext && 'home-step--next')}
              data-step={step.id}
            >
              <p className="home-step__title">
                <StepIcon className="home-step__mark" aria-hidden />
                <span className="home-step__label">{step.label}</span>
                {isNext ? (
                  <Badge variant="honey" className="home-step__badge">
                    Next
                  </Badge>
                ) : null}
              </p>
              <p className="home-step__hint">{step.hint}</p>
              {isNext ? (
                <Button variant="honey" size="sm" asChild className="home-step__go">
                  {step.external ? (
                    <a href={step.href} target="_blank" rel="noopener noreferrer" onClick={handleBrowseOpened}>
                      {step.cta}
                      <GoIcon aria-hidden />
                    </a>
                  ) : (
                    <Link href={step.href}>
                      {step.cta}
                      <GoIcon aria-hidden />
                    </Link>
                  )}
                </Button>
              ) : null}
            </li>
          );
        })}
      </ol>
    </Card>
  );
}

export default FirstRunChecklist;
