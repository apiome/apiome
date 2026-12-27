import { FIND_PARAM } from '../../../../../../lib/search/findInVersion';
import { sanitizeSearchInput } from '../../../../utils/searchValidation';

/** The tabs of the version page. */
export type VersionTab = 'specification' | 'changes' | 'feedback';

/**
 * What a version page's URL asks for.
 *
 * @param search - The URL's query, such as `?tab=changes`.
 * @returns The tab to open (`?tab=`, the specification by default) and the find box's text (`?find=`).
 */
export function parseVersionUrl(search: string): { tab: VersionTab; find: string } {
  const params = new URLSearchParams(search);
  const tab = params.get('tab');
  return {
    tab: tab === 'changes' || tab === 'feedback' ? tab : 'specification',
    find: sanitizeSearchInput(params.get(FIND_PARAM) ?? ''),
  };
}
