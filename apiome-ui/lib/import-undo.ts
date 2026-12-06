/**
 * The words the import Done step uses for "Undo import" (RCU-28, #7832).
 *
 * Undoing an import removes different things depending on where it went: the project it created,
 * or — when the import added a version to a project that already existed — only that version. The
 * button, its confirmation and the message afterwards all say which, so nobody deletes a project
 * they meant to keep a version of.
 */

/** What the Done step knows about the import being undone. */
export interface ImportUndoSubject {
  /** Whether the import created its project (`false`: it added a version to an existing one). */
  projectCreated: boolean;
  /** The project's name, when known. */
  projectName?: string | null;
  /** The version label the import created (e.g. `1.2.0`), when known. */
  versionLabel?: string | null;
}

/** The copy for one import's undo. */
export interface ImportUndoCopy {
  /** The button on the Done step. */
  buttonLabel: string;
  /** The confirmation's title, naming the object. */
  title: string;
  /** What will be removed. */
  message: string;
  /** What the click costs (DESIGN.md §8 consequence sentence). */
  consequence: string;
  /** The confirmation's primary button. */
  confirmLabel: string;
  /** Shown under the header once the import was undone. */
  doneMessage: string;
}

/**
 * Quote a name for the copy, or fall back to a generic noun.
 *
 * @param name The name, possibly blank.
 * @param fallback What to say when there is no name.
 * @returns `"name"` or the fallback.
 */
function quoted(name: string | null | undefined, fallback: string): string {
  const trimmed = name?.trim();
  return trimmed ? `"${trimmed}"` : fallback;
}

/**
 * Describe what undoing an import removes.
 *
 * @param subject Whether the import created its project, and the names to show.
 * @returns The button label, confirmation copy and the message shown afterwards.
 */
export function describeImportUndo(subject: ImportUndoSubject): ImportUndoCopy {
  const project = quoted(subject.projectName, 'this project');
  if (subject.projectCreated) {
    return {
      buttonLabel: 'Undo import',
      title: `Delete project ${project}?`,
      message: `This import created project ${project}. Undoing it permanently deletes the project with its version, classes and properties.`,
      consequence: 'This cannot be undone.',
      confirmLabel: 'Delete project',
      doneMessage: 'The completed import was undone. The created project and all imported data have been removed.',
    };
  }
  const label = subject.versionLabel?.trim();
  const version = label ? `version "${label}"` : 'the imported version';
  return {
    buttonLabel: 'Remove imported version',
    title: `Remove ${version} from ${project}?`,
    message: `This import added ${version} to ${project}, which already existed. Undoing it permanently deletes that version with its classes and paths, and the library properties only it uses. The project and its other versions are kept.`,
    consequence: 'The removed version cannot be restored.',
    confirmLabel: 'Remove version',
    doneMessage: 'The completed import was undone. The imported version was removed; the project and its other versions were kept.',
  };
}
