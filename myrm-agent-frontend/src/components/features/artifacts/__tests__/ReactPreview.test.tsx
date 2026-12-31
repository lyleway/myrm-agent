/** @vitest-environment jsdom */
import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { clearPreviewRuntimeAssetsCache } from '../preview-runtime/previewRuntimeAssets';

vi.mock('use-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));

import ReactPreview from '../ReactPreview';

function stubRuntimeFetch() {
  const fetchMock = vi.fn(async (url: string) => {
    if (url.endsWith('react-preview-runtime.js')) {
      return new Response('/* offline runtime */', { status: 200 });
    }
    return new Response('/* offline tailwind */', { status: 200 });
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

describe('ReactPreview offline runtime', () => {
  beforeEach(() => {
    clearPreviewRuntimeAssetsCache();
  });

  afterEach(() => {
    clearPreviewRuntimeAssetsCache();
    vi.unstubAllGlobals();
  });

  it('shows the non-React notice for plain code without loading assets', () => {
    const fetchMock = stubRuntimeFetch();
    render(<ReactPreview code="export const value = 1;" filename="value.ts" />);

    expect(screen.getByText('Not React Code')).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('fails closed and guides to Skill sandbox for dependencies outside the offline whitelist', () => {
    const fetchMock = stubRuntimeFetch();
    render(
      <ReactPreview
        code={`import React from 'react';\nimport axios from 'axios';\nexport default function App() { return <div>{String(axios)}</div>; }`}
        filename="App.tsx"
      />,
    );

    expect(screen.getByText('Unsupported library: axios')).toBeInTheDocument();
    expect(screen.getByText(/Skill sandbox/)).toBeInTheDocument();
    expect(fetchMock).not.toHaveBeenCalled();
  });

  it('renders whitelisted code in a non-same-origin CSP sandbox after loading local assets', async () => {
    const fetchMock = stubRuntimeFetch();
    render(
      <ReactPreview
        code={`import React from 'react';\nimport { Play } from 'lucide-react';\nexport default function App() { return <button className="bg-indigo-500/20"><Play size={16} />Go</button>; }`}
        filename="App.tsx"
      />,
    );

    const iframe = await screen.findByTestId('react-preview-iframe');
    expect(iframe.getAttribute('sandbox')).toBe('allow-scripts');
    expect(iframe.getAttribute('referrerpolicy')).toBe('no-referrer');
    const srcDoc = iframe.getAttribute('srcdoc') ?? '';
    expect(srcDoc).toContain('Content-Security-Policy');
    expect(srcDoc).toContain("default-src 'none'");
    expect(srcDoc).toContain("connect-src 'none'");
    expect(srcDoc).toContain('/* offline runtime */');
    expect(srcDoc).toContain('/* offline tailwind */');
    expect(srcDoc).toContain('lucide-react');
    expect(srcDoc).not.toContain('cdn.tailwindcss.com');
    expect(fetchMock).toHaveBeenCalledWith('/preview-runtime/react-preview-runtime.js', { cache: 'no-cache' });
  });

  it('clears a previous runtime error when the code or filename changes', async () => {
    stubRuntimeFetch();
    const badCode = `import React from 'react';\nexport default function App() { throw new Error('boom'); }`;
    const goodCode = `import React from 'react';\nexport default function App() { return <div>Recovered</div>; }`;
    const { rerender } = render(<ReactPreview code={badCode} filename="App.tsx" />);
    const iframe = (await screen.findByTestId('react-preview-iframe')) as HTMLIFrameElement;
    window.dispatchEvent(
      new MessageEvent('message', {
        source: iframe.contentWindow,
        data: { type: 'myrm-preview-error', message: 'boom from preview' },
      }),
    );

    expect(await screen.findByText('boom from preview')).toBeInTheDocument();

    rerender(<ReactPreview code={goodCode} filename="App.tsx" />);
    expect(await screen.findByTestId('react-preview-iframe')).toBeInTheDocument();
    expect(screen.queryByText('boom from preview')).toBeNull();

    rerender(<ReactPreview code={badCode} filename="App.tsx" />);
    expect(await screen.findByTestId('react-preview-iframe')).toBeInTheDocument();
    expect(screen.queryByText('boom from preview')).toBeNull();
  });

  it('passes dark mode into the preview document', async () => {
    stubRuntimeFetch();
    render(
      <ReactPreview
        code={`import React from 'react';\nexport default function App() { return <div>Dark</div>; }`}
        filename="App.tsx"
        isDarkMode
      />,
    );

    const iframe = await screen.findByTestId('react-preview-iframe');
    const srcDoc = iframe.getAttribute('srcdoc') ?? '';
    expect(srcDoc).toContain('<html class="dark">');
    expect(iframe.className).toContain('bg-slate-950');
  });
});
