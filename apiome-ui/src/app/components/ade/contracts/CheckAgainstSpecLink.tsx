'use client';

import * as React from 'react';
import { ScanSearch } from 'lucide-react';
import { Button } from '@/app/components/ui/Button';
import { toast } from '@/app/components/ui/toast';
import { checkRoute } from '@lib/contracts-check';
import { tryItExchange, type TryItCall } from '@lib/contracts-from-source';
import { newHandoffKey, stashExchange } from '@lib/contracts-handoff';

/**
 * **Check against the spec** on a mock response (SCT-6.7, #7409): opens **Check a payload** in a new
 * tab with the project, version and operation in the address and the exchange pre-filled.
 *
 * @param props.project - The project's handle or id.
 * @param props.version - The version's label or id.
 * @param props.operation - The operation, as `METHOD /path` or an operationId, when it is known.
 * @param props.call - What was sent and what came back.
 * @param props.blocked - Why this exchange cannot be checked, or `null`.
 * @param props.testId - The control's test id.
 * @returns The link, or the disabled button with its reason.
 */
export function CheckAgainstSpecLink({
  project,
  version,
  operation,
  call,
  blocked = null,
  testId,
}: {
  project: string;
  version?: string | null;
  operation?: string | null;
  call: TryItCall;
  blocked?: string | null;
  testId: string;
}) {
  const [from] = React.useState(newHandoffKey);
  const label = (
    <>
      <ScanSearch aria-hidden />
      Check against the spec
    </>
  );
  if (blocked) {
    return (
      <Button type="button" variant="outline" size="sm" disabled title={blocked} data-testid={testId}>
        {label}
      </Button>
    );
  }
  return (
    <Button variant="outline" size="sm" asChild>
      <a
        href={checkRoute({ project, version: version ?? '', operation: operation ?? '', from })}
        target="_blank"
        // `opener` makes the browser copy this tab's session storage, where the exchange is.
        rel="opener"
        onClick={(event) => {
          if (stashExchange(from, tryItExchange(call))) return;
          event.preventDefault();
          toast.error('This exchange is too large to hand over. Copy it into Check a payload instead.');
        }}
        data-testid={testId}
      >
        {label}
      </a>
    </Button>
  );
}
