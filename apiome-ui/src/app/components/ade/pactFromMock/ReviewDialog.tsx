'use client';

/**
 * **Review the generated pact** — the dialog of Generate a pact from a mock (PFX-9.3, #7321).
 *
 * The change since the consumer's previous pact comes first (new and dropped interactions, fields
 * now expected or no longer needed, and a callout when the pact got looser); the Pact JSON second.
 * **Publish pact** sends the document through the Publish page's route (PFX-8.3), so webhooks,
 * pending pacts and verification work as for any other pact. **Download** saves the file for
 * `apiome pact publish`. A pact over the publish limit, or a role without `pacts:create`, cannot
 * publish and the dialog says why.
 */

import * as React from 'react';
import { Download, Equal, FileUp, Info, Minus, Plus } from 'lucide-react';
import {
  Alert,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  Input,
  Label,
  Tabs,
  TabsContent,
  TabsList,
  TabsTrigger,
} from '@/app/components/ui';
import {
  captureTag,
  changeLines,
  looserNote,
  type ChangeLine,
  type GenerateAnswer,
} from '@lib/pact-from-mock';

/** The glyph of each kind of change. */
const GLYPH: Record<
  ChangeLine['kind'],
  React.ComponentType<{ className?: string; 'aria-hidden'?: boolean }>
> = {
  new: Plus,
  changed: Plus,
  gone: Minus,
  same: Equal,
  note: Info,
};

/** What {@link ReviewDialog} shows and does. */
export interface ReviewDialogProps {
  /** The generation to review; `null` closes the dialog. */
  answer: GenerateAnswer | null;
  open: boolean;
  onClose: () => void;
  branch: string;
  onBranch: (branch: string) => void;
  /** Why publishing is not possible for this viewer, or `null`. */
  cannotPublish: string | null;
  /** A refusal of the last publish. */
  problem: string | null;
  publishing: boolean;
  onPublish: () => void;
  onDownload: () => void;
}

/**
 * The dialog.
 *
 * @param props - The generation and the actions.
 * @returns The dialog.
 */
export function ReviewDialog(props: ReviewDialogProps) {
  const { answer, open, branch, cannotPublish, problem, publishing } = props;
  const report = answer?.report ?? null;
  const pact = answer?.pact ?? null;
  const lines = report ? changeLines(report.previous) : [];
  const looser = report ? looserNote(report.previous) : null;
  const blocked = report?.publishProblem ?? cannotPublish;
  return (
    <Dialog
      open={open && Boolean(report && pact)}
      onOpenChange={(next) => !next && props.onClose()}
    >
      {report && pact ? (
        <DialogContent size="lg" data-testid="pfm-review">
          <DialogHeader>
            <DialogTitle>Review the generated pact</DialogTitle>
            <DialogDescription>
              {report.consumer} {report.consumerVersion} → {report.provider} ·{' '}
              {report.interactions.length}{' '}
              {report.interactions.length === 1 ? 'interaction' : 'interactions'} ·{' '}
              {report.source.kind === 'scenarios' ? (
                'from the mock’s scenarios'
              ) : report.source.kind === 'traffic' ? (
                <>
                  from past traffic of <span className="ppx__mono">{report.consumer}</span>
                </>
              ) : (
                <>
                  from capture{' '}
                  <span className="ppx__mono">
                    {captureTag(report.consumer, report.consumerVersion)}
                  </span>
                </>
              )}
            </DialogDescription>
          </DialogHeader>
          <DialogBody>
            <Tabs defaultValue="changes">
              <TabsList aria-label="What to review">
                <TabsTrigger value="changes">Changes since the last pact</TabsTrigger>
                <TabsTrigger value="json">Pact JSON</TabsTrigger>
              </TabsList>
              <TabsContent value="changes" className="ppub-panel">
                <ul className="pfm-changes" data-testid="pfm-changes">
                  {lines.map((line, index) => {
                    const Glyph = GLYPH[line.kind];
                    return (
                      <li key={index} className={`pfm-change pfm-change--${line.kind}`}>
                        <Glyph aria-hidden className="pfm-change__glyph" />
                        <span>
                          {line.lead ? <b>{line.lead}</b> : null} {line.text}
                        </span>
                      </li>
                    );
                  })}
                </ul>
                {looser ? (
                  <Alert variant="warn" data-testid="pfm-looser">
                    {looser}
                  </Alert>
                ) : null}
              </TabsContent>
              <TabsContent value="json" className="ppub-panel">
                <pre
                  className="pfm-code pfm-code--tall"
                  aria-label="Pact"
                  tabIndex={0}
                  data-testid="pfm-json"
                >
                  {JSON.stringify(pact, null, 2)}
                </pre>
              </TabsContent>
            </Tabs>
            <div className="ppub-field">
              <Label htmlFor="pfm-branch">Branch (optional)</Label>
              <Input
                id="pfm-branch"
                value={branch}
                maxLength={255}
                placeholder="main"
                onChange={(event) => props.onBranch(event.target.value)}
              />
              <p className="ppub-hint">
                The branch {report.consumer} {report.consumerVersion} was built from. The provider’s
                pipeline selects pacts by it.
              </p>
            </div>
            {blocked ? (
              <Alert variant="warn" data-testid="pfm-review-blocked">
                {blocked}
              </Alert>
            ) : null}
            {problem ? (
              <Alert variant="danger" data-testid="pfm-review-problem">
                {problem}
              </Alert>
            ) : null}
          </DialogBody>
          <DialogFooter>
            <Button variant="outline" onClick={props.onClose}>
              Keep editing
            </Button>
            <Button variant="outline" onClick={props.onDownload} data-testid="pfm-download">
              <Download aria-hidden />
              Download
            </Button>
            <Button
              onClick={props.onPublish}
              disabled={publishing || Boolean(blocked)}
              title={publishing ? 'Publishing the pact…' : (blocked ?? undefined)}
              data-testid="pfm-publish"
            >
              <FileUp aria-hidden />
              {publishing ? 'Publishing…' : 'Publish pact'}
            </Button>
          </DialogFooter>
        </DialogContent>
      ) : null}
    </Dialog>
  );
}
