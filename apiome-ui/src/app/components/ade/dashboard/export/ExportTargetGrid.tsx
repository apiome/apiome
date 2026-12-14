'use client';

import { useMemo, useState, type ReactNode } from 'react';
import { Badge } from '../../../ui/Badge';
import {
  FormatMaturityBadge,
  StableFormatsOnlyToggle,
} from '../../../ui/FormatMaturityBadge';
import { useFormatMaturityIndex } from '../../../ui/formatMaturityStore';
import { filterStableFormats } from '@/app/utils/format-maturity';
import {
  tierTone,
  SCORING_LABEL,
  tierLabel,
  type ExportDialect,
  type ExportTargetCard,
} from './exportTargetCatalog';
import {
  groupTargetsByFamily,
  type ExportTargetFamilyGroup,
} from '@/app/components/ade/export-studio';
import {
  bandTone,
  bandLabel,
  cardTitle,
  isCardSelectable,
  orderTargetCards,
  sourceQualitySummary,
  type ExportPreflightReport,
  type ExportPreflightTarget,
  type ExportTargetOrder,
} from './exportReadiness';

export interface ExportTargetGridProps {
  /** The renderable target cards from `exportTargetCards` (registry-driven, MFX-1.2). */
  cards: ExportTargetCard[];
  /** The currently selected target's key, or null. */
  selectedKey: string | null;
  /** Select a target card; unselectable cards never fire this (the button is disabled). */
  onSelect: (card: ExportTargetCard) => void;
  /** Optional heading block rendered above the grid (e.g. the step's title + subtitle). */
  heading?: ReactNode;
  /**
   * Whether to render the selected-target fidelity headline below the grid (tier + preserved-%).
   * Defaults to true.
   */
  showHeadline?: boolean;
  /**
   * Pre-flight ranking keyed by target key (IXH-2.4). When present, cards carry a readiness badge
   * and rationale; when absent the grid renders exactly as it did before the pre-flight existed.
   */
  readiness?: Record<string, ExportPreflightTarget>;
  /** The pre-flight report, for the source-quality line above the grid. */
  preflight?: ExportPreflightReport | null;
  /** Which ordering to apply. Defaults to `readiness` when a ranking is supplied. */
  order?: ExportTargetOrder;
  /** Switch the ordering; when omitted the order toggle is not rendered. */
  onOrderChange?: (order: ExportTargetOrder) => void;
  /**
   * Draw the cards under the four family headings — REST & HTTP, RPC, Events, Data schema &
   * graph — instead of as one flat grid (HIVE-8.3, #5329).
   *
   * Opt-in because the two callers want different things from the same grid: the Export
   * Studio's Target *step* is a page of its own and can afford the headings that make
   * thirty-six cards scannable, while the ExportDialog draws the same grid inside a dialog
   * where four extra headings cost more vertical room than they save. The ordering inside a
   * family is untouched either way.
   */
  groupByFamily?: boolean;
  /**
   * The version the selected target will emit (FMT-3.2, #5427), from
   * `resolveExportDialect`. Rendered as a second fidelity badge on the selected card and in
   * the headline, so a target offering more than one version of its format — AsyncAPI 3.1 vs
   * its 2.6 downgrade — says which one the export is actually going to produce. Omitted for a
   * target with a single version, and by callers that render no options form.
   */
  dialect?: ExportDialect | null;
}

/**
 * ExportTargetGrid — the registry-driven target-card grid shared by the ExportDialog (MFX-6.1,
 * #3855) and the Export Studio (MFX-41.1, #4348).
 *
 * Every registered emitter from `GET /api/export/targets` renders as a card carrying its
 * per-source fidelity badge (`lossless` / `lossy` / `types-only`, MFX-2.5) so the trade-off is
 * visible before selection. Unavailable targets (missing toolchain) render disabled and
 * unselectable. Picking a target renders the fidelity headline (tier + preserved-%) below the
 * grid. This is one component, not a fork: the dialog and the Studio's Target step both mount it,
 * so a change to the card layout or badges lands in both surfaces at once.
 *
 * A target that emits more than one version of its format (AsyncAPI 3.1 vs its 2.6 downgrade,
 * FMT-3.2) carries a second badge on the selected card and in the headline naming the version
 * the export will produce and whether it is the native one — the tier badge alone is computed
 * before any option is chosen and so cannot say it.
 *
 * With an IXH-2.4 pre-flight ranking (`readiness`) the grid additionally sorts by expected
 * outcome — ready, then check-first, then policy-blocked, then unavailable — badges each card with
 * its band, and prints the one-line rationale under the label. A target the tenant's export policy
 * blocks is shown **blocked with its reason**, never hidden, and cannot be selected. The previous
 * registry ordering stays one click away via `onOrderChange`.
 *
 * A beta target (FMT-2, #8018) carries a **Beta** badge beside its label and in the headline, and
 * the **Stable formats only** checkbox above the grid hides beta targets. The selected target is
 * never hidden by the filter, so turning it on cannot silently drop the current choice.
 */
export function ExportTargetGrid({
  cards,
  selectedKey,
  onSelect,
  heading,
  showHeadline = true,
  readiness,
  preflight = null,
  order,
  onOrderChange,
  groupByFamily = false,
  dialect = null,
}: ExportTargetGridProps) {
  // Memoized so an omitted `readiness` prop does not hand the ordering a fresh `{}` every render.
  const ranking = useMemo(() => readiness ?? {}, [readiness]);
  const hasRanking = Object.keys(ranking).length > 0;
  const activeOrder: ExportTargetOrder = order ?? (hasRanking ? 'readiness' : 'registry');
  const maturityIndex = useFormatMaturityIndex();
  const [stableOnly, setStableOnly] = useState(false);
  const ordered = useMemo(
    () =>
      filterStableFormats(
        orderTargetCards(cards, ranking, activeOrder),
        // The selected card stays visible: the filter narrows the choice, it never undoes one.
        (card) => (card.key === selectedKey ? null : card.key),
        maturityIndex,
        stableOnly,
      ),
    [cards, ranking, activeOrder, selectedKey, maturityIndex, stableOnly],
  );
  // One group per family when asked, otherwise one unnamed group holding every card — so the
  // card markup below is written once rather than forked between the two layouts.
  const groups = useMemo<ExportTargetFamilyGroup<ExportTargetCard>[]>(
    () =>
      groupByFamily
        ? groupTargetsByFamily(
            ordered,
            (card) => card.entry.descriptor.paradigm,
            (card) => card.entry.descriptor.key,
          )
        : [{ key: 'all', label: '', items: ordered }],
    [groupByFamily, ordered],
  );
  const selected = cards.find((card) => card.key === selectedKey) ?? null;
  const fidelity = selected?.entry.fidelity ?? null;
  const qualityLine = sourceQualitySummary(preflight);

  return (
    <>
      {heading}

      {(qualityLine || (hasRanking && onOrderChange)) && (
        <div
          className="vdlg-export__toolbar"
          data-testid="export-readiness-toolbar"
        >
          <span data-testid="export-source-quality">{qualityLine}</span>
          {hasRanking && onOrderChange && (
            <button
              type="button"
              data-testid="export-order-toggle"
              onClick={() => onOrderChange(activeOrder === 'readiness' ? 'registry' : 'readiness')}
              className="vdlg-link"
            >
              {activeOrder === 'readiness' ? 'Sorted by readiness' : 'Sorted by name'}
            </button>
          )}
        </div>
      )}

      <div className="vdlg-export__maturity-filter">
        <StableFormatsOnlyToggle checked={stableOnly} onCheckedChange={setStableOnly} />
      </div>

      <div role="group" aria-label="Export target formats">
        {groups.map((group) => (
          <section
            key={group.key}
            className="xstd-family"
            data-family={group.key}
            aria-label={group.label || undefined}
          >
            {group.label && (
              <h4 className="xstd-family__title">
                {group.label}
                <span className="xstd-family__count">{group.items.length}</span>
              </h4>
            )}
            <div className="vdlg-export__grid">
              {group.items.map((card) => {
                const Icon = card.icon;
                const isSelected = card.key === selectedKey;
                const target = ranking[card.key];
                const selectable = isCardSelectable(card, target);
                return (
                  <button
                    key={card.key}
                    type="button"
                    data-testid={`export-target-${card.key}`}
                    data-band={target?.band}
                    // Selection is a toggle state, not just an indigo fill (MFX-41.5): a screen
                    // reader must be able to tell which target is chosen without seeing the
                    // highlight.
                    aria-pressed={isSelected}
                    onClick={() => onSelect(card)}
                    disabled={!selectable}
                    title={cardTitle(card, target)}
                    className="vdlg-export__target"
                    data-selected={isSelected || undefined}
                    data-tier={card.entry.fidelity?.tier ?? 'scoring'}
                  >
                    {/* The compact tile (facelift "voids", PROPOSALS_FACELIFT.md §2): the format's
                        glyph in a hex tile, the name and paradigm beside it, the readiness band
                        on the right, and a three-segment fidelity meter underneath instead of a
                        large blank box with a lone icon. */}
                    <span className="vdlg-export__target-top">
                      <span className="vdlg-export__target-tile" aria-hidden>
                        <Icon className="vdlg-export__target-icon" aria-hidden />
                      </span>
                      <span className="vdlg-export__target-text">
                        <span className="vdlg-export__target-label">
                          {card.entry.descriptor.label}
                          <FormatMaturityBadge format={card.key} />
                        </span>
                        <span className="hive-quiet">
                          {card.entry.descriptor.paradigm}
                          {card.entry.descriptor.multi_file ? ' · multi-file' : ''}
                        </span>
                      </span>
                      {target && (
                        <Badge
                          variant={bandTone(target.band)}
                          data-testid={`export-target-band-${card.key}`}
                          className="vdlg-export__target-band"
                        >
                          {bandLabel(target.band)}
                        </Badge>
                      )}
                    </span>
                    <span className="vdlg-export__target-fidelity">
                      <span className="vdlg-export__meter" aria-hidden>
                        <span />
                        <span />
                        <span />
                      </span>
                      {card.entry.fidelity ? (
                        <Badge
                          variant={tierTone(card.entry.fidelity.tier)}
                          className="vdlg-export__target-tier"
                        >
                          {tierLabel(card.entry.fidelity.tier)}
                        </Badge>
                      ) : (
                        // A large source lists its targets before their badges are scored.
                        <Badge
                          variant="neutral"
                          className="vdlg-export__target-tier"
                          data-testid={`export-target-scoring-${card.key}`}
                        >
                          {SCORING_LABEL}
                        </Badge>
                      )}
                    </span>
                    {isSelected && dialect && (
                      <Badge
                        variant={dialect.tone}
                        data-testid={`export-target-dialect-${card.key}`}
                        className="vdlg-export__target-dialect"
                        title={dialect.detail}
                      >
                        {dialect.label}
                      </Badge>
                    )}
                    {/* A target that cannot export this source says why on the card itself — a
                        disabled button's tooltip never reaches a keyboard reader (RC6-H4). */}
                    {!card.available && (
                      <div
                        data-testid={`export-target-unavailable-${card.key}`}
                        className="hive-quiet"
                      >
                        {cardTitle(card, target)}
                      </div>
                    )}
                    {target && card.available && (
                      <div
                        data-testid={`export-target-rationale-${card.key}`}
                        className="hive-quiet"
                      >
                        {target.rationale}
                      </div>
                    )}
                  </button>
                );
              })}
            </div>
          </section>
        ))}
      </div>

      {showHeadline && selected && fidelity && (
        <div
          data-testid="export-fidelity-headline"
          className="vdlg-export__headline"
        >
          <div>
            Exporting to <strong>{selected.entry.descriptor.label}</strong>
            <FormatMaturityBadge format={selected.key} />
          </div>
          <div className="vdlg-export__headline-meta">
            {ranking[selected.key] && (
              <Badge variant={bandTone(ranking[selected.key].band)}>
                {bandLabel(ranking[selected.key].band)}
              </Badge>
            )}
            <Badge variant={tierTone(fidelity.tier)}>{tierLabel(fidelity.tier)}</Badge>
            {dialect && (
              <Badge
                variant={dialect.tone}
                data-testid="export-fidelity-headline-dialect"
                title={dialect.detail}
              >
                {dialect.label}
              </Badge>
            )}
            <span className="hive-quiet">{fidelity.preserved_percent}% preserved</span>
          </div>
        </div>
      )}
    </>
  );
}

export default ExportTargetGrid;
