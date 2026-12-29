'use client';

import { AppHostView } from '@/components/features/app-host/AppHostView';
import { useParams } from '@/lib/router';

export default function AppPage() {
  const { artifactId } = useParams<{ artifactId: string }>();
  return <AppHostView artifactId={artifactId ?? ''} />;
}
