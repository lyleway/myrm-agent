
import { useEffect } from 'react';
import { useRouter } from '@/lib/router';
import useThemePackagePendingStore from '@/store/useThemePackagePendingStore';
import { takePendingWindowEvents } from '@/lib/desktop/windowLifecycle';

interface ThemePackageOpenPayload {
  filename: string;
  dataBase64: string;
}

function decodeThemePackageFile(payload: ThemePackageOpenPayload): File {
  const binary = atob(payload.dataBase64);
  const bytes = new Uint8Array(binary.length);
  for (let index = 0; index < binary.length; index += 1) {
    bytes[index] = binary.charCodeAt(index);
  }
  return new File([bytes], payload.filename, { type: 'application/zip' });
}

export function useThemePackageOpenListener(): void {
  const router = useRouter();
  const setPendingFile = useThemePackagePendingStore((state) => state.setPendingFile);

  useEffect(() => {
    const isTauri = typeof window !== 'undefined' && window.__TAURI_INTERNALS__ !== undefined;
    if (!isTauri) {
      return;
    }

    let disposed = false;
    const cleanup: { unlisten?: () => void } = {};

    const handlePayload = async (payload: ThemePackageOpenPayload) => {
      if (!payload?.dataBase64 || !payload.filename) {
        return;
      }
      try {
        const { getCurrentWindow } = await import('@tauri-apps/api/window');
        const appWindow = getCurrentWindow();
        await appWindow.show();
        await appWindow.unminimize();
        await appWindow.setFocus();
      } catch (error) {
        console.error('[ThemePackageOpenListener] Failed to focus window:', error);
      }
      if (disposed) {
        return;
      }
      setPendingFile(decodeThemePackageFile(payload));
      router.push('/settings/preferences');
    };

    const setup = async () => {
      try {
        const { listen } = await import('@tauri-apps/api/event');
        const dispose = await listen<ThemePackageOpenPayload>('theme-package-open', (event) => {
          void handlePayload(event.payload);
        });
        if (disposed) {
          dispose();
          return;
        }
        cleanup.unlisten = dispose;
        const pending = await takePendingWindowEvents(['theme-package-open']);
        for (const item of pending) {
          await handlePayload(item.payload as ThemePackageOpenPayload);
        }
      } catch (error) {
        console.error('[ThemePackageOpenListener] Failed to register handler:', error);
      }
    };

    void setup();

    return () => {
      disposed = true;
      cleanup.unlisten?.();
    };
  }, [router, setPendingFile]);
}
