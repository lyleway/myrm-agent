'use client';

import { Navigate } from '@/lib/router';

export default function GrowthRedirect() {
  return <Navigate to="/journey" replace />;
}
