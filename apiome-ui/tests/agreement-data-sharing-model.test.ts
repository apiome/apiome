/**
 * The Data sharing tab's model — CAG-2.1 (#6981): new elements, the property tree's checkbox state,
 * the checks before a save, the unsaved-changes test, the handling line, the picker's groups, and
 * the BFF's pickers of the picker query and the save body.
 */

import {
  NO_HANDLING,
  NO_USAGE_LIMITS,
  canSave,
  checkElement,
  classAddress,
  classCheckState,
  elementFromSchema,
  groupShareable,
  handlingSummary,
  pickDataSharingSave,
  pickShareableQuery,
  sameDefinition,
  toElementBodies,
  toggleAllProperties,
  toggleProperty,
  type DataSharingElement,
  type ShareableSchema,
} from '../lib/agreement-data-sharing';
import { agreementTabHref } from '../lib/agreements';

const CS = 'c5000000-0000-4000-8000-000000000001';

const CUSTOMER: ShareableSchema = {
  class_schema_id: CS,
  project_slug: 'crm',
  project_name: 'CRM',
  version_label: '1.0.0',
  published: true,
  class_name: 'Customer',
  properties: [
    { name: 'id', type: 'string', required: true },
    { name: 'email', type: 'string', required: false },
    { name: 'spend', type: 'number', required: false },
  ],
};

const element = (overrides: Partial<DataSharingElement> = {}): DataSharingElement => ({
  ...elementFromSchema(CUSTOMER),
  ...overrides,
});

describe('elements', () => {
  it('starts a picked class with every property, read access and no handling requirement', () => {
    const fresh = elementFromSchema(CUSTOMER);
    expect(fresh.included_properties).toEqual(['id', 'email', 'spend']);
    expect(fresh.access_level).toBe('read');
    expect(fresh.handling_requirements).toEqual(NO_HANDLING);
    expect(classAddress(fresh)).toBe('crm · 1.0.0 · Customer');
  });

  it('reads the class checkbox as all, some or none', () => {
    expect(classCheckState(element())).toBe(true);
    expect(classCheckState(element({ included_properties: ['email'] }))).toBe('indeterminate');
    expect(classCheckState(element({ included_properties: [] }))).toBe(false);
  });

  it('toggles a property in the schema’s order and all of them at once', () => {
    const some = element({ included_properties: ['spend'] });
    expect(toggleProperty(some, 'id', true).included_properties).toEqual(['id', 'spend']);
    expect(toggleProperty(some, 'spend', false).included_properties).toEqual([]);
    expect(toggleAllProperties(some, true).included_properties).toEqual(['id', 'email', 'spend']);
    expect(toggleAllProperties(some, false).included_properties).toEqual([]);
  });

  it('keeps an included property the schema no longer declares until it is left out', () => {
    const stale = element({ included_properties: ['id', 'ssn'], unknown_properties: ['ssn'] });
    expect(toggleProperty(stale, 'email', true).included_properties).toEqual([
      'id',
      'email',
      'ssn',
    ]);
    expect(checkElement(stale).properties).toMatch(/no longer has ssn/);
    expect(checkElement(toggleProperty(stale, 'ssn', false))).toEqual({});
  });
});

describe('checks before a save', () => {
  it('needs a property, a live schema and a sensible retention limit', () => {
    expect(checkElement(element())).toEqual({});
    expect(checkElement(element({ included_properties: [] })).properties).toBe(
      'Include at least one property.',
    );
    expect(checkElement(element({ available: false, class_schema_id: null })).schema).toMatch(
      /deleted/,
    );
    for (const days of [0, 36501, 1.5, Number.NaN]) {
      const bad = element({ handling_requirements: { ...NO_HANDLING, retention_days: days } });
      expect(checkElement(bad).retention).toMatch(/1 to 36500/);
    }
    expect(canSave([element(), element({ included_properties: [] })])).toBe(false);
    expect(canSave([])).toBe(true);
  });

  it('compares definitions by what a save sends', () => {
    const one = [element()];
    expect(sameDefinition(one, [element({ properties: [] })])).toBe(true);
    expect(sameDefinition(one, [element({ access_level: 'write' })])).toBe(false);
    expect(toElementBodies(one)).toEqual([
      {
        class_schema_id: CS,
        included_properties: ['id', 'email', 'spend'],
        access_level: 'read',
        handling_requirements: NO_HANDLING,
        usage_limits: NO_USAGE_LIMITS,
      },
    ]);
  });

  it('says the handling requirements in words', () => {
    expect(handlingSummary(NO_HANDLING)).toBe('No handling requirements');
    expect(handlingSummary({ encryption_at_rest: true, no_export: true, retention_days: 1 })).toBe(
      'Encrypted at rest · No export · Kept 1 day',
    );
    expect(handlingSummary({ ...NO_HANDLING, retention_days: 90 })).toBe('Kept 90 days');
  });
});

describe('the picker', () => {
  it('groups rows by project version in REST’s order', () => {
    const order = { ...CUSTOMER, class_schema_id: 'x', class_name: 'Order' };
    const next = { ...CUSTOMER, class_schema_id: 'y', version_label: '2.0.0', published: false };
    const groups = groupShareable([CUSTOMER, order, next]);
    expect(groups.map((group) => [group.key, group.schemas.length, group.published])).toEqual([
      ['crm@1.0.0', 2, true],
      ['crm@2.0.0', 1, false],
    ]);
  });

  it('links the tab', () => {
    expect(agreementTabHref('a1', 'data-sharing')).toBe(
      '/ade/dashboard/agreements/a1/data-sharing',
    );
  });
});

describe('BFF pickers', () => {
  it('keeps the picker’s query and refuses anything else', () => {
    expect(pickShareableQuery(new URLSearchParams('q=%20cust%20&project=crm&limit=200'))).toEqual({
      ok: true,
      query: 'q=cust&project=crm&limit=200',
    });
    expect(pickShareableQuery(new URLSearchParams('q='))).toEqual({ ok: true, query: '' });
    expect(pickShareableQuery(new URLSearchParams('tenant=x')).ok).toBe(false);
    expect(pickShareableQuery(new URLSearchParams('limit=0')).ok).toBe(false);
    expect(pickShareableQuery(new URLSearchParams('cursor=')).ok).toBe(false);
    expect(pickShareableQuery(new URLSearchParams(`q=${'x'.repeat(201)}`)).ok).toBe(false);
  });

  it('reads a save body and fills the handling requirements', () => {
    const picked = pickDataSharingSave({
      elements: [
        { class_schema_id: CS, included_properties: ['id'], access_level: 'aggregate_only' },
      ],
      version: 3,
    });
    expect(picked).toEqual({
      ok: true,
      version: 3,
      elements: [
        {
          class_schema_id: CS,
          included_properties: ['id'],
          access_level: 'aggregate_only',
          handling_requirements: NO_HANDLING,
          usage_limits: NO_USAGE_LIMITS,
        },
      ],
    });
    expect(pickDataSharingSave({ elements: [] })).toEqual({
      ok: true,
      elements: [],
      version: null,
    });
  });

  it.each([
    [null, 'Send a JSON object.'],
    [{ elements: [], tenant: 'x' }, 'tenant is not a field of a data-sharing save.'],
    [{ elements: 'x' }, 'elements must be a list.'],
    [{ elements: [1] }, 'Each element must be an object.'],
    [{ elements: [{ class_schema_id: 'nope' }] }, 'class_schema_id must be a class schema id.'],
    [
      { elements: [{ class_schema_id: CS, included_properties: [] }] },
      'included_properties must be a list of property names.',
    ],
    [
      { elements: [{ class_schema_id: CS, included_properties: ['id'], access_level: 'admin' }] },
      'access_level is read, write or aggregate_only.',
    ],
    [
      {
        elements: [
          {
            class_schema_id: CS,
            included_properties: ['id'],
            access_level: 'read',
            handling_requirements: [],
          },
        ],
      },
      'handling_requirements must be an object.',
    ],
    [{ elements: [], version: 0 }, 'version must be a positive whole number.'],
  ])('refuses %j', (body, error) => {
    expect(pickDataSharingSave(body)).toEqual({ ok: false, error });
  });

  it('caps the elements', () => {
    const many = Array.from({ length: 51 }, () => ({}));
    expect(pickDataSharingSave({ elements: many }).ok).toBe(false);
  });
});
