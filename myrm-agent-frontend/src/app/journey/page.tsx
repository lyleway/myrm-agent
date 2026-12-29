'use client';

import { useTranslations } from 'use-intl';
import GrowthDashboard from '@/components/features/growth/GrowthDashboard';
import { useDocumentTitle } from '@/hooks/shared/useDocumentTitle';

export default function JourneyPage() {
  const t = useTranslations('growthDashboard');
  useDocumentTitle(t('title'));

  return <GrowthDashboard />;
}
