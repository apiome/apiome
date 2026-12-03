'use client';

import * as React from 'react';
import { toast } from '@/app/components/ui/toast';
import { checkRoute, type CheckQuery } from '@lib/contracts-check';
import { newHandoffKey, stashExchange } from '@lib/contracts-handoff';

export interface CheckHandoffLinkProps extends React.AnchorHTMLAttributes<HTMLAnchorElement> {
  /** What the address names: project, version, and the operation or the schema. */
  check: Partial<Omit<CheckQuery, 'problems' | 'from'>>;
  /** What is handed over: exchange JSON, or a payload's text when `check` is against a schema. `''` for nothing. */
  text: string;
  /** What `text` is called when it is too large to hand over. */
  what: 'exchange' | 'payload';
}

/**
 * A link to **Check a payload** that carries what is to be checked (SCT-6.7 #7409, SCT-9.9 #7484).
 *
 * The address names the check, never a payload: that goes through this tab's session storage under a
 * one-time key (`@lib/contracts-handoff`). It opens a new tab, so this page stays as it was.
 *
 * @param props - See {@link CheckHandoffLinkProps}; the rest goes to the `<a>`.
 * @returns The link.
 */
export const CheckHandoffLink = React.forwardRef<HTMLAnchorElement, CheckHandoffLinkProps>(function CheckHandoffLink(
  { check, text, what, ...rest },
  ref,
) {
  const [from] = React.useState(newHandoffKey);
  return (
    <a
      {...rest}
      ref={ref}
      href={checkRoute({ ...check, ...(text ? { from } : {}) })}
      target="_blank"
      // `opener` makes the browser copy this tab's session storage, where the text is.
      rel="opener"
      onClick={(event) => {
        if (!text || stashExchange(from, text)) return;
        event.preventDefault();
        toast.error(`This ${what} is too large to hand over. Copy it into Check a payload instead.`);
      }}
    />
  );
});
