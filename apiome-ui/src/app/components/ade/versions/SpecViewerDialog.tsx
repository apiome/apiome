'use client';

/**
 * The OpenAPI spec viewer (HIVE-6.2, #5313).
 *
 * Authority: `docs/mockups/build/versions.html` §Spec viewer — the JSON / YAML segmented
 * switch over the code, then the two export cards (`VersionExportPanel`: best-fidelity and
 * lossy targets, recent exports), and Close · Download original · Copy · Download in the footer
 * with the file name beside Download ("Download original" is COA-5.7's stored import file).
 *
 * The spec is read by the screen from apiome-rest (`loadRevisionDocument`) and handed in as text;
 * this owns the two renderings, the clipboard and the download — three things that read only
 * the text, the format and the names, and so belong beside them rather than in the screen.
 *
 * The editor is Monaco through `useHiveMonacoTheme`, so the code block follows the reader's
 * theme instead of the `vs-dark` the screen this replaces forced in every appearance.
 */

import * as React from 'react';
import dynamic from 'next/dynamic';
import { Copy, Download, FileJson2 } from 'lucide-react';
import { toast } from '../../ui/toast';

import { Button } from '@/app/components/ui/Button';
import { Dialog, DialogContent, DialogFooter } from '@/app/components/ui/Dialog';
import { ErrorState } from '@/app/components/ui/ErrorState';
import { CatalogCodeSkeleton } from '@/app/components/ade/catalog/CatalogSkeletons';
import { PanelErrorBoundary } from '@/app/components/errors/PanelErrorBoundary';
import { LoadingState } from '@/app/components/ui/LoadingState';
import { Segmented, SegmentedItem } from '@/app/components/ui/Segmented';
import { CODE_EDITOR_FONT_SIZE } from '@/app/components/ui/code/editorTypography';
import { useHiveMonacoTheme } from '@/app/components/ui/code/monacoHiveTheme';
import VersionExportPanel from '@/app/components/ade/dashboard/export/VersionExportPanel';
import { isFeatureReleased } from '@lib/feature-release';

import { VersionDialogHead } from './VersionDialogChrome';
import DownloadOriginalButton from './DownloadOriginalButton';
import { versionLabel, type Version } from './versionsModel';
import { SPEC_FORMATS, renderSpec, specDownloadName, type SpecFormat } from './specRendering';
import Openapi32ConstructsPanel from './Openapi32ConstructsPanel';
import SpecCheckPicker from './SpecCheckPicker';
import { specOpenapiVersion } from './openapi32Constructs';

// The renderings moved to `specRendering.ts` so the review page's Spec tab (COL-2.2) shares them;
// they stay exported from here for this module's existing importers.
export { SPEC_FORMATS, renderSpec, specDownloadName };
export type { SpecFormat };

const Editor = dynamic(() => import('@monaco-editor/react'), {
  ssr: false,
  loading: () => (
    <LoadingState className="ver-spec__loading" minHeightClassName="min-h-0" spinnerSize="md" message="Loading editor…" />
  ),
});

export interface SpecViewerDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The revision being viewed, or `null`. */
  version: Version | null;
  /** The owning project's name, for the description. */
  projectName?: string;
  /** The owning project's slug, for the download file name. */
  projectSlug?: string;
  /** The spec, as JSON text. */
  spec: string;
  /** True while the spec is being built. */
  loading: boolean;
  /**
   * Why the spec could not be built, or `null`. Shown as an `ErrorState` with
   * {@link SpecViewerDialogProps.onRetry} — never as a placeholder document (RC6-H3, #6210).
   */
  error?: string | null;
  /** Build the spec again. */
  onRetry?: () => void;
  format: SpecFormat;
  onFormatChange: (next: SpecFormat) => void;
  /** Bumped when a new export lands, so the recent-exports card re-reads. */
  recentExportsRefresh: number;
}

/**
 * Render the dialog. See {@link SpecViewerDialogProps}.
 *
 * @returns The dialog.
 */
export default function SpecViewerDialog({
  open,
  onOpenChange,
  version,
  projectName,
  projectSlug,
  spec,
  loading,
  error = null,
  onRetry,
  format,
  onFormatChange,
  recentExportsRefresh,
}: SpecViewerDialogProps) {
  const monaco = useHiveMonacoTheme();
  const fileName = specDownloadName(projectSlug, version?.version_id, format);
  // The title names the version the document declares (3.2.0 by default, #7048), not a fixed one.
  const openapiVersion = React.useMemo(() => (loading || error ? null : specOpenapiVersion(spec)), [spec, loading, error]);

  const handleCopy = async () => {
    await navigator.clipboard.writeText(renderSpec(spec, format));
    toast.success('Copied to clipboard!');
  };

  const handleDownload = () => {
    const content = renderSpec(spec, format);
    const blob = new Blob([content], { type: format === 'json' ? 'application/json' : 'text/yaml' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = fileName;
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    URL.revokeObjectURL(url);
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent size="xl" className="ver-dialog" data-testid="spec-viewer-dialog">
        <VersionDialogHead
          icon={<FileJson2 />}
          tone="ok"
          title={openapiVersion ? `OpenAPI ${openapiVersion} specification` : 'OpenAPI specification'}
          description={
            version ? `${projectName ?? 'Project'} — ${versionLabel(version)}` : 'Specification'
          }
        />

        <div className="ver-dialog__body">
          <div className="ver-spec__bar">
            <Segmented
              value={format}
              onValueChange={(next) => onFormatChange(next as SpecFormat)}
              size="sm"
              aria-label="Specification format"
              className="ver-spec__format"
            >
              {SPEC_FORMATS.map((entry) => (
                <SegmentedItem key={entry} value={entry} data-testid={`spec-format-tab-${entry}`}>
                  {entry.toUpperCase()}
                </SegmentedItem>
              ))}
            </Segmented>
            {version && !loading && !error ? (
              <SpecCheckPicker spec={spec} project={projectSlug || version.project_id} version={version.version_id} />
            ) : null}
          </div>

          {!loading && !error ? <Openapi32ConstructsPanel spec={spec} /> : null}

          <div className="ver-spec__editor" data-testid="spec-viewer-editor">
            {loading ? (
              <CatalogCodeSkeleton
                className="ver-spec__loading"
                message="Loading specification…"
                testId="spec-viewer-loading"
              />
            ) : error ? (
              <ErrorState
                className="ver-spec__loading"
                title="Couldn't build this specification"
                description={error}
                onRetry={onRetry}
                data-testid="spec-viewer-error"
              />
            ) : (
              <PanelErrorBoundary key={version?.id} what="the specification">
                <Editor
                  height="100%"
                  language={format}
                  value={renderSpec(spec, format)}
                  theme={monaco.theme}
                  beforeMount={monaco.beforeMount}
                  options={{ readOnly: true, minimap: { enabled: true }, fontSize: CODE_EDITOR_FONT_SIZE }}
                />
              </PanelErrorBoundary>
            )}
          </div>

          {/* Version-scoped export entry point (MFX-6.5, #3859): the fidelity pre-summary
              (best-fidelity vs lossy targets for this source) + this version's recent exports,
              rendered on the version view before the ExportDialog opens. Every target in it
              deep-links into the Export studio, so it waits for the studio's release. */}
          {version && isFeatureReleased('export-studio') ? (
            <VersionExportPanel
              artifact={version.project_id}
              version={version.id}
              artifactLabel={projectName}
              active={open}
              refreshToken={recentExportsRefresh}
            />
          ) : null}
        </div>

        <DialogFooter className="ver-dialog__footer">
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Close
          </Button>
          {/* COA-5.7: the file the version was imported from, as it was stored. */}
          {version ? (
            <DownloadOriginalButton
              projectId={version.project_id}
              versionId={version.id}
              testId="spec-viewer-download-original"
            />
          ) : null}
          <Button variant="outline" onClick={() => void handleCopy()} title={loading ? 'Loading the spec…' : error ? 'The spec could not be loaded' : undefined} disabled={loading || Boolean(error)} data-testid="spec-viewer-copy">
            <Copy aria-hidden />
            Copy
          </Button>
          <Button onClick={handleDownload} title={loading ? 'Loading the spec…' : error ? 'The spec could not be loaded' : undefined} disabled={loading || Boolean(error)} data-testid="spec-viewer-download">
            <Download aria-hidden />
            Download
            <span className="ver-spec__filename mono">{fileName}</span>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
