'use client';

import { useTranslations } from 'use-intl';
import ProjectsDashboard from '@/components/features/projects/ProjectsDashboard';
import { useDocumentTitle } from '@/hooks/shared/useDocumentTitle';

export default function ProjectsPage() {
  const t = useTranslations('projects');
  useDocumentTitle(t('title'));

  return <ProjectsDashboard />;
}
