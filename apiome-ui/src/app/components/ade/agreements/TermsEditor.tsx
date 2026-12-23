'use client';

/**
 * The **Terms** tab of an agreement — CAG-1.2 (#6976), the SLA Definition Editor.
 *
 * The clauses as cards in an accordion: each card's head is its heading and its one-line summary,
 * and opening it shows the metric, target, window, breach consequence, exclusions and what is
 * measured, with **Edit** and **Remove**. **Add clause** opens {@link TermDialog}. Cards are
 * reordered by dragging their handle — or, from the keyboard, by focusing the handle and pressing
 * Space, the arrow keys, then Space again.
 *
 * Every change is saved at once — `PATCH` with the whole list, in order, against the version the
 * page read — so a save over someone else's edit is refused (`412`) rather than overwriting it,
 * and the page offers to reload. Only a draft's terms can change: for any other status the cards
 * are read-only and the tab says so.
 */

import * as React from 'react';
import * as Accordion from '@radix-ui/react-accordion';
import {
  DndContext,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from '@dnd-kit/core';
import {
  SortableContext,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from '@dnd-kit/sortable';
import { CSS } from '@dnd-kit/utilities';
import { ChevronRight, GripVertical, Pencil, Plus, RefreshCw, Trash2 } from 'lucide-react';
import { Alert, Button, EmptyState } from '@/app/components/ui';
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from '@/app/components/ui/AlertDialog';
import {
  MAX_TERMS,
  moveTerm,
  summarizeTerm,
  termFacts,
  termHeading,
  type AgreementTerm,
} from '@lib/agreements';
import { saveAgreementTerms } from './agreementsApi';
import type { AgreementFrameApi } from './AgreementFrame';
import { TermDialog } from './TermDialog';

/** A clause with a key that stays put while it moves (terms need not carry an `id`). */
interface Item {
  key: string;
  term: AgreementTerm;
}

let nextKey = 0;

/**
 * Key each clause for the list.
 *
 * @param terms - The clauses.
 * @returns The keyed clauses.
 */
function keyed(terms: readonly AgreementTerm[]): Item[] {
  return terms.map((term) => ({ key: `term-${(nextKey += 1)}`, term }));
}

/** What the dialog is open for: a new clause, or the one at `index`. */
type Editing = { index: number | null } | null;

/**
 * One clause card.
 *
 * @param props - The keyed clause, its place, whether the list can change, and the card's actions.
 * @returns The accordion item.
 */
function TermCard({
  item,
  index,
  editable,
  busy,
  onEdit,
  onRemove,
}: {
  item: Item;
  index: number;
  editable: boolean;
  busy: boolean;
  onEdit: () => void;
  onRemove: () => void;
}) {
  const {
    attributes,
    listeners,
    setNodeRef,
    setActivatorNodeRef,
    transform,
    transition,
    isDragging,
  } = useSortable({
    id: item.key,
    disabled: !editable || busy,
  });
  const heading = termHeading(item.term);
  return (
    <Accordion.Item
      ref={setNodeRef}
      value={item.key}
      className="agr-card"
      data-dragging={isDragging ? 'true' : undefined}
      style={{ transform: CSS.Transform.toString(transform), transition }}
      data-testid={`agr-term-${index}`}
    >
      <Accordion.Header className="agr-card__head">
        {editable ? (
          <button
            type="button"
            ref={setActivatorNodeRef}
            className="agr-card__handle"
            aria-label={`Move ${heading}`}
            disabled={busy}
            title={busy ? 'Wait for the current change to finish' : undefined}
            {...attributes}
            {...listeners}
            data-testid={`agr-term-${index}-handle`}
          >
            <GripVertical aria-hidden />
          </button>
        ) : null}
        <Accordion.Trigger className="agr-card__trigger" data-testid={`agr-term-${index}-toggle`}>
          <ChevronRight className="agr-card__chevron" aria-hidden />
          <span className="agr-card__titles">
            <span className="agr-card__title">{heading}</span>
            <span className="agr-card__summary">{summarizeTerm(item.term)}</span>
          </span>
        </Accordion.Trigger>
      </Accordion.Header>
      <Accordion.Content className="agr-card__body">
        <dl className="agr-facts">
          {termFacts(item.term).map((fact) => (
            <div key={fact.label} className="agr-fact">
              <dt>{fact.label}</dt>
              <dd>{fact.value}</dd>
            </div>
          ))}
        </dl>
        {item.term.description ? (
          <p className="agr-card__description">{item.term.description}</p>
        ) : null}
        {editable ? (
          <div className="agr-card__actions">
            <Button
              size="sm"
              variant="soft"
              onClick={onEdit}
              disabled={busy}
              title={busy ? 'Wait for the current change to finish' : undefined}
              data-testid={`agr-term-${index}-edit`}
            >
              <Pencil aria-hidden />
              Edit
            </Button>
            <Button
              size="sm"
              variant="danger-soft"
              onClick={onRemove}
              disabled={busy}
              title={busy ? 'Wait for the current change to finish' : undefined}
              data-testid={`agr-term-${index}-remove`}
            >
              <Trash2 aria-hidden />
              Remove
            </Button>
          </div>
        ) : null}
      </Accordion.Content>
    </Accordion.Item>
  );
}

/**
 * The Terms tab.
 *
 * @param props - The agreement and the frame's `update`.
 * @returns The editor.
 */
export function TermsEditor({ agreement, update }: AgreementFrameApi) {
  const [items, setItems] = React.useState<Item[]>(() => keyed(agreement.terms));
  const [shownVersion, setShownVersion] = React.useState(agreement.version);
  const [open, setOpen] = React.useState<string[]>(() => (items[0] ? [items[0].key] : []));
  const [editing, setEditing] = React.useState<Editing>(null);
  const [removing, setRemoving] = React.useState<number | null>(null);
  const [busy, setBusy] = React.useState(false);
  const [problem, setProblem] = React.useState<{ message: string; stale: boolean } | null>(null);
  const [saved, setSaved] = React.useState<string | null>(null);
  const editable = agreement.status === 'draft';

  // A reload (after a 412) brings a newer version: show its clauses.
  React.useEffect(() => {
    if (agreement.version !== shownVersion) {
      const fresh = keyed(agreement.terms);
      setItems(fresh);
      setOpen(fresh[0] ? [fresh[0].key] : []);
      setShownVersion(agreement.version);
    }
  }, [agreement, shownVersion]);

  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 4 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  /**
   * Save a new list of clauses; the list is shown at once and put back if the save fails.
   *
   * @param next - The clauses in their new order.
   * @param done - What the status line says after it worked.
   * @returns Whether it was saved.
   */
  const commit = async (next: Item[], done: string): Promise<boolean> => {
    const before = items;
    setItems(next);
    setBusy(true);
    setProblem(null);
    setSaved(null);
    const answer = await saveAgreementTerms(
      agreement.id,
      next.map((item) => item.term),
      agreement.version,
    );
    setBusy(false);
    if (!answer.ok) {
      setItems(before);
      setProblem({
        message:
          answer.status === 412
            ? 'Someone else changed this agreement since you opened it. Reload to see their version, then make your change again.'
            : answer.message,
        stale: answer.status === 412 || answer.status === 409,
      });
      return false;
    }
    setShownVersion(answer.agreement.version);
    update(answer.agreement);
    setSaved(`${done} Saved as version ${answer.agreement.version}.`);
    return true;
  };

  const onDragEnd = (event: DragEndEvent) => {
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const from = items.findIndex((item) => item.key === active.id);
    const to = items.findIndex((item) => item.key === over.id);
    if (from < 0 || to < 0) return;
    void commit(moveTerm(items, from, to), `Moved “${termHeading(items[from].term)}”.`);
  };

  const onSaveTerm = async (term: AgreementTerm) => {
    if (!editing) return;
    let next: Item[];
    let key: string;
    if (editing.index === null) {
      key = `term-${(nextKey += 1)}`;
      next = [...items, { key, term }];
    } else {
      key = items[editing.index].key;
      next = items.map((item, index) => (index === editing.index ? { key, term } : item));
    }
    const ok = await commit(
      next,
      editing.index === null ? `Added “${termHeading(term)}”.` : `Saved “${termHeading(term)}”.`,
    );
    if (ok) {
      setEditing(null);
      setOpen((was) => (was.includes(key) ? was : [...was, key]));
    }
  };

  const onConfirmRemove = async () => {
    if (removing === null) return;
    const gone = items[removing];
    setRemoving(null);
    await commit(
      items.filter((_, index) => index !== removing),
      `Removed “${termHeading(gone.term)}”.`,
    );
  };

  const reload = () => {
    setProblem(null);
    update();
  };

  return (
    <section className="agr-terms" aria-labelledby="agr-terms-title">
      <div className="agr-terms__head">
        <div>
          <h2 id="agr-terms-title" className="agr-section-title">
            SLA terms
          </h2>
          <p className="agr-note">
            {editable
              ? 'Each clause is saved as soon as you change it. Drag a clause by its handle to reorder.'
              : 'Only a draft’s terms can be changed. This agreement’s terms are shown as agreed.'}
          </p>
        </div>
        {editable ? (
          <Button
            onClick={() => setEditing({ index: null })}
            disabled={busy || items.length >= MAX_TERMS}
            title={busy ? 'Wait for the current change to finish' : items.length >= MAX_TERMS ? `An agreement holds at most ${MAX_TERMS} clauses` : undefined}
            data-testid="agr-add-clause"
          >
            <Plus aria-hidden />
            Add clause
          </Button>
        ) : null}
      </div>

      {problem ? (
        <Alert variant="warn" data-testid="agr-terms-problem">
          <div className="agr-problem">
            <span>{problem.message}</span>
            {problem.stale ? (
              <Button size="sm" variant="soft" onClick={reload} data-testid="agr-terms-reload">
                <RefreshCw aria-hidden />
                Reload
              </Button>
            ) : null}
          </div>
        </Alert>
      ) : null}
      <p className="agr-note" role="status" data-testid="agr-terms-status">
        {busy ? 'Saving…' : (saved ?? '')}
      </p>

      {items.length === 0 ? (
        <EmptyState
          variant="compact"
          surface={false}
          title="No clauses yet"
          description={
            editable
              ? 'Add the service levels this agreement promises: uptime, latency, error rate, rate limits and data retention.'
              : 'This agreement has no SLA clauses.'
          }
          data-testid="agr-terms-empty"
        />
      ) : (
        <DndContext sensors={sensors} collisionDetection={closestCenter} onDragEnd={onDragEnd}>
          <SortableContext
            items={items.map((item) => item.key)}
            strategy={verticalListSortingStrategy}
          >
            <Accordion.Root
              type="multiple"
              value={open}
              onValueChange={setOpen}
              className="agr-cards"
              data-testid="agr-terms-list"
            >
              {items.map((item, index) => (
                <TermCard
                  key={item.key}
                  item={item}
                  index={index}
                  editable={editable}
                  busy={busy}
                  onEdit={() => setEditing({ index })}
                  onRemove={() => setRemoving(index)}
                />
              ))}
            </Accordion.Root>
          </SortableContext>
        </DndContext>
      )}

      <TermDialog
        open={editing !== null}
        onOpenChange={(next) => (next ? null : setEditing(null))}
        term={editing && editing.index !== null ? (items[editing.index]?.term ?? null) : null}
        onSave={(term) => void onSaveTerm(term)}
        busy={busy}
      />

      <AlertDialog
        open={removing !== null}
        onOpenChange={(next: boolean) => (next ? null : setRemoving(null))}
      >
        <AlertDialogContent data-testid="agr-remove-dialog">
          <AlertDialogHeader>
            <AlertDialogTitle>
              Remove “
              {removing !== null && items[removing] ? termHeading(items[removing].term) : ''}”?
            </AlertDialogTitle>
            <AlertDialogDescription>
              The clause leaves the draft. Earlier versions of the agreement keep it.
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              variant="danger"
              onClick={() => void onConfirmRemove()}
              data-testid="agr-remove-confirm"
            >
              Remove clause
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </section>
  );
}
