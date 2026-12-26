import { chatIdFromPushPath, resolvePushClientFocusAction, sanitizePushTargetUrl } from '../lib/web-push/pushTargetUrl';
import { getMobilePushSurface } from '../lib/web-push/surfaceFlag';

declare const self: ServiceWorkerGlobalScope;

/**
 * [INPUT]
 * - lib/web-push/pushTargetUrl (POS: Web Push click-through URL sanitization and client focus routing)
 * - Push payload JSON from WebPushDispatcher (`title`, `body`, `url`, `mobile_url`)
 * - lib/web-push/surfaceFlag (POS: which surface subscribed on this device, so the mobile surface takes `mobile_url`)
 *
 * [OUTPUT]
 * - Web Push notification display + notificationclick focus / navigate / open
 * - Immediate takeover of open tabs; every Cache Storage entry is dropped on activation
 *
 * [POS]
 * Web Push service worker, registered at `/sw.js` with the default scope. It has no fetch handler and
 * keeps no caches: page loads and API calls always go to the network. A push on a phone that subscribed from the
 * paired-phone surface opens `mobile_url`; every other device opens `url`.
 */

self.addEventListener('install', (event: ExtendableEvent) => {
  event.waitUntil(self.skipWaiting());
});

/** This worker caches nothing, so whatever sits in Cache Storage under this origin is stale. */
async function clearCacheStorage(): Promise<void> {
  const names = await caches.keys();
  await Promise.allSettled(names.map((name) => caches.delete(name)));
}

self.addEventListener('activate', (event: ExtendableEvent) => {
  // Clearing is best effort: a storage error must not keep the worker from taking over.
  event.waitUntil(Promise.all([clearCacheStorage().catch(() => undefined), self.clients.claim()]));
});

interface PushPayload {
  title?: string;
  body?: string;
  url?: string;
  mobile_url?: string;
}

self.addEventListener('push', (event: PushEvent) => {
  if (!event.data) {
    return;
  }

  let payload: PushPayload = {};
  try {
    payload = event.data.json() as PushPayload;
  } catch {
    payload = { title: 'Myrm AI', body: event.data.text() };
  }

  const origin = self.location.origin;
  event.waitUntil(
    getMobilePushSurface().then((surface) => {
      const target = surface === 'mobile' && payload.mobile_url ? payload.mobile_url : payload.url || '/';
      const safeUrl = sanitizePushTargetUrl(target, origin);
      const chatId = chatIdFromPushPath(new URL(safeUrl, origin).pathname);
      const title = payload.title || 'Myrm AI';
      const options: NotificationOptions = {
        body: payload.body || '',
        icon: '/favicon-32.png',
        badge: '/favicon-32.png',
        data: { url: safeUrl },
        tag: chatId ? `myrm-${chatId}` : `myrm-${Date.now()}`,
      };
      return self.registration.showNotification(title, options);
    }),
  );
});

self.addEventListener('notificationclick', (event: NotificationEvent) => {
  event.notification.close();

  const origin = self.location.origin;
  const rawTargetUrl = (event.notification.data as { url?: string })?.url || '/';
  const targetUrl = sanitizePushTargetUrl(rawTargetUrl, origin);

  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then((clientList) => {
      for (const client of clientList) {
        const action = resolvePushClientFocusAction(client.url, targetUrl, origin);
        if (action === 'focus' && 'focus' in client) {
          return client.focus();
        }
        if (action === 'navigate' && 'navigate' in client) {
          return client.navigate(targetUrl);
        }
      }
      return self.clients.openWindow(targetUrl);
    }),
  );
});
