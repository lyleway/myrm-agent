'use client';

import { useTranslations } from 'use-intl';
import { RunsHub } from '@/components/features/runs/RunsHub';
import { useDocumentTitle } from '@/hooks/shared/useDocumentTitle';

export default function RunsPage() {
  const t = useTranslations('runs');
  useDocumentTitle(`${t('title')} - MyrmAgent`);

  return <RunsHub />;
}
