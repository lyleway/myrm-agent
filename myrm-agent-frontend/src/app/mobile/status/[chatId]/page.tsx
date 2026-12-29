'use client';

import MobileStatusBoard from '@/components/features/chat-window/mobile/MobileStatusBoard';
import { useParams } from '@/lib/router';

export default function MobileStatusPage() {
  const { chatId } = useParams<{ chatId: string }>();
  return <MobileStatusBoard chatId={chatId ?? ''} />;
}
