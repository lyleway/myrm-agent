'use client';

import { useTranslations } from 'use-intl';
import { DoctorDashboard } from '@/components/features/health/DoctorDashboard';
import { useDocumentTitle } from '@/hooks/shared/useDocumentTitle';

export default function HealthPage() {
  const t = useTranslations('health');
  const title = `${t('title')} - MyrmAgent`;
  useDocumentTitle(title);

  return (
    <div className="flex h-full w-full flex-col bg-background p-4 md:p-8">
      <div className="mx-auto w-full max-w-6xl space-y-6">
        <header className="mb-6 flex items-center justify-between">
          <div className="space-y-1">
            <h1 className="flex items-center gap-2 text-2xl font-bold tracking-tight text-foreground">
              <svg
                xmlns="http://www.w3.org/2000/svg"
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
                strokeLinejoin="round"
                className="h-6 w-6 text-primary"
              >
                <path d="M22 12h-4l-3 9L9 3l-3 9H2" />
              </svg>
              {t('title')}
            </h1>
            <p className="text-sm text-muted-foreground">{t('overview')}</p>
          </div>
        </header>

        <DoctorDashboard />
      </div>
    </div>
  );
}
