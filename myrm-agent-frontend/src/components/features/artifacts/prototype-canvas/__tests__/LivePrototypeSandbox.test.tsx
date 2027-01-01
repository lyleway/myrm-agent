import React, { act } from 'react';
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { LivePrototypeSandbox } from '../LivePrototypeSandbox';

const { loadPreviewTailwindAssetMock } = vi.hoisted(() => ({
  loadPreviewTailwindAssetMock: vi.fn(),
}));

vi.mock('../../preview-runtime/previewRuntimeAssets', () => ({
  loadPreviewTailwindAsset: loadPreviewTailwindAssetMock,
}));

describe('LivePrototypeSandbox', () => {
  beforeEach(() => {
    loadPreviewTailwindAssetMock.mockReset();
    loadPreviewTailwindAssetMock.mockResolvedValue('/* local tailwind browser */');
  });

  it('renders sandboxed iframe with strict sandbox policy and no allow-same-origin', async () => {
    const { container } = render(
      <LivePrototypeSandbox
        content="<div class='card'>Prototype Card</div>"
        viewport="desktop"
        isAnnotating={false}
      />
    );
    await act(async () => {
      await Promise.resolve();
    });

    const iframe = container.querySelector('iframe');
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute('sandbox')).toBe('allow-scripts allow-forms');
    expect(iframe?.getAttribute('sandbox')).not.toContain('allow-same-origin');
    expect(screen.getByTestId('prototype-frame-desktop')).toBeInTheDocument();
  });

  it('waits for the Tailwind asset before mounting the iframe', async () => {
    let resolveAsset: ((value: string) => void) | undefined;
    loadPreviewTailwindAssetMock.mockReturnValue(
      new Promise<string>((resolve) => {
        resolveAsset = resolve;
      }),
    );
    const { container } = render(
      <LivePrototypeSandbox content="<div>Prototype</div>" viewport="desktop" isAnnotating={false} />,
    );
    expect(container.querySelector('iframe')).toBeNull();
    expect(screen.getByTestId('prototype-frame-desktop')).toBeInTheDocument();

    await act(async () => {
      resolveAsset?.('/* local tailwind browser */');
      await Promise.resolve();
    });

    const iframe = container.querySelector('iframe');
    expect(iframe).not.toBeNull();
    expect(iframe?.getAttribute('srcdoc')).toContain('/* local tailwind browser */');
  });

  it('switches viewport frame container across tablet and mobile modes', async () => {
    const { rerender } = render(
      <LivePrototypeSandbox
        content="<button>Click</button>"
        viewport="tablet"
        isAnnotating={false}
      />
    );

    expect(screen.getByTestId('prototype-frame-tablet')).toBeInTheDocument();
    expect(screen.queryByTestId('prototype-frame-desktop')).toBeNull();

    rerender(
      <LivePrototypeSandbox
        content="<button>Click</button>"
        viewport="mobile"
        isAnnotating={false}
      />
    );

    expect(screen.getByTestId('prototype-frame-mobile')).toBeInTheDocument();
    expect(screen.queryByTestId('prototype-frame-tablet')).toBeNull();
  });

  it('dispatches onElementSelect when receiving MYRM_PROTOTYPE_PICK postMessage from sandbox', async () => {
    const onElementSelectMock = vi.fn();

    await act(async () => {
      render(
        <LivePrototypeSandbox
          content="<button class='submit-btn'>Submit</button>"
          viewport="desktop"
          isAnnotating={true}
          onElementSelect={onElementSelectMock}
        />
      );
      await Promise.resolve();
    });

    const iframe = screen.getByTestId('prototype-sandboxed-iframe') as HTMLIFrameElement;
    await act(async () => {
      window.dispatchEvent(
        new MessageEvent('message', {
          source: iframe.contentWindow,
          data: {
            type: 'MYRM_PROTOTYPE_PICK',
            tag: 'button',
            selector: '.submit-btn',
            rect: { x: 50, y: 100, width: 80, height: 32 },
          },
        })
      );
      await Promise.resolve();
    });

    expect(onElementSelectMock).toHaveBeenCalledTimes(1);
    expect(onElementSelectMock).toHaveBeenCalledWith({
      tag: 'button',
      selector: '.submit-btn',
      rect: { x: 50, y: 100, width: 80, height: 32 },
    });
  });

  it('ignores prototype pick messages from another window', async () => {
    const onElementSelectMock = vi.fn();
    await act(async () => {
      render(
        <LivePrototypeSandbox
          content="<button class='submit-btn'>Submit</button>"
          viewport="desktop"
          isAnnotating={true}
          onElementSelect={onElementSelectMock}
        />
      );
      await Promise.resolve();
    });

    await act(async () => {
      window.dispatchEvent(
        new MessageEvent('message', {
          source: window,
          data: {
            type: 'MYRM_PROTOTYPE_PICK',
            tag: 'button',
            selector: '.submit-btn',
            rect: { x: 50, y: 100, width: 80, height: 32 },
          },
        })
      );
      await Promise.resolve();
    });

    expect(onElementSelectMock).not.toHaveBeenCalled();
  });

  it('ignores irrelevant postMessage events gracefully', async () => {
    await act(async () => {
      render(
        <LivePrototypeSandbox
          content="<div>Empty</div>"
          viewport="desktop"
          isAnnotating={false}
        />
      );
      await Promise.resolve();
    });

    await act(async () => {
      window.dispatchEvent(
        new MessageEvent('message', {
          data: {
            type: 'SOME_OTHER_EVENT',
          },
        })
      );
      await Promise.resolve();
    });
  });

  it('uses local Tailwind, inline-safe CSP without eval and no external CDN', async () => {
    const { container } = render(
      <LivePrototypeSandbox
        content={'<div class="bg-indigo-500/20 grid-cols-5">Card</div><button onclick="window.x=1">Go</button>'}
        viewport="desktop"
        isAnnotating={false}
      />
    );
    await act(async () => {
      await Promise.resolve();
    });

    const iframe = container.querySelector('iframe');
    const srcDoc = iframe?.getAttribute('srcdoc') ?? '';
    expect(srcDoc).toContain('/* local tailwind browser */');
    expect(srcDoc).toContain('Content-Security-Policy');
    expect(srcDoc).toContain("default-src 'none'");
    expect(srcDoc).toContain("connect-src 'none'");
    expect(srcDoc).toContain("script-src 'unsafe-inline' blob:");
    expect(srcDoc).not.toContain('unsafe-eval');
    expect(srcDoc).toContain('<button onclick="window.x=1">Go</button>');
    expect(srcDoc).toContain('.myrm-pick-hover { outline: 2px dashed #3b82f6 !important;');
    expect(srcDoc).toContain('no-referrer');
    expect(srcDoc).not.toContain('cdn.tailwindcss.com');
    expect(iframe?.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(loadPreviewTailwindAssetMock).toHaveBeenCalledTimes(1);
  });
});
