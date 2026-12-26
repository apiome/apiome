'use client';

/**
 * The admin console's list of deleted tenants, each with its restore button (RCU-7, #7811).
 */

import { RotateCcw } from 'lucide-react';
import { Button } from '@/app/components/ui/Button';
import { AdminLoadMore, type AdminPagedList } from '../components/adminPagedList';

/** A row of `lib/db/admin-helper.getDeletedTenants`. */
export interface DeletedTenant {
  id: string;
  name: string;
  slug: string;
  deleted_at: string;
  /** When the restore window ends. */
  purge_after: string;
  /** False once the window has ended. */
  restorable: boolean;
}

/** Props of {@link DeletedTenants}. */
export interface DeletedTenantsProps {
  /** The paged list of deleted tenants. */
  list: Pick<AdminPagedList<DeletedTenant>, 'items' | 'hasMore' | 'loadingMore' | 'loadMore'>;
  /** Restore one tenant. */
  onRestore: (tenant: DeletedTenant) => void | Promise<void>;
}

/** A timestamp as a date in the reader's locale. */
const day = (value: string) => new Date(value).toLocaleDateString();

/**
 * The deleted tenants, when there are any.
 *
 * @param props See {@link DeletedTenantsProps}.
 * @returns The section, or `null` when nothing is deleted.
 */
export function DeletedTenants({ list, onRestore }: DeletedTenantsProps) {
  if (list.items.length === 0) return null;
  return (
    <section
      aria-labelledby="deleted-tenants-title"
      data-testid="admin-deleted-tenants"
      className="rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900"
    >
      <div className="border-b border-slate-200 p-4 dark:border-slate-800">
        <h3 id="deleted-tenants-title" className="text-lg font-semibold text-gray-900 dark:text-white">
          Deleted tenants
        </h3>
      </div>
      <ul className="divide-y divide-slate-200 dark:divide-slate-800">
        {list.items.map((tenant) => (
          <li key={tenant.id} className="flex items-center justify-between gap-4 p-4">
            <div className="min-w-0">
              <p className="truncate font-medium text-gray-900 dark:text-white">{tenant.name}</p>
              <p className="text-sm text-gray-500 dark:text-gray-400">
                {tenant.slug} · deleted {day(tenant.deleted_at)} ·{' '}
                {tenant.restorable ? `purge due ${day(tenant.purge_after)}` : 'restore window ended'}
              </p>
            </div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={!tenant.restorable}
              title={tenant.restorable ? undefined : 'The restore window has ended'}
              aria-label={`Restore ${tenant.name}`}
              onClick={() => void onRestore(tenant)}
            >
              <RotateCcw className="h-4 w-4" />
              Restore
            </Button>
          </li>
        ))}
      </ul>
      <AdminLoadMore list={list} noun="deleted tenants" testId="admin-deleted-tenants-load-more" />
    </section>
  );
}
