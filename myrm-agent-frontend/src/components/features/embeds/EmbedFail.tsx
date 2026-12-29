'use client';

import { useTranslations } from 'use-intl';

export function EmbedFail({ label }: { label: string }) {
  const t = useTranslations('embeds');
  return (
    <span className="flex size-full items-center justify-center rounded-lg border border-dashed border-destructive/30 bg-destructive/5 p-4 text-sm text-destructive-text">
      {t('loadFailed', { label })}
    </span>
  );
}
