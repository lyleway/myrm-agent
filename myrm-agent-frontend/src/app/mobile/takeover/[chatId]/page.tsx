'use client';

import MobileTakeoverBoard from '@/components/features/mobile/MobileTakeoverBoard';
import { useParams } from '@/lib/router';

/** Route shell for a signed takeover link, passing the chat id to the takeover board. */
export default function MobileTakeoverPage() {
  const { chatId } = useParams<{ chatId: string }>();
  return <MobileTakeoverBoard chatId={chatId ?? ''} />;
}
