/**
 * [INPUT]
 * - Browser IndexedDB API (same origin for the page and the Service Worker)
 *
 * [OUTPUT]
 * - setMobilePushSurface, getMobilePushSurface
 *
 * [POS]
 * Which surface subscribed for Web Push on this device (`mobile` for the paired-phone pages, absent for the desktop).
 * The page writes it on a successful mobile subscribe and the Service Worker reads it when a push arrives to choose
 * between `url` and `mobile_url`. Stored in IndexedDB because the worker drops every Cache Storage entry on activation.
 */

const DB_NAME = 'myrm-web-push';
const STORE_NAME = 'flags';
const SURFACE_KEY = 'surface';

function openDb(): Promise<IDBDatabase | null> {
  if (typeof indexedDB === 'undefined') {
    return Promise.resolve(null);
  }
  return new Promise((resolve) => {
    let request: IDBOpenDBRequest;
    try {
      request = indexedDB.open(DB_NAME, 1);
    } catch {
      resolve(null);
      return;
    }
    request.onupgradeneeded = () => {
      const db = request.result;
      if (!db.objectStoreNames.contains(STORE_NAME)) {
        db.createObjectStore(STORE_NAME);
      }
    };
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => resolve(null);
  });
}

function runTransaction<T>(
  mode: IDBTransactionMode,
  action: (store: IDBObjectStore) => IDBRequest<T>,
): Promise<T | null> {
  return openDb().then(
    (db) =>
      new Promise<T | null>((resolve) => {
        if (!db) {
          resolve(null);
          return;
        }
        let request: IDBRequest<T>;
        try {
          const transaction = db.transaction(STORE_NAME, mode);
          request = action(transaction.objectStore(STORE_NAME));
          transaction.oncomplete = () => {
            db.close();
            resolve(request.result ?? null);
          };
          transaction.onerror = () => {
            db.close();
            resolve(null);
          };
          transaction.onabort = () => {
            db.close();
            resolve(null);
          };
        } catch {
          db.close();
          resolve(null);
        }
      }),
  );
}

/** Mark this device as a paired-phone surface for Web Push click routing. */
export async function setMobilePushSurface(): Promise<void> {
  await runTransaction('readwrite', (store) => store.put('mobile', SURFACE_KEY));
}

/** The stored surface (`mobile` on a paired phone), or `null` when none was written or storage is unavailable. */
export async function getMobilePushSurface(): Promise<string | null> {
  const value = await runTransaction<unknown>('readonly', (store) => store.get(SURFACE_KEY));
  return typeof value === 'string' ? value : null;
}
