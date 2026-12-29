'use client';

import { useTranslations } from 'use-intl';
import { useDocumentTitle } from '@/hooks/shared/useDocumentTitle';

export function NotFoundPage() {
  const t = useTranslations('metadata');
  const title = t('notFoundTitle');
  useDocumentTitle(`404 - ${title}`);

  return (
    <div className="flex min-h-[60vh] flex-col items-center justify-center gap-2 p-8 text-center">
      <p className="text-5xl font-semibold tracking-tight text-foreground">404</p>
      <p className="text-sm text-muted-foreground">{title}</p>
    </div>
  );
}

export default NotFoundPage;
