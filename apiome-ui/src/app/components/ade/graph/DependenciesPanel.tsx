'use client';

/**
 * The **Dependencies** tab (CDG-3.4, #5969), shared by the project version page, the catalog item
 * page and the MCP endpoint page.
 *
 * A list first: the entity's incoming and outgoing edges grouped by direction and kind, each with
 * its provenance and the other end's owner team; stale edges are dimmed, marked "Stale" and show
 * when they were last seen. Then the bounded drawing (depth 2, expandable per node). Loads only
 * when the tab is active. A project or catalog item also gets a **Blast radius** button.
 *
 * Runtime edges (CDG-3.5) — calls the usage index attributed to a consumer — are listed in their own
 * column, **Observed at runtime**, beside the declared and derived edges and never merged into them;
 * each carries its call count and the last day it was seen. A project or catalog item then lists its
 * **Suggested consumers**: clients seen in its traffic that are not registered.
 */

import * as React from 'react';
import Link from 'next/link';
import { Network, Radar } from 'lucide-react';
import { Badge, Button, EmptyState, ErrorState, LoadingState } from '@/app/components/ui';
import {
  EDGE_PAGE_LIMIT,
  NODE_KIND_LABELS,
  PROVENANCE_LABELS,
  graphNodeHref,
  graphPageHref,
  groupEdges,
  lastSeenLabel,
  mergeEdges,
  neighbourOf,
  nodeDisplayName,
  runtimeEvidenceLine,
  splitRuntimeGroups,
  truncationNotice,
  type EdgeGroup,
  type EdgeNeighbour,
  type GraphEdge,
  type GraphNodeKind,
  type GraphNodeLabel,
} from '@lib/graph';
import { BlastRadiusDrawer } from './BlastRadiusDrawer';
import { PanelErrorBoundary } from '@/app/components/errors/PanelErrorBoundary';
import { DependencyGraphSvg } from './DependencyGraphSvg';
import { GraphOwnerBadge } from './GraphOwnerBadge';
import { SuggestedConsumers } from './SuggestedConsumers';
import { fetchEdges } from './graphApi';
import { graphLayout, type GraphLayoutNode } from './graphLayoutModel';

export interface DependenciesPanelProps {
  kind: GraphNodeKind;
  id: string;
  /** Load only once the tab is shown. */
  active: boolean;
  /** The entity's label, when the page already knows it. */
  label?: GraphNodeLabel | null;
  /** Show the link to the tenant graph page (off on the graph page itself). */
  showGraphLink?: boolean;
}

interface Loaded {
  edges: GraphEdge[];
  truncated: boolean;
  /** Both directions' counts, or null when either was not counted. */
  total: number | null;
}

async function loadBoth(kind: GraphNodeKind, id: string): Promise<Loaded> {
  const [incoming, outgoing] = await Promise.all([fetchEdges(kind, id, 'in'), fetchEdges(kind, id, 'out')]);
  return {
    edges: mergeEdges(outgoing.edges, incoming.edges),
    truncated: incoming.truncated || outgoing.truncated,
    total:
      typeof incoming.total === 'number' && typeof outgoing.total === 'number'
        ? incoming.total + outgoing.total
        : null,
  };
}

export function DependenciesPanel({ kind, id, active, label, showGraphLink = true }: DependenciesPanelProps) {
  const [state, setState] = React.useState<{ status: 'idle' | 'loading' | 'ready' | 'error'; error?: string }>({
    status: 'idle',
  });
  const [loaded, setLoaded] = React.useState<Loaded | null>(null);
  const [expanded, setExpanded] = React.useState<Map<string, EdgeNeighbour[]>>(new Map());
  const [loadingIds, setLoadingIds] = React.useState<Set<string>>(new Set());
  const [blastOpen, setBlastOpen] = React.useState(false);

  const load = React.useCallback(async () => {
    setState({ status: 'loading' });
    try {
      setLoaded(await loadBoth(kind, id));
      setExpanded(new Map());
      setState({ status: 'ready' });
    } catch (caught) {
      setState({ status: 'error', error: caught instanceof Error ? caught.message : String(caught) });
    }
  }, [kind, id]);

  // Load once per entity, the first time the tab is shown for it.
  const entityKey = `${kind}:${id}`;
  const [loadedKey, setLoadedKey] = React.useState<string | null>(null);
  React.useEffect(() => {
    if (!active || loadedKey === entityKey) return;
    setLoadedKey(entityKey);
    void load();
  }, [active, entityKey, loadedKey, load]);

  const toggle = React.useCallback(
    async (node: GraphLayoutNode) => {
      if (expanded.has(node.id)) {
        const next = new Map(expanded);
        next.delete(node.id);
        setExpanded(next);
        return;
      }
      setLoadingIds((current) => new Set(current).add(node.id));
      try {
        const page = await fetchEdges(node.kind, node.id, node.column < 0 ? 'in' : 'out');
        setExpanded((current) => new Map(current).set(node.id, page.edges.map((e) => neighbourOf(e, node.id))));
      } catch {
        // The node stays collapsed; the list is unaffected.
      } finally {
        setLoadingIds((current) => {
          const next = new Set(current);
          next.delete(node.id);
          return next;
        });
      }
    },
    [expanded]
  );

  const groups = React.useMemo(() => (loaded ? groupEdges(loaded.edges, id) : []), [loaded, id]);
  const layout = React.useMemo(
    () =>
      loaded
        ? graphLayout({
            centre: { kind, id, label },
            neighbours: loaded.edges.map((e) => neighbourOf(e, id)),
            expanded,
          })
        : null,
    [loaded, kind, id, label, expanded]
  );
  const canBlast = kind === 'project' || kind === 'catalog_item';
  const notice = loaded ? truncationNotice(loaded.edges.length, loaded.total, loaded.truncated) : null;

  const sides = splitRuntimeGroups(groups);

  /** One column's groups, each a titled list of edges. */
  const renderGroups = (list: readonly EdgeGroup[]) => (
    <div className="dg-groups">
      {list.map((group) => (
        <section key={group.key} className="dg-group" aria-labelledby={`dg-group-${group.key}`}>
          <h3 id={`dg-group-${group.key}`} className="dg-group__title">
            {group.title}
            <span className="dg-group__count">{group.neighbours.length}</span>
            {group.staleCount ? <span className="dg-group__stale">{group.staleCount} stale</span> : null}
          </h3>
          <ul className="dg-edges">
            {group.neighbours.map((n) => (
              <li
                key={n.edge.id}
                className="dg-edge"
                data-stale={n.edge.stale ? '' : undefined}
                data-testid={`dependency-edge-${n.edge.id}`}
              >
                <span className="dg-edge__kind">{NODE_KIND_LABELS[n.kind]}</span>
                <Link href={graphNodeHref(n.kind, n.id)} className="dg-edge__name">
                  {nodeDisplayName(n.kind, n.id, n.label)}
                </Link>
                {n.edge.pointer ? <code className="dg-edge__pointer">{n.edge.pointer}</code> : null}
                {runtimeEvidenceLine(n.edge) ? (
                  <span className="dg-edge__calls">{runtimeEvidenceLine(n.edge)}</span>
                ) : null}
                <Badge variant="neutral" className="dg-edge__provenance" data-provenance={n.edge.provenance}>
                  {PROVENANCE_LABELS[n.edge.provenance]}
                </Badge>
                <GraphOwnerBadge owner={n.label?.owner} testId={`dependency-owner-${n.edge.id}`} />
                {n.edge.stale ? (
                  <span className="dg-edge__stale">
                    <Badge variant="warn">Stale</Badge>
                    <span className="dg-edge__seen">{lastSeenLabel(n.edge.last_seen_at)}</span>
                  </span>
                ) : null}
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );

  // Above the drawing: the rows a person acts on come before the picture.
  const suggestions = canBlast ? (
    <SuggestedConsumers projectId={id} active={active} onRegistered={() => void load()} />
  ) : null;

  if (!active) return null;
  return (
    <section className="dg-panel" aria-labelledby={`dg-title-${id}`} data-testid="dependencies-panel">
      <header className="dg-panel__head">
        <h2 id={`dg-title-${id}`} className="dg-panel__title">
          Dependencies
        </h2>
        <div className="dg-panel__actions">
          {canBlast ? (
            <Button type="button" variant="secondary" size="sm" onClick={() => setBlastOpen(true)}>
              <Radar aria-hidden />
              Blast radius
            </Button>
          ) : null}
          {showGraphLink ? (
            <Link href={graphPageHref(kind, id)} className="dg-panel__link">
              <Network aria-hidden />
              Open in the dependency graph
            </Link>
          ) : null}
        </div>
      </header>

      {state.status === 'loading' || state.status === 'idle' ? (
        <LoadingState message="Loading dependencies" />
      ) : state.status === 'error' ? (
        <ErrorState title="Dependencies could not be loaded" description={state.error} />
      ) : groups.length === 0 ? (
        <>
          <EmptyState
            icon={<Network aria-hidden />}
            title="Nothing depends on this yet"
            description="Contracts, conversions, declarations and syncs add edges here."
          />
          {suggestions}
        </>
      ) : (
        <>
          {notice ? (
            <p className="dg-notice" role="status" data-testid="dependencies-truncated">
              {notice}
            </p>
          ) : null}
          {sides.runtime.length > 0 ? (
            <div className="dg-sides" data-testid="dependencies-sides">
              <div className="dg-side">
                <h3 className="dg-side__title">Declared and derived</h3>
                {sides.declared.length > 0 ? (
                  renderGroups(sides.declared)
                ) : (
                  <p className="dg-side__empty">Nothing is declared or derived for this entity.</p>
                )}
              </div>
              <div className="dg-side" data-testid="dependencies-runtime">
                <h3 className="dg-side__title">Observed at runtime</h3>
                {renderGroups(sides.runtime)}
              </div>
            </div>
          ) : (
            renderGroups(groups)
          )}
          {suggestions}
          {layout ? (
            <figure className="dg-figure">
              <figcaption className="dg-figure__caption">
                Graph · depth 2 · press + on a node to draw its own dependencies
              </figcaption>
              <PanelErrorBoundary key={id} what="the dependency graph">
                <DependencyGraphSvg layout={layout} onToggle={toggle} loadingIds={loadingIds} />
              </PanelErrorBoundary>
            </figure>
          ) : null}
          {loaded && loaded.edges.length >= EDGE_PAGE_LIMIT ? (
            <p className="dg-notice">The list shows the first {EDGE_PAGE_LIMIT} edges in each direction.</p>
          ) : null}
        </>
      )}

      {canBlast ? (
        <BlastRadiusDrawer
          open={blastOpen}
          onOpenChange={setBlastOpen}
          entity={{ kind, id, name: nodeDisplayName(kind, id, label) }}
        />
      ) : null}
    </section>
  );
}
