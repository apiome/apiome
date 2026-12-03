'use client';

/**
 * **Strictness** and the reading (**Provider** / **Consumer**) of a check — the two controls under
 * **Your payload** on Check a payload (SCT-6.2, #7404), shared since SCT-9.5 (#7480) with the Test
 * bench tab, so both screens choose how a payload is judged with the same controls.
 */

import * as React from 'react';
import { Segmented, SegmentedItem } from '@/app/components/ui';
import { MODES, MODE_HINT, PROFILES, type Mode, type Profile } from '@lib/contracts-check';

/** Props for {@link CheckOptions}. */
export interface CheckOptionsProps {
  profile: Profile;
  mode: Mode;
  onProfile: (profile: Profile) => void;
  onMode: (mode: Mode) => void;
  /** The label of the reading control: what is read (`Read the response as`). */
  modeLabel?: string;
  /** What each reading means, for its `title`. */
  modeHint?: Record<Mode, string>;
  /** The prefix of the controls' ids and test ids (`ctk` on the Check page). */
  idPrefix?: string;
  /** Drawn after the controls, on the same row (the reason a check cannot run). */
  children?: React.ReactNode;
}

/**
 * The two controls.
 *
 * @param props - What is chosen, and how it changes.
 * @returns The row.
 */
export function CheckOptions({
  profile,
  mode,
  onProfile,
  onMode,
  modeLabel = 'Read the response as',
  modeHint = MODE_HINT,
  idPrefix = 'ctk',
  children,
}: CheckOptionsProps) {
  return (
    <div className="ctk-options">
      <div className="ppub-field">
        <span className="ppub-field__label" id={`${idPrefix}-profile-label`}>
          Strictness
        </span>
        <Segmented size="sm" aria-labelledby={`${idPrefix}-profile-label`} value={profile} onValueChange={(value) => onProfile(value as Profile)}>
          {PROFILES.map((item) => (
            <SegmentedItem key={item} value={item} data-testid={`${idPrefix}-profile-${item}`}>
              {item[0].toUpperCase() + item.slice(1)}
            </SegmentedItem>
          ))}
        </Segmented>
      </div>
      <div className="ppub-field">
        <span className="ppub-field__label" id={`${idPrefix}-mode-label`}>
          {modeLabel}
        </span>
        <Segmented size="sm" aria-labelledby={`${idPrefix}-mode-label`} value={mode} onValueChange={(value) => onMode(value as Mode)}>
          {MODES.map((item) => (
            <SegmentedItem key={item} value={item} title={modeHint[item]} data-testid={`${idPrefix}-mode-${item}`}>
              {item[0].toUpperCase() + item.slice(1)}
            </SegmentedItem>
          ))}
        </Segmented>
      </div>
      {children}
    </div>
  );
}

export default CheckOptions;
