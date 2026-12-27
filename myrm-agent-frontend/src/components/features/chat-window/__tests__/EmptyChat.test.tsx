/** @vitest-environment jsdom */
import { render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => {
  const stubModule = (testId: string) => async () => {
    const { createElement } = await import('react');
    return { default: () => createElement('div', { 'data-testid': testId }) };
  };
  return {
    stubModule,
    gates: {} as Record<string, boolean>,
    useChatTurnPrewarm: vi.fn(),
    messageInputProps: vi.fn(),
  };
});

vi.mock('@/store/useFeatureGateStore', () => ({
  useFeatureGateStore: (selector: (state: { isEnabled: (featureId: string) => boolean }) => unknown) =>
    selector({ isEnabled: (featureId) => mocks.gates[featureId] === true }),
}));
vi.mock('@/hooks/chat/useChatTurnPrewarm', () => ({
  useChatTurnPrewarm: (options: unknown) => mocks.useChatTurnPrewarm(options),
}));
vi.mock('../AgentIdentityChip', async () => {
  const { createElement } = await import('react');
  return {
    AgentIdentityChip: ({ variant }: { variant?: string }) =>
      createElement('div', { 'data-testid': 'agent-identity-chip', 'data-variant': variant }),
  };
});
vi.mock('../MessageInput', async () => {
  const { createElement } = await import('react');
  return {
    default: (props: object) => {
      mocks.messageInputProps(props);
      return createElement('div', { 'data-testid': 'message-input' });
    },
  };
});
vi.mock('../../companion/CompanionWidget', mocks.stubModule('companion-widget'));
vi.mock('../NoProviderBanner', mocks.stubModule('no-provider-banner'));
vi.mock('../IncognitoNotice', mocks.stubModule('incognito-notice'));
vi.mock('../agent-config-panel/AgentConfigPanel', mocks.stubModule('agent-config-panel'));
vi.mock('../SamplePrompts', mocks.stubModule('sample-prompts'));
vi.mock('../MigrationDiscoveryBanner', mocks.stubModule('migration-discovery-banner'));
vi.mock('../ResourcePressureBanner', mocks.stubModule('resource-pressure-banner'));
vi.mock('../UpdateNudgeBanner', mocks.stubModule('update-nudge-banner'));

import EmptyChat from '../EmptyChat';

const READING_ORDER = [
  'agent-identity-chip',
  'empty-chat-title',
  'no-provider-banner',
  'message-input',
  'incognito-notice',
  'resource-pressure-banner',
  'migration-discovery-banner',
  'update-nudge-banner',
  'sample-prompts',
  'agent-config-panel',
];

function expectBefore(earlier: HTMLElement, later: HTMLElement) {
  expect(earlier.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
}

describe('EmptyChat', () => {
  beforeEach(() => {
    mocks.gates = {};
    mocks.useChatTurnPrewarm.mockReset();
    mocks.messageInputProps.mockReset();
  });

  it('shows the agent identity chip, title, and every first-screen block in reading order', () => {
    render(<EmptyChat />);

    expect(screen.getByTestId('agent-identity-chip')).toHaveAttribute('data-variant', 'hero');
    expect(screen.getByTestId('empty-chat-title')).toHaveTextContent('researchBegins');
    const blocks = READING_ORDER.map((testId) => screen.getByTestId(testId));
    blocks.slice(1).forEach((block, index) => expectBefore(blocks[index], block));
  });

  it('adds the companion widget beside the composer only while its feature gate is on', () => {
    const closed = render(<EmptyChat />);
    expect(screen.queryByTestId('companion-widget')).toBeNull();
    closed.unmount();

    mocks.gates = { companion_mode: true };
    render(<EmptyChat />);
    expectBefore(screen.getByTestId('companion-widget'), screen.getByTestId('message-input'));
  });

  it('prewarms the first turn when it mounts and focuses the composer', () => {
    render(<EmptyChat />);

    expect(mocks.useChatTurnPrewarm).toHaveBeenCalledWith({ autoOnMount: true });
    expect(mocks.messageInputProps).toHaveBeenCalledWith({ loading: false, focusOnMount: true });
  });
});
