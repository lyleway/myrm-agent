/**
 * Web Push API client — manages VAPID key retrieval, subscription, and unsubscription.
 *
 * [INPUT]
 * - @/lib/api::getApiUrl
 * - @/lib/mobileRemote::isMobileRemoteSurface, mobileApiRequest, mobileRemotePost (POS: the sealed transport of a paired phone)
 *
 * [OUTPUT]
 * - fetchVapidPublicKey, registerSubscription, removeSubscription, sendTestPush, urlBase64ToUint8Array
 *
 * [POS]
 * Thin REST client for backend `/web-push/*` endpoints. SW click routing lives in `lib/web-push/`.
 * A test push that reached no device is an error carrying the server's reasons, never a count of zero.
 */

import { getApiUrl } from '@/lib/api';
import { isMobileRemoteSurface } from '@/lib/mobileRemotePath';

interface WebPushVapidKeyResponse {
  public_key: string;
}

interface WebPushSubscriptionResponse {
  endpoint_hash: string;
}

interface WebPushTestResponse {
  delivered: number;
  subscriptions: number;
  failures: string[];
}

export async function fetchVapidPublicKey(): Promise<string> {
  if (isMobileRemoteSurface()) {
    const { mobileApiRequest } = await import('@/lib/mobileRemote');
    const data = await mobileApiRequest<WebPushVapidKeyResponse>('/api/v1/web-push/vapid-key');
    return data.public_key;
  }
  const res = await fetch(getApiUrl('/web-push/vapid-key'));
  if (!res.ok) {
    throw new Error(`Failed to fetch VAPID key: ${res.status}`);
  }
  const data = (await res.json()) as WebPushVapidKeyResponse;
  return data.public_key;
}

export async function registerSubscription(subscription: PushSubscription, userAgent: string = ''): Promise<string> {
  const json = subscription.toJSON();
  const body = {
    endpoint: json.endpoint,
    p256dh: json.keys?.p256dh ?? '',
    auth: json.keys?.auth ?? '',
    user_agent: userAgent,
  };
  if (isMobileRemoteSurface()) {
    const { mobileRemotePost } = await import('@/lib/mobileRemote');
    const data = await mobileRemotePost<WebPushSubscriptionResponse>('/api/v1/web-push/subscribe', body);
    return data.endpoint_hash;
  }
  const res = await fetch(getApiUrl('/web-push/subscribe'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    throw new Error(`Failed to register subscription: ${res.status}`);
  }
  const data = (await res.json()) as WebPushSubscriptionResponse;
  return data.endpoint_hash;
}

export async function removeSubscription(endpoint: string): Promise<void> {
  if (isMobileRemoteSurface()) {
    const { mobileRemotePost } = await import('@/lib/mobileRemote');
    await mobileRemotePost<{ status: string }>('/api/v1/web-push/unsubscribe', { endpoint });
    return;
  }
  const res = await fetch(getApiUrl('/web-push/unsubscribe'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ endpoint }),
  });
  if (!res.ok) {
    throw new Error(`Failed to unsubscribe: ${res.status}`);
  }
}

/** Resolves with the number of devices the test push reached; rejects with the server's reasons when it reached none. */
export async function sendTestPush(): Promise<number> {
  const res = await fetch(getApiUrl('/web-push/test'), {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({}),
  });
  if (!res.ok) {
    throw new Error(`Failed to send test push: ${res.status}`);
  }
  const data = (await res.json()) as WebPushTestResponse;
  if (data.delivered === 0) {
    throw new Error(data.failures.join('; '));
  }
  return data.delivered;
}

/**
 * Convert a URL-safe base64 string (no padding) to a Uint8Array.
 * Required for PushManager.subscribe({ applicationServerKey }).
 */
export function urlBase64ToUint8Array(base64String: string): Uint8Array<ArrayBuffer> {
  const padding = '='.repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, '+').replace(/_/g, '/');
  const rawData = atob(base64);
  const outputArray = new Uint8Array(rawData.length);
  for (let i = 0; i < rawData.length; i++) {
    outputArray[i] = rawData.charCodeAt(i);
  }
  return outputArray;
}
