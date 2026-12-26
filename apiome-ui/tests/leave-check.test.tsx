/**
 * The shared "can the reader leave this screen?" check (RCU-62, #7866).
 *
 * A `router.push` from code asks the dirty guard on screen, whichever component makes it; a clean
 * screen, the page the reader is already on, and a move after a save never ask.
 */

import * as React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import '@testing-library/jest-dom';

const push = jest.fn();
const router = { push };
jest.mock('next/navigation', () => ({ useRouter: () => router }));

import {
  currentLeaveGuard,
  guardedPush,
  leaveTo,
  registerLeaveGuard,
  requestLeave,
} from '../src/app/hooks/leaveCheck';
import { useReportDirty } from '../src/app/hooks/useReportDirty';
import { useUnsavedChangesGuard } from '../src/app/hooks/useUnsavedChangesGuard';
import { isUnsavedGuardSentinel } from '../src/app/hooks/unsavedChangesNavigation';

/** A screen holding a guard. */
function Screen({ dirty, onSave }: { dirty: boolean; onSave?: () => boolean }) {
  return <>{useUnsavedChangesGuard({ dirty, onSave }).dialog}</>;
}

beforeEach(() => {
  push.mockReset();
  window.history.replaceState(null, '', '/here?tab=a');
});

// Taking the guard's history entry off is asynchronous: let it finish before the next test.
afterEach(async () => {
  cleanup();
  await waitFor(() => expect(isUnsavedGuardSentinel(window.history.state)).toBe(false));
});

describe('guardedPush', () => {
  it('goes straight there when nothing is dirty', () => {
    render(<Screen dirty={false} />);
    act(() => guardedPush(router, '/there'));
    expect(push).toHaveBeenCalledWith('/there');
    expect(screen.queryByTestId('unsaved-changes-dialog')).not.toBeInTheDocument();
  });

  it('asks when dirty: Cancel stays', async () => {
    render(<Screen dirty />);
    act(() => guardedPush(router, '/there'));
    fireEvent.click(await screen.findByTestId('unsaved-changes-cancel'));
    await waitFor(() => expect(screen.queryByTestId('unsaved-changes-dialog')).not.toBeInTheDocument());
    expect(push).not.toHaveBeenCalled();
  });

  it('asks when dirty: Discard goes there, off the guard’s own history entry', async () => {
    render(<Screen dirty />);
    expect(isUnsavedGuardSentinel(window.history.state)).toBe(true);
    act(() => guardedPush(router, '/there'));
    fireEvent.click(await screen.findByTestId('unsaved-changes-discard'));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/there'));
    expect(push).toHaveBeenCalledTimes(1);
    expect(isUnsavedGuardSentinel(window.history.state)).toBe(false);
  });

  it('asks when dirty: Save saves first, and a refused save stays', async () => {
    const onSave = jest.fn().mockReturnValueOnce(false).mockReturnValueOnce(true);
    render(<Screen dirty onSave={onSave} />);
    act(() => guardedPush(router, '/there'));
    fireEvent.click(await screen.findByTestId('unsaved-changes-save'));
    await waitFor(() => expect(screen.queryByTestId('unsaved-changes-dialog')).not.toBeInTheDocument());
    expect(push).not.toHaveBeenCalled();

    act(() => guardedPush(router, '/there'));
    fireEvent.click(await screen.findByTestId('unsaved-changes-save'));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/there'));
    expect(onSave).toHaveBeenCalledTimes(2);
  });

  it('does not ask about the page the reader is already on', () => {
    render(<Screen dirty />);
    act(() => guardedPush(router, '/here?tab=a#part'));
    expect(push).toHaveBeenCalledWith('/here?tab=a#part');
    expect(screen.queryByTestId('unsaved-changes-dialog')).not.toBeInTheDocument();
  });

  it('keeps the first question when a second move is asked for', async () => {
    render(<Screen dirty />);
    act(() => guardedPush(router, '/first'));
    act(() => guardedPush(router, '/second'));
    fireEvent.click(await screen.findByTestId('unsaved-changes-discard'));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/first'));
    expect(push).toHaveBeenCalledTimes(1);
  });
});

describe('requestLeave and leaveTo', () => {
  it('runs the move at once when clean, and after the answer when dirty', async () => {
    const proceed = jest.fn();
    const view = render(<Screen dirty={false} />);
    act(() => requestLeave(proceed));
    expect(proceed).toHaveBeenCalledTimes(1);

    view.rerender(<Screen dirty />);
    act(() => requestLeave(proceed));
    expect(proceed).toHaveBeenCalledTimes(1);
    fireEvent.click(await screen.findByTestId('unsaved-changes-discard'));
    expect(proceed).toHaveBeenCalledTimes(2);
  });

  it('leaveTo never asks', async () => {
    render(<Screen dirty />);
    act(() => leaveTo(router, '/there'));
    await waitFor(() => expect(push).toHaveBeenCalledWith('/there'));
    expect(screen.queryByTestId('unsaved-changes-dialog')).not.toBeInTheDocument();
  });
});

describe('which guard answers', () => {
  it('is the newest one still dirty, and none once every screen is clean', () => {
    const older = { ask: jest.fn() };
    const newer = { ask: jest.fn() };
    const dropOlder = registerLeaveGuard(older);
    const dropNewer = registerLeaveGuard(newer);
    expect(currentLeaveGuard()).toBe(newer);
    dropNewer();
    expect(currentLeaveGuard()).toBe(older);
    dropNewer();
    expect(currentLeaveGuard()).toBe(older);
    dropOlder();
    expect(currentLeaveGuard()).toBeUndefined();
  });
});

describe('useReportDirty', () => {
  it('tells the page when a form gains and loses edits, and when it unmounts', () => {
    const report = jest.fn();
    const Form = ({ dirty }: { dirty: boolean }) => {
      useReportDirty(dirty, report);
      return null;
    };
    const view = render(<Form dirty={false} />);
    view.rerender(<Form dirty />);
    expect(report).toHaveBeenLastCalledWith(true);
    view.rerender(<Form dirty={false} />);
    expect(report).toHaveBeenLastCalledWith(false);
    view.rerender(<Form dirty />);
    view.unmount();
    expect(report).toHaveBeenLastCalledWith(false);
  });
});
