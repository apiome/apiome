'use client';

/**
 * Ship → Agreements → **Templates** — `/ade/dashboard/agreements/templates` (CAG-1.3, #6977), the
 * Contract Template Library.
 *
 * A grid of template cards: the five built-ins (Standard API, Data Sharing, Data Processing,
 * Internal SLA, Partner Integration) first, then the workspace's own, saved from an agreement with
 * **Save as template**. Each card shows the template's name, its category, whether it is built in,
 * how many clauses it pre-populates and how many fields it asks for, and what it is for.
 * **Use template** opens {@link UseTemplateDialog}; the draft it creates opens in the terms editor.
 * A **Category** select narrows the grid.
 */

import * as React from 'react';
import { useRouter } from 'next/navigation';
import { FilePlus2, RefreshCw } from 'lucide-react';
import PageHeader from '@/app/components/shell/PageHeader';
import { Page, PageBody } from '@/app/components/shell/pageChrome';
import {
  Badge,
  Button,
  Card,
  EmptyState,
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from '@/app/components/ui';
import {
  TEMPLATE_CATEGORIES,
  TEMPLATE_CATEGORY_IDS,
  countOf,
  templateFacts,
  type AgreementTemplate,
  type TemplateCategory,
} from '@lib/agreement-templates';
import { AGREEMENTS_ROUTE, agreementTabHref } from '@lib/agreements';
import { fetchTemplates } from './agreementsApi';
import { UseTemplateDialog } from './UseTemplateDialog';

/** The filter's value: a category, or every template. */
type CategoryFilter = TemplateCategory | 'all';

/**
 * One template's card.
 *
 * @param props - The template and what **Use template** does.
 * @returns The card.
 */
function TemplateCard({
  template,
  onUse,
}: {
  template: AgreementTemplate;
  onUse: (template: AgreementTemplate) => void;
}) {
  const headingId = `agr-tpl-${template.id}`;
  return (
    <li className="agr-tpl-grid__item">
      <Card
        className="agr-tpl-card"
        aria-labelledby={headingId}
        data-testid={`agr-tpl-card-${template.id}`}
      >
        <div className="agr-tpl-card__badges">
          <Badge variant="neutral" square>
            {TEMPLATE_CATEGORIES[template.category]}
          </Badge>
          <Badge variant={template.builtin ? 'accent' : 'ok'} square>
            {template.builtin ? 'Built-in' : 'Custom'}
          </Badge>
        </div>
        <h2 id={headingId} className="agr-tpl-card__name">
          {template.name}
        </h2>
        <p className="agr-note agr-tpl-card__facts">{templateFacts(template)}</p>
        {template.summary ? <p className="agr-tpl-card__summary">{template.summary}</p> : null}
        <div className="agr-tpl-card__actions">
          <Button
            size="sm"
            variant="soft"
            onClick={() => onUse(template)}
            aria-describedby={headingId}
            data-testid={`agr-tpl-use-${template.id}`}
          >
            <FilePlus2 aria-hidden />
            Use template
          </Button>
        </div>
      </Card>
    </li>
  );
}

/**
 * The template gallery.
 *
 * @returns The page.
 */
export function TemplateGalleryClient() {
  const router = useRouter();
  const [templates, setTemplates] = React.useState<AgreementTemplate[] | null>(null);
  const [failure, setFailure] = React.useState<string | null>(null);
  const [category, setCategory] = React.useState<CategoryFilter>('all');
  const [using, setUsing] = React.useState<AgreementTemplate | null>(null);

  const load = React.useCallback(async () => {
    setFailure(null);
    const answer = await fetchTemplates();
    if (answer.ok) setTemplates(answer.templates);
    else {
      setTemplates(null);
      setFailure(answer.message);
    }
  }, []);

  React.useEffect(() => {
    void load();
  }, [load]);

  const shown = (templates ?? []).filter(
    (template) => category === 'all' || template.category === category,
  );

  return (
    <Page>
      <PageHeader
        breadcrumb={[
          { label: 'Home', href: '/ade/dashboard' },
          { label: 'Ship' },
          { label: 'Agreements', href: AGREEMENTS_ROUTE },
          { label: 'Templates' },
        ]}
        title="Agreement templates"
        description="Start a draft agreement from ready-made terms and legal text."
      />
      <PageBody>
        {failure ? (
          <EmptyState
            variant="compact"
            surface={false}
            tone="danger"
            title="The templates could not be read"
            description={failure}
            action={
              <Button variant="soft" onClick={() => void load()}>
                <RefreshCw aria-hidden />
                Try again
              </Button>
            }
          />
        ) : templates === null ? (
          <p className="agr-note" data-testid="agr-tpl-loading">
            Reading the templates…
          </p>
        ) : (
          <div className="agr-tpl">
            <div className="agr-tpl__bar">
              <label className="agr-tpl__filter" htmlFor="agr-tpl-category">
                <span className="agr-legend">Category</span>
                <Select
                  value={category}
                  onValueChange={(value) => setCategory(value as CategoryFilter)}
                >
                  <SelectTrigger id="agr-tpl-category" data-testid="agr-tpl-category">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">All categories</SelectItem>
                    {TEMPLATE_CATEGORY_IDS.map((id) => (
                      <SelectItem key={id} value={id}>
                        {TEMPLATE_CATEGORIES[id]}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </label>
              <p className="agr-note" aria-live="polite" data-testid="agr-tpl-count">
                {countOf(shown.length, 'template')}
              </p>
            </div>
            {shown.length === 0 ? (
              <EmptyState
                variant="compact"
                surface={false}
                title="No templates in this category"
                description="Pick another category, or save an agreement as a template from its page."
                data-testid="agr-tpl-empty"
              />
            ) : (
              <ul className="agr-tpl-grid" aria-label="Templates" data-testid="agr-tpl-grid">
                {shown.map((template) => (
                  <TemplateCard key={template.id} template={template} onUse={setUsing} />
                ))}
              </ul>
            )}
          </div>
        )}
      </PageBody>
      <UseTemplateDialog
        template={using}
        onOpenChange={(open) => {
          if (!open) setUsing(null);
        }}
        onCreated={(agreement) => {
          setUsing(null);
          router.push(agreementTabHref(agreement.id, 'terms'));
        }}
      />
    </Page>
  );
}
