'use client';

import { useTranslations } from 'use-intl';
import ChatWindowNew from '@/components/features/chat-window/ChatWindow';
import { useDocumentTitle } from '@/hooks/shared/useDocumentTitle';

export default function Home() {
  const t = useTranslations('metadata');
  useDocumentTitle(t('chatPageTitle'));

  return <ChatWindowNew />;
}
