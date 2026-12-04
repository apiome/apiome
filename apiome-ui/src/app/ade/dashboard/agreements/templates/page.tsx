import { TemplateGalleryClient } from '@/app/components/ade/agreements';

/**
 * Ship → Agreements → Templates — `/ade/dashboard/agreements/templates` (CAG-1.3, #6977): the
 * Contract Template Library. A thin server wrapper; the gallery is client-side.
 *
 * @returns The page.
 */
export default function AgreementTemplatesPage() {
  return <TemplateGalleryClient />;
}
