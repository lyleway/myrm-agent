/**
 * Control plane REST base URL for SaaS auth and CP-only APIs.
 * Sandbox builds are served from the control plane's public origin, so CP routes stay same-origin.
 */
import { isSandbox } from '@/lib/deploy-mode';

export function resolveCpBaseUrl(): string {
  const configured = process.env.NEXT_PUBLIC_CP_BASE_URL;
  if (configured && configured.trim()) {
    return configured.trim().replace(/\/+$/, '');
  }
  if (isSandbox()) {
    return '';
  }
  if (typeof window !== 'undefined') {
    return `http://${window.location.hostname}:8003`;
  }
  return 'http://localhost:8003';
}
