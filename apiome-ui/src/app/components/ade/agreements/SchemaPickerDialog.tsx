'use client';

/**
 * The **Add schema** dialog of an agreement's Data sharing tab — CAG-2.1 (#6981).
 *
 * Browses the workspace's captured schemas — the frozen class schemas of published or frozen
 * project versions (`GET /api/agreements/shareable-schemas`) — grouped by project version, with a
 * search over class names and projects. Choosing a class hands it to the tab, which adds it with
 * every property included; a class the agreement already shares cannot be chosen again.
 */

import * as React from 'react';
import { Plus, RefreshCw, Search } from 'lucide-react';
import {
  Badge,
  Button,
  Dialog,
  DialogBody,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  EmptyState,
  Input,
} from '@/app/components/ui';
import { groupShareable, type ShareableSchema } from '@lib/agreement-data-sharing';
import { fetchShareableSchemas } from './agreementsApi';

/** How long the search waits after the last key before it asks REST. */
const SEARCH_DELAY_MS = 250;

/**
 * The schema picker.
 *
 * @param props - `open` / `onOpenChange`; the class schema ids already shared (`taken`); `onPick`,
 *   called with the chosen class schema.
 * @returns The dialog.
 */
export function SchemaPickerDialog({
  open,
  onOpenChange,
  taken,
  onPick,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  taken: readonly string[];
  onPick: (schema: ShareableSchema) => void;
}) {
  const [q, setQ] = React.useState('');
  const [schemas, setSchemas] = React.useState<ShareableSchema[] | null>(null);
  const [more, setMore] = React.useState(false);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [attempt, setAttempt] = React.useState(0);

  React.useEffect(() => {
    if (!open) return;
    let live = true;
    const timer = window.setTimeout(async () => {
      setFailure(null);
      const answer = await fetchShareableSchemas(q);
      if (!live) return;
      if (answer.ok) {
        setSchemas(answer.schemas);
        setMore(answer.more);
      } else {
        setFailure(answer.message);
      }
    }, SEARCH_DELAY_MS);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [open, q, attempt]);

  const groups = groupShareable(schemas ?? []);
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="lg" data-testid="agr-schema-picker">
        <DialogHeader>
          <DialogTitle>Add a schema</DialogTitle>
          <DialogDescription>
            Pick a class from a published or frozen project version. Every property is included;
            leave out the ones you do not share on the tab.
          </DialogDescription>
        </DialogHeader>
        <DialogBody className="agr-dialog-body">
          <label className="agr-picker__search">
            <Search aria-hidden className="agr-picker__search-icon" />
            <span className="sr-only">Search schemas</span>
            <Input
              type="search"
              value={q}
              onChange={(event) => setQ(event.target.value)}
              placeholder="Search by class or project"
              data-testid="agr-schema-search"
            />
          </label>
          {failure ? (
            <EmptyState
              variant="compact"
              surface={false}
              tone="danger"
              title="The schemas could not be read"
              description={failure}
              action={
                <Button variant="soft" onClick={() => setAttempt((n) => n + 1)}>
                  <RefreshCw aria-hidden />
                  Try again
                </Button>
              }
            />
          ) : schemas === null ? (
            <p className="agr-note">Reading the schemas…</p>
          ) : groups.length === 0 ? (
            <EmptyState
              variant="compact"
              surface={false}
              title={q.trim() ? 'No schema matches' : 'No captured schemas yet'}
              description={
                q.trim()
                  ? 'Try another class or project name.'
                  : 'Publish or freeze a project version; its classes can then be shared.'
              }
              data-testid="agr-schema-empty"
            />
          ) : (
            <div className="agr-picker__groups" data-testid="agr-schema-groups">
              {groups.map((group) => (
                <section
                  key={group.key}
                  className="agr-picker__group"
                  aria-label={`${group.project_name} ${group.version_label}`}
                >
                  <h3 className="agr-picker__group-title">
                    {group.project_name}
                    <Badge variant="neutral" mono square>
                      {group.version_label}
                    </Badge>
                    {group.published ? null : <Badge variant="warn">Frozen</Badge>}
                  </h3>
                  <ul className="agr-picker__list">
                    {group.schemas.map((schema) => {
                      const shared = taken.includes(schema.class_schema_id);
                      return (
                        <li key={schema.class_schema_id} className="agr-picker__item">
                          <div className="agr-picker__item-text">
                            <span className="agr-picker__class">{schema.class_name}</span>
                            <span className="agr-note">
                              {schema.properties.length} propert
                              {schema.properties.length === 1 ? 'y' : 'ies'}
                              {schema.class_description ? ` · ${schema.class_description}` : ''}
                            </span>
                          </div>
                          <Button
                            size="sm"
                            variant="soft"
                            disabled={shared}
                            title={shared ? 'This schema is already shared' : undefined}
                            onClick={() => onPick(schema)}
                            data-testid={`agr-schema-pick-${schema.class_name}`}
                          >
                            <Plus aria-hidden />
                            {shared ? 'Shared' : 'Add'}
                          </Button>
                        </li>
                      );
                    })}
                  </ul>
                </section>
              ))}
              {more ? (
                <p className="agr-note">
                  Showing the first 200 classes. Search to narrow the list.
                </p>
              ) : null}
            </div>
          )}
        </DialogBody>
      </DialogContent>
    </Dialog>
  );
}
