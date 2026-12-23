'use client';

/**
 * The **Data sharing** tab of an agreement — CAG-2.1 (#6981), Schema-Based Data Sharing.
 *
 * The schema classes the agreement shares, one card each: the class's address, a tree of its
 * properties with a checkbox per property (and one for the whole class), the **Access** the
 * receiving party gets (Read, Write, Aggregate only) and the **Handling requirements** (encrypted at
 * rest, no export, a retention limit in days) and the daily **Usage limits** (reads, writes and
 * exports a day — CAG-2.4, #6984; the **Usage** tab measures the access log against them). **Add
 * schema** opens {@link SchemaPickerDialog}.
 *
 * Changes stay on the page until **Save data sharing**: each save writes the agreement's next
 * version, so ticking boxes one by one does not make a version per tick. The save goes against
 * the version the page read, so a save over someone else's edit is refused (`412`) and the tab
 * offers to reload. Only a draft's data sharing can change; otherwise the cards are read-only.
 * **Export spec** downloads the machine-readable spec (JSON) for automated enforcement.
 */

import * as React from 'react';
import { Download, Plus, RefreshCw, RotateCcw, Save, Trash2 } from 'lucide-react';
import {
  Alert,
  Badge,
  Button,
  Checkbox,
  EmptyState,
  FormField,
  Input,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/app/components/ui';
import {
  ACCESS_LEVELS,
  ACCESS_LEVEL_IDS,
  MAX_ELEMENTS,
  NO_USAGE_LIMITS,
  USAGE_LIMIT_FIELDS,
  canSave,
  checkElement,
  classAddress,
  classCheckState,
  elementFromSchema,
  handlingSummary,
  sameDefinition,
  sharingEndedNotice,
  toElementBodies,
  toggleAllProperties,
  toggleProperty,
  usageLimitsSummary,
  type AccessLevel,
  type DataSharingDefinition,
  type DataSharingElement,
  type HandlingRequirements,
  type ShareableSchema,
  type UsageLimits,
} from '@lib/agreement-data-sharing';
import type { AgreementFrameApi } from './AgreementFrame';
import { dataSharingSpecUrl, fetchDataSharing, saveDataSharingDefinition } from './agreementsApi';
import { SchemaPickerDialog } from './SchemaPickerDialog';

/**
 * One shared class: its property tree, access level and handling requirements.
 *
 * @param props - The element, its place, whether it can change, and the change / remove handlers.
 * @returns The card.
 */
function ElementCard({
  element,
  index,
  editable,
  onChange,
  onRemove,
}: {
  element: DataSharingElement;
  index: number;
  editable: boolean;
  onChange: (next: DataSharingElement) => void;
  onRemove: () => void;
}) {
  const problems = checkElement(element);
  const id = `agr-ds-${index}`;
  const handling = element.handling_requirements;
  const setHandling = (patch: Partial<HandlingRequirements>) =>
    onChange({ ...element, handling_requirements: { ...handling, ...patch } });
  const limits = element.usage_limits ?? NO_USAGE_LIMITS;
  const setLimit = (key: keyof UsageLimits, text: string) =>
    onChange({
      ...element,
      usage_limits: { ...limits, [key]: text.trim() === '' ? null : Number(text) },
    });
  const missing = element.included_properties.filter(
    (name) => !element.properties.some((property) => property.name === name),
  );

  return (
    <li className="agr-card agr-ds-card" data-testid={`agr-ds-element-${element.class_name}`}>
      <div className="agr-ds-card__head">
        <div className="agr-card__titles">
          <span className="agr-card__title">{element.class_name}</span>
          <span className="agr-card__summary">
            {classAddress(element)} · {ACCESS_LEVELS[element.access_level].label} ·{' '}
            {handlingSummary(handling)} · {usageLimitsSummary(limits)}
          </span>
        </div>
        <div className="agr-ds-card__badges">
          {element.available ? null : (
            <Badge variant="warn" data-testid="agr-ds-unavailable">
              Schema unavailable
            </Badge>
          )}
          {element.suspended ? (
            <Badge
              status="revoked"
              dot
              title="Consent was revoked: sharing of this class is suspended until consent is recorded again"
              data-testid="agr-ds-suspended"
            >
              Sharing suspended
            </Badge>
          ) : null}
          {editable ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={onRemove}
              aria-label={`Remove ${element.class_name}`}
              data-testid="agr-ds-remove"
            >
              <Trash2 aria-hidden />
              Remove
            </Button>
          ) : null}
        </div>
      </div>

      <div className="agr-ds-card__body">
        <fieldset className="agr-fieldset" data-testid="agr-ds-properties">
          <legend className="agr-legend">Properties</legend>
          {element.properties.length ? (
            <label className="agr-check">
              <Checkbox
                checked={classCheckState(element)}
                disabled={!editable}
                onCheckedChange={(checked) =>
                  onChange(toggleAllProperties(element, checked === true))
                }
                data-testid="agr-ds-all"
              />
              All properties of {element.class_name}
            </label>
          ) : null}
          <ul className="agr-ds-tree">
            {element.properties.map((property) => (
              <li key={property.name}>
                <label className="agr-check">
                  <Checkbox
                    checked={element.included_properties.includes(property.name)}
                    disabled={!editable}
                    onCheckedChange={(checked) =>
                      onChange(toggleProperty(element, property.name, checked === true))
                    }
                    data-testid={`agr-ds-prop-${property.name}`}
                  />
                  <span className="agr-ds-tree__name">{property.name}</span>
                  <span className="agr-ds-tree__type">{property.type}</span>
                  {property.required ? <span className="agr-ds-tree__type">required</span> : null}
                </label>
              </li>
            ))}
            {missing.map((name) => (
              <li key={`missing-${name}`}>
                <label className="agr-check">
                  <Checkbox
                    checked
                    disabled={!editable}
                    onCheckedChange={() => onChange(toggleProperty(element, name, false))}
                    data-testid={`agr-ds-prop-${name}`}
                  />
                  <span className="agr-ds-tree__name">{name}</span>
                  <span className="agr-ds-tree__type">not in the schema</span>
                </label>
              </li>
            ))}
          </ul>
          {problems.properties || problems.schema ? (
            <p className="agr-error" data-testid="agr-ds-problem">
              {problems.schema ?? problems.properties}
            </p>
          ) : null}
        </fieldset>

        <div className="agr-ds-card__side">
          <FormField
            label="Access"
            htmlFor={`${id}-access`}
            helperText={ACCESS_LEVELS[element.access_level].hint}
          >
            <Select
              value={element.access_level}
              onValueChange={(value) =>
                onChange({ ...element, access_level: value as AccessLevel })
              }
              disabled={!editable}
            >
              <SelectTrigger id={`${id}-access`} data-testid="agr-ds-access">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {ACCESS_LEVEL_IDS.map((level) => (
                  <SelectItem key={level} value={level}>
                    {ACCESS_LEVELS[level].label}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </FormField>

          <fieldset className="agr-fieldset">
            <legend className="agr-legend">Handling requirements</legend>
            <label className="agr-check">
              <Checkbox
                checked={handling.encryption_at_rest}
                disabled={!editable}
                onCheckedChange={(checked) => setHandling({ encryption_at_rest: checked === true })}
                data-testid="agr-ds-encryption"
              />
              Encrypted at rest
            </label>
            <label className="agr-check">
              <Checkbox
                checked={handling.no_export}
                disabled={!editable}
                onCheckedChange={(checked) => setHandling({ no_export: checked === true })}
                data-testid="agr-ds-no-export"
              />
              No export
            </label>
            <label className="agr-check">
              <Checkbox
                checked={handling.retention_days !== null}
                disabled={!editable}
                onCheckedChange={(checked) =>
                  setHandling({ retention_days: checked === true ? 90 : null })
                }
                data-testid="agr-ds-retention-on"
              />
              Retention limit
            </label>
            {handling.retention_days !== null ? (
              <FormField
                label="Keep for (days)"
                htmlFor={`${id}-retention`}
                error={problems.retention}
              >
                <Input
                  id={`${id}-retention`}
                  type="number"
                  min={1}
                  step={1}
                  inputMode="numeric"
                  value={
                    Number.isNaN(handling.retention_days) ? '' : String(handling.retention_days)
                  }
                  disabled={!editable}
                  onChange={(event) =>
                    setHandling({ retention_days: Number.parseInt(event.target.value, 10) })
                  }
                  data-testid="agr-ds-retention"
                />
              </FormField>
            ) : null}
          </fieldset>

          <fieldset className="agr-fieldset" data-testid="agr-ds-limits">
            <legend className="agr-legend">Usage limits</legend>
            <p className="agr-note">Leave a limit empty for none.</p>
            <div className="agr-ds-limits">
              {USAGE_LIMIT_FIELDS.map(({ key, label }) => {
                const value = limits[key];
                return (
                  <FormField key={key} label={label} htmlFor={`${id}-${key}`}>
                    <Input
                      id={`${id}-${key}`}
                      type="number"
                      min={1}
                      step={1}
                      inputMode="numeric"
                      placeholder="No limit"
                      value={value === null || Number.isNaN(value) ? '' : String(value)}
                      disabled={!editable}
                      onChange={(event) => setLimit(key, event.target.value)}
                      data-testid={`agr-ds-limit-${key}`}
                    />
                  </FormField>
                );
              })}
            </div>
            {problems.limits ? (
              <p className="agr-error" role="alert" data-testid="agr-ds-limits-error">
                {problems.limits}
              </p>
            ) : null}
          </fieldset>
        </div>
      </div>
    </li>
  );
}

/**
 * The tab.
 *
 * @param props - The agreement and the frame's `update` (from {@link AgreementFrameApi}).
 * @returns The data-sharing editor.
 */
export function DataSharingEditor({ agreement, update }: AgreementFrameApi) {
  const [definition, setDefinition] = React.useState<DataSharingDefinition | null>(null);
  const [elements, setElements] = React.useState<DataSharingElement[]>([]);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [picking, setPicking] = React.useState(false);
  const [busy, setBusy] = React.useState(false);
  const [problem, setProblem] = React.useState<{ message: string; stale: boolean } | null>(null);
  const [saved, setSaved] = React.useState<string | null>(null);

  const load = React.useCallback(async () => {
    setFailure(null);
    const answer = await fetchDataSharing(agreement.id);
    if (answer.ok) {
      setDefinition(answer.definition);
      setElements(answer.definition.elements);
    } else {
      setFailure(answer.message);
    }
  }, [agreement.id]);

  // First read, and a reread whenever the agreement moved to a version this page has not seen.
  React.useEffect(() => {
    if (!definition || definition.version !== agreement.version) void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `definition` is read, not watched
  }, [agreement.version, load]);

  if (failure) {
    return (
      <EmptyState
        variant="compact"
        surface={false}
        tone="danger"
        title="The data sharing could not be read"
        description={failure}
        action={
          <Button variant="soft" onClick={() => void load()}>
            <RefreshCw aria-hidden />
            Try again
          </Button>
        }
      />
    );
  }
  if (!definition) {
    return (
      <p className="agr-note" data-testid="agr-ds-loading">
        Reading the data sharing…
      </p>
    );
  }

  const editable = definition.editable && agreement.status === 'draft';
  const endedNotice = sharingEndedNotice(definition);
  const dirty = !sameDefinition(elements, definition.elements);
  const taken = elements.flatMap((element) =>
    element.class_schema_id ? [element.class_schema_id] : [],
  );

  const change = (index: number, next: DataSharingElement) => {
    setSaved(null);
    setElements((was) => was.map((element, at) => (at === index ? next : element)));
  };

  const onPick = (schema: ShareableSchema) => {
    setPicking(false);
    setSaved(null);
    setElements((was) => [...was, elementFromSchema(schema)]);
  };

  const onSave = async () => {
    setBusy(true);
    setProblem(null);
    setSaved(null);
    const answer = await saveDataSharingDefinition(
      agreement.id,
      toElementBodies(elements),
      definition.version,
    );
    setBusy(false);
    if (!answer.ok) {
      setProblem({
        message:
          answer.status === 412
            ? 'Someone else changed this agreement since you opened it. Reload to see their version, then make your change again.'
            : answer.message,
        stale: answer.status === 412 || answer.status === 409,
      });
      return;
    }
    setDefinition(answer.definition);
    setElements(answer.definition.elements);
    setSaved(
      answer.definition.changed === false
        ? 'Nothing changed.'
        : `Saved as version ${answer.definition.version}.`,
    );
    update();
  };

  const reload = () => {
    setProblem(null);
    update();
    void load();
  };

  return (
    <section className="agr-terms" aria-labelledby="agr-ds-title">
      <div className="agr-terms__head">
        <div>
          <h2 id="agr-ds-title" className="agr-section-title">
            Shared schemas
          </h2>
          <p className="agr-note">
            {editable
              ? 'Pick the schema classes this agreement shares, the properties included, the access and how the data is handled. Saving writes a new version.'
              : 'Only a draft’s data sharing can be changed. This agreement’s data sharing is shown as agreed.'}
          </p>
        </div>
        <div className="agr-ds-actions">
          <Button variant="outline" asChild data-testid="agr-ds-export">
            <a href={dataSharingSpecUrl(agreement.id)} download>
              <Download aria-hidden />
              Export spec
            </a>
          </Button>
          {editable ? (
            <Button
              variant="outline"
              onClick={() => setPicking(true)}
              disabled={busy || elements.length >= MAX_ELEMENTS}
              title={busy ? 'Wait for the current change to finish' : elements.length >= MAX_ELEMENTS ? `An agreement shares at most ${MAX_ELEMENTS} schemas` : undefined}
              data-testid="agr-ds-add"
            >
              <Plus aria-hidden />
              Add schema
            </Button>
          ) : null}
        </div>
      </div>

      {endedNotice ? (
        <Alert variant="info" data-testid="agr-ds-disabled">
          {endedNotice}
        </Alert>
      ) : null}

      {problem ? (
        <Alert variant="warn" data-testid="agr-ds-save-problem">
          <div className="agr-problem">
            <span>{problem.message}</span>
            {problem.stale ? (
              <Button size="sm" variant="soft" onClick={reload} data-testid="agr-ds-reload">
                <RefreshCw aria-hidden />
                Reload
              </Button>
            ) : null}
          </div>
        </Alert>
      ) : null}

      {elements.length === 0 ? (
        <EmptyState
          variant="compact"
          surface={false}
          title="No schemas shared yet"
          description={
            editable
              ? 'Add the schema classes this agreement shares. Only classes of published or frozen project versions can be shared.'
              : 'This agreement shares no schema.'
          }
          data-testid="agr-ds-empty"
        />
      ) : (
        <ul className="agr-cards" data-testid="agr-ds-list">
          {elements.map((element, index) => (
            <ElementCard
              key={element.class_schema_id ?? `${classAddress(element)}-${index}`}
              element={element}
              index={index}
              editable={editable && !busy}
              onChange={(next) => change(index, next)}
              onRemove={() => {
                setSaved(null);
                setElements((was) => was.filter((_, at) => at !== index));
              }}
            />
          ))}
        </ul>
      )}

      {editable ? (
        <div className="agr-ds-footer">
          <p className="agr-note" role="status" data-testid="agr-ds-status">
            {busy ? 'Saving…' : (saved ?? (dirty ? 'You have unsaved changes.' : ''))}
          </p>
          <div className="agr-ds-actions">
            <Button
              variant="ghost"
              onClick={() => setElements(definition.elements)}
              disabled={busy || !dirty}
              title={busy ? 'Wait for the current change to finish' : !dirty ? 'There are no changes to discard' : undefined}
              data-testid="agr-ds-discard"
            >
              <RotateCcw aria-hidden />
              Discard changes
            </Button>
            <Button
              onClick={() => void onSave()}
              disabled={busy || !dirty || !canSave(elements)}
              title={
                busy
                  ? 'Wait for the current change to finish'
                  : !dirty
                    ? 'There are no changes to save'
                    : !canSave(elements)
                      ? 'Fix the highlighted schemas first'
                      : undefined
              }
              data-testid="agr-ds-save"
            >
              <Save aria-hidden />
              Save data sharing
            </Button>
          </div>
        </div>
      ) : null}

      <SchemaPickerDialog open={picking} onOpenChange={setPicking} taken={taken} onPick={onPick} />
    </section>
  );
}
