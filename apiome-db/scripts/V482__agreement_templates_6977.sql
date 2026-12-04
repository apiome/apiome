-- Agreement templates — CAG-1.3 (#6977), the Contract Template Library.
--
-- A template is a ready-made agreement: a title, parties, SLA terms and legal boilerplate, with
-- placeholder variables (`{{provider_name}}`) that are filled when a draft agreement is created from
-- it. The Contracts roadmap calls these "contract templates"; the area is named *agreements* (SCT owns
-- `contract`), so the table is `agreement_template`.
--
--   agreement.legal_text          — new: the agreement's legal text (boilerplate clauses in words),
--                                   which a draft made from a template starts with. Optional.
--   agreement_version.legal_text  — new: the same, in each write-once snapshot.
--   agreement_template            — new: the library. A built-in template has no tenant and is seen
--                                   by every workspace; a custom template ("Save as template") belongs
--                                   to one tenant and is seen only by it.
--
-- Rules kept by the database:
--
--   1. **Built-in ⇔ no tenant.** `builtin` is true exactly when `tenant_id` is NULL. Built-ins are
--      written by migrations only; apiome-rest creates custom templates with the caller's tenant and
--      never edits a built-in.
--   2. **Names are unique within their scope**, case-insensitively: among the built-ins, and among
--      one tenant's custom templates.
--   3. **Shapes**: `parties_template` and `terms_template` are arrays, `placeholders` is an array,
--      the category is one of the vocabulary below, sizes are bounded. The parties' roles, the term
--      types and the placeholder names are checked by apiome-rest's `app.agreement_template_model`.
--
-- Categories: api, data_sharing, data_processing, internal, partner, other.
--
-- The five built-ins below are upserted by a fixed id, so re-running this script refreshes them.
--
-- Online: two nullable columns (no rewrite) and one new table with five rows.
--
-- Rollback notes (custom templates are lost):
--   DROP TABLE IF EXISTS apiome.agreement_template;
--   ALTER TABLE apiome.agreement_version DROP COLUMN IF EXISTS legal_text;
--   ALTER TABLE apiome.agreement DROP COLUMN IF EXISTS legal_text;

SET search_path TO apiome, public;

-- ---------------------------------------------------------------------------------------------------
-- 1. The agreement's legal text
-- ---------------------------------------------------------------------------------------------------
ALTER TABLE agreement ADD COLUMN IF NOT EXISTS legal_text TEXT;
ALTER TABLE agreement DROP CONSTRAINT IF EXISTS agreement_legal_text_check;
ALTER TABLE agreement ADD CONSTRAINT agreement_legal_text_check
    CHECK (legal_text IS NULL OR length(legal_text) <= 100000);
COMMENT ON COLUMN agreement.legal_text IS
    'The agreement''s legal text in words (paragraphs separated by blank lines); optional (CAG-1.3, #6977)';

ALTER TABLE agreement_version ADD COLUMN IF NOT EXISTS legal_text TEXT;
COMMENT ON COLUMN agreement_version.legal_text IS
    'The legal text at this version (CAG-1.3, #6977); NULL for versions written before it or without one';

-- ---------------------------------------------------------------------------------------------------
-- 2. agreement_template — the library
-- ---------------------------------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS agreement_template (
    id UUID PRIMARY KEY DEFAULT uuid_generate_v4(),
    -- Rule 1. NULL for a built-in.
    tenant_id UUID REFERENCES tenants(id) ON DELETE CASCADE,
    builtin BOOLEAN NOT NULL DEFAULT false,
    CONSTRAINT agreement_template_builtin_check CHECK (builtin = (tenant_id IS NULL)),

    name TEXT NOT NULL
        CONSTRAINT agreement_template_name_check CHECK (btrim(name) <> '' AND length(name) <= 120),
    category TEXT NOT NULL DEFAULT 'other'
        CONSTRAINT agreement_template_category_check
            CHECK (category IN ('api', 'data_sharing', 'data_processing', 'internal', 'partner', 'other')),
    -- What the template is for, shown on its card.
    summary TEXT
        CONSTRAINT agreement_template_summary_check CHECK (summary IS NULL OR length(summary) <= 1000),

    -- The agreement a draft starts with; text may hold {{placeholders}}.
    title_template TEXT NOT NULL
        CONSTRAINT agreement_template_title_check CHECK (btrim(title_template) <> '' AND length(title_template) <= 200),
    description_template TEXT
        CONSTRAINT agreement_template_description_check
            CHECK (description_template IS NULL OR length(description_template) <= 4000),
    parties_template JSONB NOT NULL
        CONSTRAINT agreement_template_parties_check
            CHECK (jsonb_typeof(parties_template) = 'array' AND jsonb_array_length(parties_template) BETWEEN 2 AND 50),
    terms_template JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT agreement_template_terms_check
            CHECK (jsonb_typeof(terms_template) = 'array' AND jsonb_array_length(terms_template) <= 200),
    legal_text TEXT
        CONSTRAINT agreement_template_legal_text_check CHECK (legal_text IS NULL OR length(legal_text) <= 100000),
    -- An array of {name, label, description?, default?}: the variables the text uses.
    placeholders JSONB NOT NULL DEFAULT '[]'::jsonb
        CONSTRAINT agreement_template_placeholders_check
            CHECK (jsonb_typeof(placeholders) = 'array' AND jsonb_array_length(placeholders) <= 50),

    -- The agreement a custom template was saved from (no key: the agreement may be deleted later).
    source_agreement_id UUID,

    created_by UUID REFERENCES users(id) ON DELETE SET NULL,
    created_by_label TEXT,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TIMESTAMP WITH TIME ZONE NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- Rule 2.
CREATE UNIQUE INDEX IF NOT EXISTS uq_agreement_template_builtin_name
    ON agreement_template (lower(name)) WHERE tenant_id IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_agreement_template_tenant_name
    ON agreement_template (tenant_id, lower(name)) WHERE tenant_id IS NOT NULL;
-- The referential check of the user key.
CREATE INDEX IF NOT EXISTS idx_agreement_template_created_by
    ON agreement_template (created_by) WHERE created_by IS NOT NULL;

COMMENT ON TABLE agreement_template IS
    'Agreement templates: built-ins (no tenant, every workspace) and a tenant''s custom ones (CAG-1.3, #6977)';
COMMENT ON COLUMN agreement_template.category IS 'api | data_sharing | data_processing | internal | partner | other';
COMMENT ON COLUMN agreement_template.terms_template IS 'Array of agreement terms (the CAG-1.2 Term shape); text fields may hold {{placeholders}}';
COMMENT ON COLUMN agreement_template.placeholders IS 'Array of {name, label, description?, default?}; a placeholder without a default must be filled';

-- ---------------------------------------------------------------------------------------------------
-- 3. The built-in templates
-- ---------------------------------------------------------------------------------------------------
INSERT INTO agreement_template
    (id, tenant_id, builtin, name, category, summary, title_template, description_template,
     parties_template, terms_template, legal_text, placeholders)
VALUES
-- 3.1 Standard API Agreement
(
    'c4a90000-0000-4000-8000-000000000001', NULL, true,
    'Standard API Agreement', 'api',
    'A provider offers an API to a consumer: availability with service credits, response time, server errors and a request rate limit.',
    '{{provider_name}} ↔ {{consumer_name}} API Agreement',
    'Access to {{api_name}}, provided by {{provider_name}} to {{consumer_name}}.',
    $json$[
      {"name": "{{provider_name}}", "role": "provider"},
      {"name": "{{consumer_name}}", "role": "consumer"}
    ]$json$::jsonb,
    $json$[
      {"id": "uptime", "type": "uptime", "title": "Uptime Guarantee", "metric": "uptime_percent", "target": 99.9,
       "window": "monthly", "breach_consequence": {"type": "credit", "credit_percent": 10},
       "exclusions": "Scheduled maintenance announced by {{provider_name}} at least 48 hours ahead"},
      {"id": "latency", "type": "latency", "title": "Response Latency", "metric": "p95", "target": 300,
       "window": "rolling_24h", "breach_consequence": {"type": "notification"}},
      {"id": "errors", "type": "error_rate", "title": "Server Errors", "metric": "server_error_percent", "target": 0.5,
       "window": "monthly", "breach_consequence": {"type": "notification"}},
      {"id": "rate-limit", "type": "rate_limit", "title": "Rate Limit", "metric": "requests_per_minute", "target": 600,
       "window": "rolling_24h", "breach_consequence": {"type": "notification"},
       "scope": "All requests made with {{consumer_name}}'s credentials"}
    ]$json$::jsonb,
    $txt$1. Scope. {{provider_name}} ("Provider") makes {{api_name}} available to {{consumer_name}} ("Consumer") on the terms of this agreement and the service levels set out in it.

2. Access. Consumer accesses the API only with the credentials Provider issues to it, keeps those credentials confidential, and stays within the rate limit. Provider may suspend access that endangers the service, and tells Consumer promptly when it does.

3. Service levels. Provider measures each service level over the window stated for it. When a service level carrying a service credit is missed, Consumer's sole remedy is the credit, applied to the fees of the following period.

4. Changes. Provider announces a breaking change to the API at least 90 days before it takes effect, and keeps the previous version available during that time.

5. Term and termination. This agreement runs from its effective date until terminated. Either party may terminate it with 30 days' written notice, or at once when the other party materially breaches it and does not cure the breach within 30 days of notice.

6. Limitation of liability. Except for breaches of confidentiality, neither party is liable for indirect or consequential damages arising from this agreement.

7. Governing law. This agreement is governed by {{governing_law}}.$txt$,
    $json$[
      {"name": "provider_name", "label": "Provider name", "description": "The organization offering the API."},
      {"name": "consumer_name", "label": "Consumer name", "description": "The organization using the API."},
      {"name": "api_name", "label": "API name", "default": "the API"},
      {"name": "governing_law", "label": "Governing law", "default": "the laws of the Provider's principal place of business"}
    ]$json$::jsonb
),
-- 3.2 Data Sharing Agreement
(
    'c4a90000-0000-4000-8000-000000000002', NULL, true,
    'Data Sharing Agreement', 'data_sharing',
    'One organization shares data with another for a stated purpose: retention limits, deletion on termination and availability of the feed.',
    '{{provider_name}} ↔ {{consumer_name}} Data Sharing Agreement',
    '{{provider_name}} shares {{data_description}} with {{consumer_name}} for {{purpose}}.',
    $json$[
      {"name": "{{provider_name}}", "role": "provider"},
      {"name": "{{consumer_name}}", "role": "consumer"}
    ]$json$::jsonb,
    $json$[
      {"id": "retention", "type": "data_retention", "title": "Data Retention", "metric": "retention_days", "target": 90,
       "window": "monthly", "breach_consequence": {"type": "termination"}, "delete_on_termination": true,
       "scope": "{{data_description}}, and every copy {{consumer_name}} makes of it"},
      {"id": "uptime", "type": "uptime", "title": "Feed Availability", "metric": "uptime_percent", "target": 99.5,
       "window": "monthly", "breach_consequence": {"type": "notification"}},
      {"id": "latency", "type": "latency", "title": "Response Latency", "metric": "p95", "target": 500,
       "window": "rolling_24h", "breach_consequence": {"type": "notification"}}
    ]$json$::jsonb,
    $txt$1. Shared data. {{provider_name}} ("Provider") makes {{data_description}} (the "Shared Data") available to {{consumer_name}} ("Recipient") through the API.

2. Permitted purpose. Recipient uses the Shared Data only for {{purpose}}. Any other use, including combining the Shared Data with other data to identify individuals, needs Provider's prior written consent.

3. Onward sharing. Recipient does not disclose, sell or transfer the Shared Data to any third party, except to its own processors bound by terms at least as protective as these.

4. Security. Recipient protects the Shared Data with appropriate technical and organizational measures, and tells Provider without undue delay of any unauthorized access to it.

5. Retention and deletion. Recipient keeps the Shared Data no longer than the retention period in the service levels, and deletes it, with every copy, when this agreement ends. On request, Recipient confirms the deletion in writing.

6. Audit. Provider may, with 30 days' notice and no more than once a year, verify Recipient's compliance with this agreement.

7. Term and termination. This agreement runs from its effective date until terminated. Either party may terminate it with 30 days' written notice; Provider may terminate it at once if the Shared Data is used outside the permitted purpose.$txt$,
    $json$[
      {"name": "provider_name", "label": "Data provider", "description": "The organization sharing the data."},
      {"name": "consumer_name", "label": "Data recipient", "description": "The organization receiving the data."},
      {"name": "data_description", "label": "Data shared", "default": "the data made available through the API"},
      {"name": "purpose", "label": "Permitted purpose", "description": "What the recipient may use the data for, e.g. fraud detection."}
    ]$json$::jsonb
),
-- 3.3 Data Processing Agreement (DPA)
(
    'c4a90000-0000-4000-8000-000000000003', NULL, true,
    'Data Processing Agreement (DPA)', 'data_processing',
    'A processor handles personal data on behalf of a controller: instructions, confidentiality, sub-processors, breach notice and deletion.',
    'Data Processing Agreement — {{provider_name}} for {{consumer_name}}',
    '{{provider_name}} processes personal data on behalf of {{consumer_name}} for {{processing_purpose}}.',
    $json$[
      {"name": "{{provider_name}}", "role": "provider", "metadata": {"capacity": "processor"}},
      {"name": "{{consumer_name}}", "role": "consumer", "metadata": {"capacity": "controller"}}
    ]$json$::jsonb,
    $json$[
      {"id": "retention", "type": "data_retention", "title": "Personal Data Retention", "metric": "retention_days", "target": 30,
       "window": "monthly", "breach_consequence": {"type": "termination"}, "delete_on_termination": true,
       "scope": "Personal data processed on behalf of {{consumer_name}}, including backups"},
      {"id": "uptime", "type": "uptime", "title": "Service Availability", "metric": "uptime_percent", "target": 99.9,
       "window": "monthly", "breach_consequence": {"type": "credit", "credit_percent": 5}}
    ]$json$::jsonb,
    $txt$1. Roles. {{consumer_name}} is the controller and {{provider_name}} is the processor of the personal data processed under this agreement. The processing is for {{processing_purpose}}.

2. Instructions. The processor processes personal data only on the controller's documented instructions, including for transfers outside the jurisdiction in which it was collected, unless the law requires otherwise; it then tells the controller before processing, unless that law forbids it.

3. Confidentiality. The processor ensures that every person it authorizes to process the personal data is bound by confidentiality.

4. Security. The processor implements appropriate technical and organizational measures to protect the personal data, taking into account the state of the art, the cost of implementation and the risks to the people concerned.

5. Sub-processors. The processor engages another processor only with the controller's prior written authorization, and binds it by the same data protection obligations as this agreement.

6. Assistance. The processor assists the controller in responding to requests from data subjects exercising their rights, and with security, breach notification and impact assessments.

7. Personal data breaches. The processor notifies the controller without undue delay, and no later than {{breach_notice_hours}} hours, after becoming aware of a personal data breach.

8. Deletion. When the services end, the processor deletes or returns all personal data, as the controller chooses, and deletes existing copies unless the law requires keeping them.

9. Audits. The processor makes available all information needed to demonstrate compliance with this agreement, and allows for and contributes to audits by the controller or an auditor it mandates.$txt$,
    $json$[
      {"name": "provider_name", "label": "Processor", "description": "The organization processing personal data."},
      {"name": "consumer_name", "label": "Controller", "description": "The organization the data is processed for."},
      {"name": "processing_purpose", "label": "Purpose of processing", "description": "e.g. hosting and support of the customer portal"},
      {"name": "breach_notice_hours", "label": "Breach notice (hours)", "default": "72"}
    ]$json$::jsonb
),
-- 3.4 Internal Service Level Agreement
(
    'c4a90000-0000-4000-8000-000000000004', NULL, true,
    'Internal Service Level Agreement', 'internal',
    'Between two teams of the same organization: availability, tail latency and error budget, with escalation instead of credits.',
    '{{service_name}} — Internal SLA ({{provider_name}} → {{consumer_name}})',
    'The service levels {{provider_name}} commits to for {{service_name}}, as used by {{consumer_name}}.',
    $json$[
      {"name": "{{provider_name}}", "role": "provider"},
      {"name": "{{consumer_name}}", "role": "consumer"}
    ]$json$::jsonb,
    $json$[
      {"id": "uptime", "type": "uptime", "title": "Availability", "metric": "uptime_percent", "target": 99.5,
       "window": "monthly", "breach_consequence": {"type": "notification"},
       "exclusions": "Maintenance windows published on the team calendar"},
      {"id": "latency", "type": "latency", "title": "Tail Latency", "metric": "p99", "target": 1000,
       "window": "rolling_24h", "breach_consequence": {"type": "notification"}},
      {"id": "errors", "type": "error_rate", "title": "Error Budget", "metric": "error_percent", "target": 1,
       "window": "monthly", "breach_consequence": {"type": "notification"}}
    ]$json$::jsonb,
    $txt$1. Service. {{provider_name}} (the "Providing Team") operates {{service_name}}, which {{consumer_name}} (the "Consuming Team") depends on.

2. Service levels. The Providing Team meets the service levels in this agreement and publishes how it measures them. A missed service level is a notification, not a charge: it is reviewed by both teams within five working days.

3. Escalation. Incidents affecting a service level are escalated to {{escalation_contact}}. The Providing Team shares a post-incident review for every missed service level.

4. Consumer obligations. The Consuming Team stays within the documented usage limits, tells the Providing Team of expected load increases at least two weeks ahead, and handles errors with retries and back-off.

5. Changes. Breaking changes are announced at least 30 days ahead through the service's changelog.

6. Review. Both teams review this agreement every quarter.$txt$,
    $json$[
      {"name": "provider_name", "label": "Providing team"},
      {"name": "consumer_name", "label": "Consuming team"},
      {"name": "service_name", "label": "Service name"},
      {"name": "escalation_contact", "label": "Escalation contact", "default": "the Providing Team's on-call rotation"}
    ]$json$::jsonb
),
-- 3.5 Partner Integration Agreement
(
    'c4a90000-0000-4000-8000-000000000005', NULL, true,
    'Partner Integration Agreement', 'partner',
    'A partner builds an integration on your API: strict availability with credits, latency, error rate and throughput, plus support hours.',
    '{{provider_name}} ↔ {{consumer_name}} Partner Integration Agreement',
    '{{consumer_name}} integrates {{integration_name}} with the APIs of {{provider_name}}.',
    $json$[
      {"name": "{{provider_name}}", "role": "provider"},
      {"name": "{{consumer_name}}", "role": "consumer"}
    ]$json$::jsonb,
    $json$[
      {"id": "uptime", "type": "uptime", "title": "Uptime Guarantee", "metric": "uptime_percent", "target": 99.95,
       "window": "monthly", "breach_consequence": {"type": "credit", "credit_percent": 15},
       "exclusions": "Scheduled maintenance (up to 4h/month), announced 7 days ahead"},
      {"id": "latency", "type": "latency", "title": "Response Latency", "metric": "p95", "target": 250,
       "window": "rolling_24h", "breach_consequence": {"type": "notification"}},
      {"id": "errors", "type": "error_rate", "title": "Server Errors", "metric": "server_error_percent", "target": 0.1,
       "window": "quarterly", "breach_consequence": {"type": "termination"}},
      {"id": "throughput", "type": "rate_limit", "title": "Throughput", "metric": "requests_per_second", "target": 50,
       "window": "rolling_24h", "breach_consequence": {"type": "notification"},
       "scope": "Requests made by {{integration_name}}"}
    ]$json$::jsonb,
    $txt$1. Integration. {{provider_name}} ("Provider") grants {{consumer_name}} ("Partner") access to its APIs to build and operate {{integration_name}} (the "Integration").

2. Use of the APIs. Partner uses the APIs only for the Integration, within the throughput in the service levels, and follows Provider's published API guidelines.

3. Branding. Each party may name the other as an integration partner. Any other use of the other party's marks needs its prior written approval.

4. Support. Provider supports Partner's technical contacts {{support_hours}}, and responds to a critical incident within one hour.

5. Service levels and credits. Provider measures each service level over the window stated for it. Service credits are Partner's sole remedy for a missed service level, except a missed service level whose consequence is termination.

6. Data. Each party handles the other's data only to run the Integration, and protects it with appropriate security measures.

7. Term and termination. This agreement runs for one year from its effective date and renews for further one-year terms unless either party gives 60 days' notice before the renewal date.$txt$,
    $json$[
      {"name": "provider_name", "label": "Provider name"},
      {"name": "consumer_name", "label": "Partner name"},
      {"name": "integration_name", "label": "Integration name"},
      {"name": "support_hours", "label": "Support hours", "default": "24 hours a day, 7 days a week"}
    ]$json$::jsonb
)
ON CONFLICT (id) DO UPDATE SET
    name = EXCLUDED.name,
    category = EXCLUDED.category,
    summary = EXCLUDED.summary,
    title_template = EXCLUDED.title_template,
    description_template = EXCLUDED.description_template,
    parties_template = EXCLUDED.parties_template,
    terms_template = EXCLUDED.terms_template,
    legal_text = EXCLUDED.legal_text,
    placeholders = EXCLUDED.placeholders,
    updated_at = CURRENT_TIMESTAMP;
