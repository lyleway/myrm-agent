import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';
import { makeMessages, openChat, probes, setUpChatTest, tearDownChatTest } from './chatMocks';
import Chat from '../Chat';
import { resolveProgressSteps } from '@/components/features/message-box/assistant-message/messagePayloads';
import type { Message } from '@/store/chat/types';
import useChatStore from '@/store/useChatStore';
import { CALL_IDS, hydratedApprovalChain } from './resumedToolStepsFixture';

const renderChat = () => render(<Chat loading={false} messageAppeared={false} />);

/** The call ids each row shows, comma-joined per row. */
const callsOfRows = (rows: Message[]): string[] =>
  rows.map((row) =>
    resolveProgressSteps(row)
      .flatMap((step) => step.tool_call_id ?? [])
      .join(','),
  );

describe('Chat lists a resumed approval chain with each call once', () => {
  beforeEach(() => {
    setUpChatTest();
  });

  afterEach(() => {
    tearDownChatTest();
  });

  it('hands the plain list the rows with every call in the last row that holds it', () => {
    openChat('chat-1', hydratedApprovalChain());
    renderChat();

    const boxes = screen.getAllByTestId('message-box');

    expect(boxes.map((box) => box.dataset.message)).toEqual([
      'r-approval-chain',
      'asst-1',
      'asst-2',
      'asst-3',
      'asst-4',
    ]);
    expect(boxes.map((box) => box.dataset.index)).toEqual(['0', '1', '2', '3', '4']);
    expect(boxes.map((box) => box.dataset.calls)).toEqual(['', '', CALL_IDS.a, CALL_IDS.b, CALL_IDS.c]);
  });

  it('hands the virtual list the same projection once the chat is long enough to switch to it', () => {
    const chain = hydratedApprovalChain();
    openChat('chat-1', [...makeMessages(18), ...chain]);
    renderChat();

    const shown = probes.virtual.lastMessages ?? [];

    expect(screen.getByTestId('virtual-list')).toHaveAttribute('data-count', '23');
    expect(shown.slice(18).map((row) => row.messageId)).toEqual(chain.map((row) => row.messageId));
    expect(callsOfRows(shown.slice(18))).toEqual(['', '', CALL_IDS.a, CALL_IDS.b, CALL_IDS.c]);
  });

  it('leaves the rows in the store as they were stored', () => {
    openChat('chat-1', hydratedApprovalChain());
    renderChat();

    expect(callsOfRows(useChatStore.getState().messages)).toEqual([
      '',
      CALL_IDS.a,
      `${CALL_IDS.a},${CALL_IDS.b}`,
      `${CALL_IDS.b},${CALL_IDS.c}`,
      CALL_IDS.c,
    ]);
  });
});
