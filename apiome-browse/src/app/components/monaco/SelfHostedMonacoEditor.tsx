'use client';

/**
 * The Monaco editor, loaded from this site (RCB-10, #7589).
 *
 * Importing this module points `@monaco-editor/react` at the copy of Monaco Browse serves
 * (`lib/monaco/selfHostedMonaco.ts`), so nothing is fetched from `cdn.jsdelivr.net`. Load it with
 * `next/dynamic` (`ssr: false`), never statically, so the editor stays out of the initial bundle:
 *
 * ```tsx
 * const Editor = dynamic(() => import('./monaco/SelfHostedMonacoEditor'), { ssr: false });
 * ```
 *
 * The default export is `@monaco-editor/react`'s `Editor`, with the same props.
 */

import Editor, { loader } from '@monaco-editor/react';
import { configureSelfHostedMonaco } from '../../../../lib/monaco/selfHostedMonaco';

configureSelfHostedMonaco(loader);

export default Editor;
