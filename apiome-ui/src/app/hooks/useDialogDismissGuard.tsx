'use client';

/**
 * `useDialogDismissGuard` — one answer to "may this dialog close now?" (RCU-70, #7874).
 *
 * A Radix dialog closes on Escape, an outside click and its corner button, all through
 * `onOpenChange(false)`. A dialog that passes its parent's `onClose` straight to `onOpenChange`
 * therefore closes while a request is in flight (the request still completes, but nothing reads
 * its answer) and throws away an unsaved draft without a word.
 *
 * This hook is the gate between the two:
 *
 * - while `busy`, a dismissal is ignored;
 * - while `dirty`, a dismissal asks first, with the shared {@link AlertDialog}: **Keep editing**
 *   stays, **Discard** closes;
 * - otherwise the dialog closes at once.
 *
 * It is for a dialog's own close only. A page-level form uses `useUnsavedChangesGuard`, which also
 * covers links, Back and reload.
 *
 * @example
 * const guard = useDialogDismissGuard({ busy: saving, dirty, onClose: () => onOpenChange(false) });
 * return (
 *   <Dialog open={open} onOpenChange={guard.onOpenChange}>
 *     …<Button onClick={guard.requestClose}>Cancel</Button>
 *     {guard.dialog}
 *   </Dialog>
 * );
 */

import * as React from 'react';

import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/app/components/ui/AlertDialog';
import { Button } from '@/app/components/ui/Button';

/** Options for {@link useDialogDismissGuard}. */
export interface DialogDismissGuardOptions {
  /** True while a request is in flight: a dismissal is ignored. */
  busy: boolean;
  /** True while the dialog holds work that closing would lose: a dismissal asks first. */
  dirty: boolean;
  /** Close the dialog. Called at once when clean, and after **Discard** when dirty. */
  onClose: () => void;
  /** Confirm title. Defaults to "Discard your changes?". */
  title?: string;
  /** Confirm body. Defaults to a sentence naming what is lost. */
  description?: string;
}

/** What {@link useDialogDismissGuard} returns. */
export interface DialogDismissGuard {
  /** Hand this to the dialog's `onOpenChange`. Opening is passed over; closing is guarded. */
  onOpenChange: (open: boolean) => void;
  /** Guarded close for the dialog's own Cancel button. */
  requestClose: () => void;
  /** The confirm. Render it once, inside or beside the dialog. */
  dialog: React.ReactNode;
  /** True while the confirm is asking. */
  asking: boolean;
}

const DEFAULT_TITLE = 'Discard your changes?';
const DEFAULT_DESCRIPTION = 'Your changes have not been saved. Closing now discards them.';

/**
 * Guard a dialog's dismissal. See the module comment.
 *
 * @param options See {@link DialogDismissGuardOptions}.
 * @returns See {@link DialogDismissGuard}.
 */
export function useDialogDismissGuard(options: DialogDismissGuardOptions): DialogDismissGuard {
  const { busy, dirty, onClose, title = DEFAULT_TITLE, description = DEFAULT_DESCRIPTION } = options;
  const [asking, setAsking] = React.useState(false);

  const requestClose = React.useCallback(() => {
    if (busy) return;
    if (dirty) {
      setAsking(true);
      return;
    }
    onClose();
  }, [busy, dirty, onClose]);

  const onOpenChange = React.useCallback(
    (open: boolean) => {
      if (!open) requestClose();
    },
    [requestClose]
  );

  const discard = React.useCallback(() => {
    setAsking(false);
    onClose();
  }, [onClose]);

  const dialog = (
    <AlertDialog open={asking} onOpenChange={(open) => (open ? undefined : setAsking(false))}>
      <AlertDialogContent data-testid="dialog-dismiss-confirm">
        <AlertDialogHeader>
          <AlertDialogTitle>{title}</AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
        </AlertDialogHeader>
        <AlertDialogFooter>
          <AlertDialogCancel data-testid="dialog-dismiss-keep">Keep editing</AlertDialogCancel>
          <Button type="button" variant="danger" onClick={discard} data-testid="dialog-dismiss-discard">
            Discard
          </Button>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );

  return { onOpenChange, requestClose, dialog, asking };
}
