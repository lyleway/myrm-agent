'use client';

import { Navigate } from '@/lib/router';

/** `/chat` is an alias for the home chat; otherwise `[chatId]` would resolve it as an id and show 404. */
export default function ChatPathAlias() {
  return <Navigate to="/" replace />;
}
