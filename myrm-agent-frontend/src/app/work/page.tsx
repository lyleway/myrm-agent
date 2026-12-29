'use client';

import { useTranslations } from 'use-intl';
import WorkspaceLayout from '@/components/features/workspace/WorkspaceLayout';
import { useDocumentTitle } from '@/hooks/shared/useDocumentTitle';

export default function WorkPage() {
  const t = useTranslations('multiPane');
  useDocumentTitle(t('title'));

  return <WorkspaceLayout />;
}
