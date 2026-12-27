'use client';

import React, { createContext, useContext, useRef, useState, useCallback, ReactNode } from 'react';
import { UNKNOWN_FAILURE, voiceFailure } from '../../../../lib/copy-voice';
import ConfirmDialog, { type ConfirmDialogProps } from '../dialogs/ConfirmDialog';
import AlertDialog, { type AlertDialogProps } from '../dialogs/AlertDialog';
import PromptDialog, { type PromptDialogProps } from '../dialogs/PromptDialog';

/**
 * The app's imperative dialogs (HIVE-2.7, #5286).
 *
 * `await confirm({…})` reads like the native browser confirm it replaced, which is the whole
 * point: the call site keeps its shape and the browser's unstyled, unthemed, untranslatable
 * box goes away. This ticket adds the third member the app was still missing — `prompt` —
 * and an optional `perform` hook on both, so the dialog can stay open and marked busy while
 * the request it authorised is in flight instead of vanishing and reappearing as a toast.
 *
 * The provider owns exactly one of each dialog at a time: ask, await, then ask again. A second
 * call while one is open replaces it, and the replaced one is answered as if it was cancelled —
 * `false`, or `null` for a prompt — so its caller is never left waiting (RCU-62, #7866). If its
 * `perform` was already running, that work decides the answer instead.
 */

/** What the caller passes to `confirm()`. The component's own wiring is not its business. */
export type ConfirmOptions = Omit<
  ConfirmDialogProps,
  'open' | 'onConfirm' | 'onCancel' | 'busy' | 'error'
> & {
  /**
   * The work the confirm authorises, run **while the dialog stays open and busy**.
   *
   * Resolving closes the dialog and `confirm()` resolves `true`. Throwing keeps it open and
   * shows the error inside it, so the reader can retry or cancel without losing the context
   * they just confirmed against. Omit it and `confirm()` behaves exactly as it always has:
   * it closes on the click and resolves `true`.
   */
  perform?: () => void | Promise<void>;
};

/** What the caller passes to `alert()`. */
export type AlertOptions = Omit<AlertDialogProps, 'open' | 'onClose'>;

/** What the caller passes to `prompt()`. */
export type PromptOptions = Omit<
  PromptDialogProps,
  'open' | 'onSubmit' | 'onCancel' | 'busy' | 'error'
> & {
  /**
   * The work the answer feeds, run **while the dialog stays open and busy**.
   *
   * Throwing keeps the dialog open with the message under the field — which is where a
   * server's "that name is taken" belongs, next to the name that is taken.
   *
   * @param value The trimmed value.
   */
  perform?: (value: string) => void | Promise<void>;
};

interface DialogContextType {
  /**
   * Ask a yes/no question.
   *
   * @param options Title, message, tone, labels, and optionally a type-to-confirm gate.
   * @returns `true` if confirmed (and, with `perform`, only after it succeeded).
   */
  confirm: (options: ConfirmOptions) => Promise<boolean>;
  /**
   * Report something the reader only has to acknowledge.
   *
   * @param options Title, message and tone.
   * @returns Resolves when the reader dismisses it.
   */
  alert: (options: AlertOptions) => Promise<void>;
  /**
   * Ask for one value.
   *
   * @param options Title, field label, default value, hint and validation.
   * @returns The **trimmed** value, or `null` if the reader cancelled — the same contract as
   *   the native browser prompt it replaces, so call sites keep their `if (!name) return;`.
   */
  prompt: (options: PromptOptions) => Promise<string | null>;
}

const DialogContext = createContext<DialogContextType | undefined>(undefined);

interface DialogProviderProps {
  children: ReactNode;
}

/** One open dialog: its options, how to settle the caller's promise, and its live state. */
interface DialogState<TOptions, TResult> {
  options: TOptions;
  resolve: (value: TResult) => void;
  /** A `perform` is running: the dialog is locked open. */
  busy: boolean;
  /** What the last `perform` threw, shown inside the dialog. */
  error: string | null;
}

/** The question one dialog is asking, as the next call has to see it. */
interface DialogSlot<TResult> {
  /** Settles the caller's promise. Settling twice is harmless: the first answer stands. */
  resolve: (value: TResult) => void;
  /** Its `perform` is running, and will settle the promise itself. */
  running: boolean;
}

/**
 * Hand a dialog to a new question, answering the one it replaces.
 *
 * @param slot The dialog's current question.
 * @param resolve Settles the new question.
 * @param dismissed The answer a cancelled dialog gives.
 */
function takeSlot<TResult>(
  slot: React.RefObject<DialogSlot<TResult> | null>,
  resolve: (value: TResult) => void,
  dismissed: TResult
): void {
  if (slot.current && !slot.current.running) slot.current.resolve(dismissed);
  slot.current = { resolve, running: false };
}

/**
 * Mark whether the question on screen has its `perform` running.
 *
 * @param slot The dialog's current question.
 * @param resolve The question meant; ignored when another has replaced it.
 * @param running Whether the work is under way.
 * @returns Whether that question is still the one on screen.
 */
function markRunning<TResult>(
  slot: React.RefObject<DialogSlot<TResult> | null>,
  resolve: (value: TResult) => void,
  running: boolean
): boolean {
  if (slot.current?.resolve !== resolve) return false;
  slot.current.running = running;
  return true;
}

/**
 * Read a thrown value as a sentence for the dialog.
 *
 * @param cause Whatever `perform` threw.
 * @returns Its message — a failure naming a next action (DESIGN.md §10), a rule as written —
 *   or a generic one for a non-`Error`.
 */
function failureMessage(cause: unknown): string {
  if (cause instanceof Error && cause.message) return voiceFailure(cause.message);
  if (typeof cause === 'string' && cause) return voiceFailure(cause);
  return UNKNOWN_FAILURE;
}

export const DialogProvider: React.FC<DialogProviderProps> = ({ children }) => {
  const [confirmState, setConfirmState] = useState<DialogState<ConfirmOptions, boolean> | null>(
    null
  );
  const [alertState, setAlertState] = useState<DialogState<AlertOptions, void> | null>(null);
  const [promptState, setPromptState] = useState<DialogState<PromptOptions, string | null> | null>(
    null
  );

  const confirmSlot = useRef<DialogSlot<boolean> | null>(null);
  const alertSlot = useRef<DialogSlot<void> | null>(null);
  const promptSlot = useRef<DialogSlot<string | null> | null>(null);

  const confirm = useCallback(
    (options: ConfirmOptions) =>
      new Promise<boolean>((resolve) => {
        takeSlot(confirmSlot, resolve, false);
        setConfirmState({ options, resolve, busy: false, error: null });
      }),
    []
  );

  const alert = useCallback(
    (options: AlertOptions) =>
      new Promise<void>((resolve) => {
        takeSlot(alertSlot, resolve, undefined);
        setAlertState({ options, resolve, busy: false, error: null });
      }),
    []
  );

  const prompt = useCallback(
    (options: PromptOptions) =>
      new Promise<string | null>((resolve) => {
        takeSlot(promptSlot, resolve, null);
        setPromptState({ options, resolve, busy: false, error: null });
      }),
    []
  );

  /**
   * The confirm's primary action.
   *
   * Without `perform` this closes and resolves `true`. With one, the dialog is marked busy
   * for the duration and only closes if the work succeeded.
   */
  const handleConfirm = async () => {
    if (!confirmState || confirmState.busy) return;
    const { options, resolve } = confirmState;
    if (!options.perform) {
      setConfirmState(null);
      resolve(true);
      return;
    }
    setConfirmState({ ...confirmState, busy: true, error: null });
    markRunning(confirmSlot, resolve, true);
    try {
      await options.perform();
      if (markRunning(confirmSlot, resolve, false)) setConfirmState(null);
      resolve(true);
    } catch (cause) {
      if (!markRunning(confirmSlot, resolve, false)) {
        // Replaced while it ran: there is no dialog left to retry in.
        resolve(false);
        return;
      }
      setConfirmState((current) =>
        current ? { ...current, busy: false, error: failureMessage(cause) } : current
      );
    }
  };

  const handleCancel = () => {
    if (!confirmState || confirmState.busy) return;
    setConfirmState(null);
    confirmState.resolve(false);
  };

  const handleAlertClose = () => {
    if (!alertState) return;
    setAlertState(null);
    alertState.resolve();
  };

  /**
   * The prompt's submit.
   *
   * @param value The trimmed value the dialog validated.
   */
  const handlePromptSubmit = async (value: string) => {
    if (!promptState || promptState.busy) return;
    const { options, resolve } = promptState;
    if (!options.perform) {
      setPromptState(null);
      resolve(value);
      return;
    }
    setPromptState({ ...promptState, busy: true, error: null });
    markRunning(promptSlot, resolve, true);
    try {
      await options.perform(value);
      if (markRunning(promptSlot, resolve, false)) setPromptState(null);
      resolve(value);
    } catch (cause) {
      if (!markRunning(promptSlot, resolve, false)) {
        resolve(null);
        return;
      }
      setPromptState((current) =>
        current ? { ...current, busy: false, error: failureMessage(cause) } : current
      );
    }
  };

  const handlePromptCancel = () => {
    if (!promptState || promptState.busy) return;
    setPromptState(null);
    promptState.resolve(null);
  };

  return (
    <DialogContext.Provider value={{ confirm, alert, prompt }}>
      {children}
      {confirmState && (
        <ConfirmDialog
          {...confirmState.options}
          open
          busy={confirmState.busy}
          error={confirmState.error}
          onConfirm={handleConfirm}
          onCancel={handleCancel}
        />
      )}
      {alertState && (
        <AlertDialog {...alertState.options} open onClose={handleAlertClose} />
      )}
      {promptState && (
        <PromptDialog
          {...promptState.options}
          open
          busy={promptState.busy}
          error={promptState.error}
          onSubmit={handlePromptSubmit}
          onCancel={handlePromptCancel}
        />
      )}
    </DialogContext.Provider>
  );
};

export const useDialog = (): DialogContextType => {
  const context = useContext(DialogContext);
  if (!context) {
    throw new Error('useDialog must be used within a DialogProvider');
  }
  return context;
};
