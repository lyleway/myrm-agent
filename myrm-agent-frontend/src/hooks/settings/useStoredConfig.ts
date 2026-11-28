'use client';

import { useEffect, useState } from 'react';
import { getConfigSyncManager, type ConfigKey, type ConfigValueMap } from '@/services/config';

/**
 * The stored value of a config key, once it is known: `undefined` while it is being read (and for good when it cannot be
 * read), `null` when nothing is stored.
 *
 * The sync manager fills its cache after the page has loaded (in the cloud, after the first screen), so a card that reads
 * the cache when it mounts can read "nothing" for a key that is stored, and its first edit then saves the defaults over
 * the stored settings. A card renders its form only from a value this hook has returned. `key` is fixed for the life of
 * the component.
 */
export function useStoredConfig<K extends ConfigKey>(key: K): ConfigValueMap[K] | null | undefined {
  const [stored, setStored] = useState<ConfigValueMap[K] | null | undefined>(undefined);

  useEffect(() => {
    let cancelled = false;
    const manager = getConfigSyncManager();
    void manager.ensureKeyLoaded(key).then((known) => {
      if (!cancelled && known) {
        setStored(manager.get(key));
      }
    });
    return () => {
      cancelled = true;
    };
  }, [key]);

  return stored;
}
