import { act, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { buildBuiltinActions } from '@/store/builtinActions';
import { expectDefined } from '@/test-utils/expectDefined';
import {
  mockChatState,
  mockConfigState,
  mockGetSessionAnalytics,
  mockIsMobile,
  renderIndicator,
  resetIndicatorKit,
} from './contextUsageIndicatorKit';

const showI18nToast = vi.hoisted(() => vi.fn());

vi.mock('@/services/i18nToastService', () => ({ showI18nToast }));

async function runContextCommand(): Promise<void> {
  const action = buildBuiltinActions().find((candidate) => candidate.name === 'context');
  expectDefined(action, '/context action');
  await act(async () => {
    await action.execute('/context');
  });
}

function expectNothingToOpenNotice(): void {
  expect(showI18nToast).toHaveBeenCalledExactlyOnceWith('commands.builtin.contextUnavailable', undefined, {
    type: 'info',
  });
}

describe('the /context command and the context usage ring', () => {
  beforeEach(resetIndicatorKit);

  it.each([
    ['desktop', false],
    ['mobile', true],
  ])('opens the strategy panel of the ring on screen from the focused message box (%s)', async (_layout, isMobile) => {
    const user = userEvent.setup();
    mockIsMobile.value = isMobile;
    render(<textarea aria-label="message" />);
    renderIndicator();
    await user.click(screen.getByRole('textbox', { name: 'message' }));

    await runContextCommand();

    // The panel takes focus from the message box and keeps it; focus leaving a popover would close it again.
    const panel = await screen.findByRole('dialog');
    await waitFor(() => expect(panel.contains(document.activeElement)).toBe(true));
    await waitFor(() => expect(screen.getByText('compaction')).toBeInTheDocument());
    expect(mockGetSessionAnalytics).toHaveBeenCalledWith('test-chat-123', false);
    expect(showI18nToast).not.toHaveBeenCalled();
  });

  it('says there is nothing to open while the setting hides the ring', async () => {
    mockConfigState.showContextUsage = false;
    renderIndicator();

    await runContextCommand();

    expectNothingToOpenNotice();
  });

  it('says there is nothing to open before a reply has used any context', async () => {
    mockChatState.messages = [];
    renderIndicator();

    await runContextCommand();

    expectNothingToOpenNotice();
  });

  it('says there is nothing to open once the ring is gone', async () => {
    const { unmount } = renderIndicator();
    unmount();

    await runContextCommand();

    expectNothingToOpenNotice();
  });
});
