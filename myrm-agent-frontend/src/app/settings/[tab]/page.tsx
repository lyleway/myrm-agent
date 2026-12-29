'use client';

import { Navigate, useParams } from '@/lib/router';
import { useTranslations } from 'use-intl';
import SettingsLayout from '@/components/features/settings/SettingsLayout';
import { getSettingsTabRedirectPath, isSettingsTab } from '@/components/features/settings/settingsRoutes';
import NotFoundPage from '@/components/layout/NotFoundPage';
import { useDocumentTitle } from '@/hooks/shared/useDocumentTitle';

export default function SettingsTabPage() {
  const { tab } = useParams<{ tab: string }>();
  const t = useTranslations('metadata');
  const requestedTab = tab ?? '';
  const redirectPath = getSettingsTabRedirectPath(requestedTab);
  const valid = isSettingsTab(requestedTab);
  const title = valid
    ? `${t(`settingsTabs.${requestedTab}.title`)} - ${t('settingsSuffix')}`
    : t('notFoundTitle');
  useDocumentTitle(title);

  if (redirectPath) {
    return <Navigate to={redirectPath} replace />;
  }
  if (!valid) {
    return <NotFoundPage />;
  }
  return <SettingsLayout />;
}
