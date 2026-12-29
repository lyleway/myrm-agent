'use client';

import { useTranslations } from 'use-intl';
import ResearchLayout from '@/components/features/research/ResearchLayout';
import { useDocumentTitle } from '@/hooks/shared/useDocumentTitle';

export default function ResearchPage() {
  const t = useTranslations('metadata');
  useDocumentTitle(`Research | ${t('chatPageTitle')}`);

  return <ResearchLayout />;
}
