// @vitest-environment jsdom
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import SubagentViewportTab from '../SubagentViewportTab';
import useBrowserInspectorStore from '@/store/useBrowserInspectorStore';
import useChatStore from '@/store/useChatStore';
import type { SubagentNode } from '@/store/chat/useSubagentStore';

const stableT = (key: string) => key;

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('sonner', () => {
  const dummy = vi.fn();
  return {
    toast: Object.assign(dummy, {
      info: vi.fn(),
      success: vi.fn(),
      error: vi.fn(),
      warning: vi.fn(),
      promise: vi.fn(),
      loading: vi.fn(),
      dismiss: vi.fn(),
      message: vi.fn(),
    }),
  };
});

function makeNode(partial: Partial<SubagentNode>): SubagentNode {
  return {
    task_id: 'subtask-12345678',
    parent_task_id: '',
    agent_type: 'researcher',
    description: 'Researching web',
    status: 'running',
    progress: 50,
    stream: [],
    ...partial,
  };
}

describe('SubagentViewportTab', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    useBrowserInspectorStore.getState().reset();
    useChatStore.setState({ chatId: 'chat-42' });
  });

  it('renders placeholder card when subagent is text/code only without browser snapshots', () => {
    const node = makeNode({
      agent_type: 'coder',
      description: 'Writing python code',
      stream: [
        {
          kind: 'tool',
          text: 'Running bash command `ls`',
          timestamp: Date.now(),
        },
      ],
    });

    render(<SubagentViewportTab node={node} chatId="chat-42" />);

    expect(screen.getByTestId('subagent-viewport-empty')).toBeDefined();
    expect(screen.getByText('viewportEmptyTitle')).toBeDefined();
  });

  it('opens the desktop view-only when clicking the peek button in the placeholder card', () => {
    const dispatchSpy = vi.spyOn(window, 'dispatchEvent');
    const node = makeNode({});

    render(<SubagentViewportTab node={node} chatId="chat-42" />);

    const openBtn = screen.getByTestId('subagent-viewport-open-desktop-btn');
    fireEvent.click(openBtn);

    expect(dispatchSpy).toHaveBeenCalledTimes(1);
    const event = dispatchSpy.mock.calls[0][0] as CustomEvent;
    expect(event.type).toBe('open_visual_desktop');
    expect(event.detail).toEqual({ takeover: false });
  });

  it('renders active viewport when subagent stream contains screenshot base64 json', () => {
    const node = makeNode({
      stream: [
        {
          kind: 'tool',
          text: JSON.stringify({
            url: 'https://news.ycombinator.com',
            title: 'Hacker News',
            screenshot_base64:
              'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==',
          }),
          timestamp: Date.now(),
        },
      ],
    });

    render(<SubagentViewportTab node={node} chatId="chat-42" />);

    expect(screen.getByTestId('subagent-viewport-active')).toBeDefined();
    expect(screen.getByText('https://news.ycombinator.com')).toBeDefined();
    expect(screen.getByText('viewportSnapshot')).toBeDefined();

    const img = screen.getByAltText('Hacker News') as HTMLImageElement;
    expect(img.src).toContain('data:image/png;base64');
  });

  it('opens the desktop and takes control when the takeover button is clicked in the active viewport', () => {
    const dispatchSpy = vi.spyOn(window, 'dispatchEvent');
    const node = makeNode({
      stream: [
        {
          kind: 'tool',
          text: JSON.stringify({
            url: 'https://example.com',
            screenshot: 'test_base64_data_12345678901234567890',
          }),
          timestamp: Date.now(),
        },
      ],
    });

    render(<SubagentViewportTab node={node} chatId="chat-42" />);

    const takeoverBtn = screen.getByTestId('subagent-viewport-takeover-btn');
    fireEvent.click(takeoverBtn);

    expect(dispatchSpy).toHaveBeenCalledTimes(1);
    const event = dispatchSpy.mock.calls[0][0] as CustomEvent;
    expect(event.type).toBe('open_visual_desktop');
    expect(event.detail).toEqual({ takeover: true });
  });

  it('falls back to scoped browser inspector view when subagent is running browser tools', () => {
    useBrowserInspectorStore.setState({
      isBrowserActive: true,
      viewData: {
        screenshotBase64: 'scoped_live_screen',
        mimeType: 'image/png',
        refs: {},
        pageUrl: 'https://sandbox.internal/dashboard',
        pageTitle: 'Sandbox Live App',
        viewportWidth: 1280,
        viewportHeight: 720,
        sourceChatId: 'chat-42',
        isTurnView: true,
        updatedAt: Date.now(),
      },
    });

    const node = makeNode({
      agent_type: 'browser-navigator',
      last_tool: 'browser_click',
    });

    render(<SubagentViewportTab node={node} chatId="chat-42" />);

    expect(screen.getByTestId('subagent-viewport-active')).toBeDefined();
    expect(screen.getByText('viewportLive')).toBeDefined();
    expect(screen.getByText('https://sandbox.internal/dashboard')).toBeDefined();
  });

  it('enters zoom mode on click and exits zoom mode when Escape key is pressed', () => {
    const node = makeNode({
      stream: [
        {
          kind: 'tool',
          text: JSON.stringify({
            url: 'https://example.com',
            screenshot: 'test_base64_data_12345678901234567890',
          }),
          timestamp: Date.now(),
        },
      ],
    });

    render(<SubagentViewportTab node={node} chatId="chat-42" />);

    const zoomBtn = screen.getByTitle('viewportFullscreen');
    fireEvent.click(zoomBtn);

    expect(screen.getByText('viewportExitZoom')).toBeDefined();

    // Press Escape key
    fireEvent.keyDown(window, { key: 'Escape' });

    expect(screen.queryByText('viewportExitZoom')).toBeNull();
  });

  it('exits zoom mode when clicking the backdrop, but keeps zoom when clicking the image', () => {
    const node = makeNode({
      stream: [
        {
          kind: 'tool',
          text: JSON.stringify({
            url: 'https://example.com',
            screenshot: 'test_base64_data_12345678901234567890',
          }),
          timestamp: Date.now(),
        },
      ],
    });

    render(<SubagentViewportTab node={node} chatId="chat-42" />);

    const zoomBtn = screen.getByTitle('viewportFullscreen');
    fireEvent.click(zoomBtn);

    expect(screen.getByText('viewportExitZoom')).toBeDefined();

    // Clicking the image directly does NOT exit zoom
    const img = screen.getByAltText('viewportPreviewAlt');
    fireEvent.click(img);
    expect(screen.getByText('viewportExitZoom')).toBeDefined();

    // Clicking the backdrop exits zoom
    const backdrop = screen.getByTestId('subagent-viewport-backdrop');
    fireEvent.click(backdrop);
    expect(screen.queryByText('viewportExitZoom')).toBeNull();
  });
});
