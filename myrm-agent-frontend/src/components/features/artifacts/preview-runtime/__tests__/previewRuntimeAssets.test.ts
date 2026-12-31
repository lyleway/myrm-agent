import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  clearPreviewRuntimeAssetsCache,
  loadPreviewRuntimeAssets,
  loadPreviewTailwindAsset,
} from '../previewRuntimeAssets';

afterEach(() => {
  clearPreviewRuntimeAssetsCache();
  vi.unstubAllGlobals();
});

describe('loadPreviewRuntimeAssets', () => {
  it('loads both local assets once and caches the successful result', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('react-preview-runtime.js')) {
        return new Response('/* runtime */', { status: 200 });
      }
      return new Response('/* tailwind */', { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);

    const first = await loadPreviewRuntimeAssets();
    const second = await loadPreviewRuntimeAssets();

    expect(first).toEqual({ runtimeSource: '/* runtime */', tailwindSource: '/* tailwind */' });
    expect(second).toBe(first);
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      '/preview-runtime/react-preview-runtime.js',
      '/preview-runtime/tailwind-browser.js',
    ]);
    expect(fetchMock).toHaveBeenCalledWith('/preview-runtime/react-preview-runtime.js', { cache: 'no-cache' });
    expect(fetchMock).toHaveBeenCalledWith('/preview-runtime/tailwind-browser.js', { cache: 'no-cache' });
  });

  it('loads only Tailwind for prototypes and reuses it for the full runtime bundle', async () => {
    const fetchMock = vi.fn(async (url: string) => {
      if (url.endsWith('react-preview-runtime.js')) {
        return new Response('/* runtime */', { status: 200 });
      }
      return new Response('/* tailwind */', { status: 200 });
    });
    vi.stubGlobal('fetch', fetchMock);

    expect(await loadPreviewTailwindAsset()).toBe('/* tailwind */');
    expect(await loadPreviewTailwindAsset()).toBe('/* tailwind */');
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual(['/preview-runtime/tailwind-browser.js']);

    const assets = await loadPreviewRuntimeAssets();
    expect(assets).toEqual({ runtimeSource: '/* runtime */', tailwindSource: '/* tailwind */' });
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      '/preview-runtime/tailwind-browser.js',
      '/preview-runtime/react-preview-runtime.js',
    ]);
  });

  it('rejects unsafe inline script sequences and clears the cache for retry', async () => {
    const fetchMock = vi.fn(async () => new Response('x</script><script>evil()</script>', { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);

    await expect(loadPreviewRuntimeAssets()).rejects.toThrow('unsafe inline script');
    await expect(loadPreviewRuntimeAssets()).rejects.toThrow('unsafe inline script');
    expect(fetchMock).toHaveBeenCalledTimes(4);
  });

  it('fails closed when a local asset is missing', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('', { status: 404 })),
    );
    await expect(loadPreviewRuntimeAssets()).rejects.toThrow('Preview asset unavailable (404)');
  });
});
