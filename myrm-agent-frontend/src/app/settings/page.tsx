'use client';

import { Navigate } from '@/lib/router';

/** Settings index: canonical routes use `/settings/[tab]`; default tab is account. */
export default function SettingsIndexPage() {
  return <Navigate to="/settings/account" replace />;
}
