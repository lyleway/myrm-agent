'use client';

import { Navigate } from '@/lib/router';

export default function WorkspaceRedirect() {
  return <Navigate to="/work" replace />;
}
