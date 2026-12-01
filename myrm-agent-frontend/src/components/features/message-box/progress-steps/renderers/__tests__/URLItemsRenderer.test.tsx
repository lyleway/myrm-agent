import React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen } from '@testing-library/react';
import URLItemsRenderer from '../URLItemsRenderer';

const { sendMessage, openPanel } = vi.hoisted(() => ({ sendMessage: vi.fn(), openPanel: vi.fn() }));

vi.mock('@/store/useChatStore', () => ({ default: { getState: () => ({ sendMessage }) } }));
vi.mock('@/store/useBrowserInspectorStore', () => ({ default: { getState: () => ({ openPanel }) } }));
vi.mock('@/components/primitives/carousel', () => {
  const Passthrough = ({ children }: { children?: React.ReactNode }) => <div>{children}</div>;
  return {
    Carousel: Passthrough,
    CarouselContent: Passthrough,
    CarouselItem: Passthrough,
    CarouselNext: () => null,
    CarouselPrevious: () => null,
  };
});

function renderUrls(urls: string[]) {
  return render(
    <URLItemsRenderer
      items={urls.map((url) => ({ url }))}
      messageId="msg-1"
      stepIndex={0}
      isCurrentStep={false}
      handleLinkClick={vi.fn()}
    />,
  );
}

afterEach(() => {
  vi.restoreAllMocks();
  sendMessage.mockClear();
  openPanel.mockClear();
});

describe('URLItemsRenderer', () => {
  it('shows a web address as its host and path and offers to browse it', () => {
    renderUrls(['https://www.example.com/docs/a?x=1']);

    expect(screen.getByText('example.com')).toBeInTheDocument();
    expect(screen.getByText('/docs/a?x=1')).toBeInTheDocument();

    fireEvent.click(screen.getByTitle('agentBrowse'));

    expect(sendMessage).toHaveBeenCalledOnce();
    expect(openPanel).toHaveBeenCalledOnce();
  });

  it.each(['nextjs.org/blog', "javascript:alert('https://example.com')", 'file:///tmp/a.txt'])(
    'shows %s verbatim, without a console warning and without offering to browse it',
    (value) => {
      const warn = vi.spyOn(console, 'warn').mockImplementation(() => undefined);

      renderUrls([value]);

      expect(screen.getByText(value)).toBeInTheDocument();
      expect(screen.queryByTitle('agentBrowse')).not.toBeInTheDocument();
      expect(warn).not.toHaveBeenCalled();
    },
  );

  it('renders a web address wrapped in whitespace that new URL cannot parse as plain text instead of throwing', () => {
    const value = 'https://example.com\u3000';

    renderUrls([value]);

    expect(screen.getByText(value, { normalizer: (text) => text })).toBeInTheDocument();
    expect(screen.queryByTitle('agentBrowse')).not.toBeInTheDocument();
  });
});
