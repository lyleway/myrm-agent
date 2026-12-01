/**
 * Stream handlers against the real (immutable) chat store.
 *
 * A sent turn hands its stream the store as it was before the turn; the turn's own assistant message only enters
 * the store through the stream's setMessages. A handler that reads message state from that start-of-turn snapshot
 * therefore never finds the running turn's message and silently does nothing, which hand-built mutable test states
 * cannot reveal. Every case here streams a whole turn through the real store.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';

import en from '../../../../locales/en.json';
import zh from '../../../../locales/zh.json';
import useChatStore from '@/store/useChatStore';
import { AdaptiveScheduler } from '../adaptiveScheduler';
import { handleMessageStream, type StreamHandlerActions, type StreamHandlerState } from '../messageStreamHandler';
import { settleStoppedRun } from '../messageUtils';
import { AgentEventType, type AgentStreamEvent, type Message, type ProgressItem } from '../types';

const processSuggestions = vi.hoisted(() => vi.fn(async () => undefined));
// The locale the reader sees: empty means no translation is installed, so every key resolves to its fallback.
const locale = vi.hoisted(() => ({ messages: {} as Record<string, string> }));

vi.mock('@/services/i18nToastService', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/i18nToastService')>()),
  translateI18nKey: (key: string, fallback: string = key) => locale.messages[key] ?? fallback,
}));

// A finished turn also notifies, plays its sound and refreshes the workspace; none of that is under test here.
vi.mock('@/services/notification', () => ({ notificationService: { notify: vi.fn() } }));
vi.mock('@/lib/utils/completionSound', () => ({
  playCompletionSound: vi.fn(() => false),
  dispatchPetSurfaceAwayCompletion: vi.fn(),
}));
vi.mock('@/lib/progression/tryMarkMilestone', () => ({ tryMarkMilestone: vi.fn() }));
vi.mock('@/services/chat', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/services/chat')>()),
  getChatDetail: vi.fn(async () => ({ chat: {} })),
}));

const MESSAGE_ID = 'assistant-live-store';
const CHAT_ID = 'chat-live-store';
const BATCH_ID = 'a1b2c3d4-e5f6-4789-a012-3456789abcde';

function stepEvent(toolName: string, toolCallId: string): AgentStreamEvent {
  return {
    type: AgentEventType.TASKS_STEPS,
    messageId: MESSAGE_ID,
    step_key: `${toolName}_tool`,
    tool_name: toolName,
    tool_call_id: toolCallId,
    data: [{ text: toolName }],
  };
}

function toolEnd(toolName: string, extra: Record<string, unknown> = {}): AgentStreamEvent {
  return { type: AgentEventType.TOOL_END, messageId: MESSAGE_ID, tool_name: toolName, ...extra } as AgentStreamEvent;
}

/** Streams `events` the way a sent turn does and returns the assistant message the store ends up holding. */
async function streamTurn(events: AgentStreamEvent[]): Promise<Message> {
  const before = useChatStore.getState();
  const state: StreamHandlerState = {
    chatId: CHAT_ID,
    messages: before.messages,
    messageAppeared: false,
    loading: true,
    scheduler: new AdaptiveScheduler(),
  };
  const actions: StreamHandlerActions = {
    setMessages: (updater) => useChatStore.setState((draft) => updater(draft)),
    setMessageAppeared: () => undefined,
    setLoading: () => undefined,
    _processSuggestions: processSuggestions,
    scheduleAutoSave: () => undefined,
  };

  let turn = { added: false, recievedMessage: '' };
  for (const event of events) {
    turn = await handleMessageStream(event, '', undefined, turn.added, turn.recievedMessage, state, actions);
  }
  return useChatStore.getState().messages[0];
}

async function lastStep(events: AgentStreamEvent[]): Promise<ProgressItem> {
  const steps = (await streamTurn(events)).progressSteps ?? [];
  return steps[steps.length - 1];
}

describe('stream handlers write through the live store', () => {
  beforeEach(() => {
    useChatStore.setState({ chatId: CHAT_ID, messages: [] });
    processSuggestions.mockClear();
    locale.messages = {};
  });

  describe('tool_end', () => {
    it('links the committed skill_manage batch to the step that saved the skill', async () => {
      const step = await lastStep([
        stepEvent('skill_manage_tool', 'call-1'),
        toolEnd('skill_manage_tool', { skill_mutation_batch_id: BATCH_ID }),
      ]);

      expect(step.skill_mutation_batch_id).toBe(BATCH_ID);
    });

    it('marks the finished step successful with its duration', async () => {
      const step = await lastStep([
        stepEvent('file_read_tool', 'call-1'),
        toolEnd('file_read_tool', { duration_ms: 42 }),
      ]);

      expect(step).toMatchObject({ duration_ms: 42, status: 'success' });
    });

    it('turns a kanban task the board refused into a failed step', async () => {
      const step = await lastStep([
        stepEvent('kanban_add_task', 'call-1'),
        toolEnd('kanban_add_task', { duration_ms: 5, result: JSON.stringify({ error: ' no such board ' }) }),
      ]);

      expect(step).toMatchObject({ status: 'error', error: 'no such board' });
    });

    it('records the kanban task a successful call created', async () => {
      const task = { task_id: 't-1', board_id: 'b-1', title: 'Ship it' };
      const message = await streamTurn([
        stepEvent('kanban_add_task', 'call-1'),
        toolEnd('kanban_add_task', { result: { status: 'added', task } }),
      ]);

      expect(message.metadata?.kanban_tasks_created).toEqual([task]);
    });

    describe('media tools register what they produced', () => {
      const started = (...ids: string[]) =>
        JSON.stringify({ tasks: ids.map((task_id) => ({ task_id, task_type: 'image_generate', status: 'pending' })) });

      it('registers one entry per task an image call started', async () => {
        const message = await streamTurn([
          stepEvent('image_tool', 'call-1'),
          toolEnd('image_tool', { result: started('img-1', 'img-2') }),
        ]);

        expect(message.metadata?.media_generated).toEqual([
          { kind: 'image', task_id: 'img-1' },
          { kind: 'image', task_id: 'img-2' },
        ]);
      });

      it('registers the stored audio of a speech call from an object result too', async () => {
        const message = await streamTurn([
          stepEvent('tts_generate', 'call-1'),
          toolEnd('tts_generate', {
            result: {
              status: 'success',
              audio_url: 'media://media_speech',
              model: 'eleven_multilingual_v2',
              duration_seconds: 2,
            },
          }),
        ]);

        expect(message.metadata?.media_generated).toEqual([
          { kind: 'tts', media: 'media://media_speech', model: 'eleven_multilingual_v2', duration_seconds: 2 },
        ]);
      });

      it('keeps the entries of every media call in the turn and never repeats one', async () => {
        const message = await streamTurn([
          stepEvent('image_tool', 'call-1'),
          toolEnd('image_tool', { result: started('img-1') }),
          stepEvent('video_tool', 'call-2'),
          toolEnd('video_tool', { result: JSON.stringify({ tasks: [{ task_id: 'vid-1' }] }) }),
          toolEnd('image_tool', { result: started('img-1') }),
        ]);

        expect(message.metadata?.media_generated).toEqual([
          { kind: 'image', task_id: 'img-1' },
          { kind: 'video', task_id: 'vid-1' },
        ]);
      });

      it.each([
        ['a status lookup', 'image_tool', { task_id: 'img-1', status: 'succeeded', result: { images: [] } }],
        ['an error', 'video_tool', { error: 'Task store unavailable' }],
        ['a result that is not JSON', 'image_tool', 'plain text'],
        ['another tool with the same shape', 'web_search_tool', { tasks: [{ task_id: 'x' }] }],
      ])('registers nothing for %s', async (_label, toolName, result) => {
        const message = await streamTurn([
          stepEvent(toolName, 'call-1'),
          toolEnd(toolName, { result: typeof result === 'string' ? result : JSON.stringify(result) }),
        ]);

        expect(message.metadata?.media_generated).toBeUndefined();
      });
    });

    it('keeps the result of a cron job the call scheduled', async () => {
      const result = { status: 'success', job_id: 'job-1' };
      const message = await streamTurn([
        stepEvent('cron_manage_tool', 'call-1'),
        toolEnd('cron_manage_tool', { result: JSON.stringify(result) }),
      ]);

      expect(message.metadata?.cron_job_result).toEqual(result);
    });

    it('collects the memories a recall cited', async () => {
      const message = await streamTurn([
        stepEvent('memory_recall_tool', 'call-1'),
        toolEnd('memory_recall_tool', { duration_ms: 1, cited_memory_ids: ['mem-1', 'mem-1'] }),
      ]);

      expect(message.citedMemoryIds).toEqual(['mem-1']);
    });

    it('attaches the view of an MCP app tool', async () => {
      const message = await streamTurn([
        stepEvent('mcp_chart_tool', 'call-1'),
        toolEnd('mcp_chart_tool', { mcp_app: { resource_uri: 'ui://chart', server_name: 'charts' } }),
      ]);

      expect(message.mcpApps).toEqual([
        {
          resourceUri: 'ui://chart',
          serverName: 'charts',
          structuredContent: undefined,
          toolName: 'mcp_chart_tool',
          credentialOwner: undefined,
        },
      ]);
    });

    it('keeps the credential owner an MCP app view names, so its resource is read through the same session', async () => {
      const message = await streamTurn([
        stepEvent('mcp_chart_tool', 'call-1'),
        toolEnd('mcp_chart_tool', {
          mcp_app: { resource_uri: 'ui://chart', server_name: 'charts', credential_owner: 'agent-1' },
        }),
      ]);

      expect(message.mcpApps?.[0]?.credentialOwner).toBe('agent-1');
    });
  });

  it('tool_failure marks the step failed with the error and its fault side', async () => {
    const step = await lastStep([
      stepEvent('bash_code_execute_tool', 'call-1'),
      {
        type: AgentEventType.TOOL_FAILURE,
        messageId: MESSAGE_ID,
        tool_name: 'bash_code_execute_tool',
        error: 'exit 1',
        fault_side: 'tool',
        duration_ms: 7,
      },
    ]);

    expect(step).toMatchObject({ status: 'error', error: 'exit 1', fault_side: 'tool', duration_ms: 7 });
  });

  it('tool_cancelled marks the step as cancelled with the reason', async () => {
    const step = await lastStep([
      stepEvent('bash_code_execute_tool', 'call-1'),
      {
        type: AgentEventType.TOOL_CANCELLED,
        messageId: MESSAGE_ID,
        tool_name: 'bash_code_execute_tool',
        error: 'cancelled',
        cancel_reason: 'user_cancelled',
      },
    ]);

    expect(step).toMatchObject({ status: 'warning', error: 'Cancelled by user' });
  });

  describe('tool_cancelled copy follows the reader language', () => {
    const cancelled = (cancelReason?: string): AgentStreamEvent[] => [
      stepEvent('bash_code_execute_tool', 'call-1'),
      {
        type: AgentEventType.TOOL_CANCELLED,
        messageId: MESSAGE_ID,
        tool_name: 'bash_code_execute_tool',
        error: 'Tool execution was cancelled',
        cancel_reason: cancelReason,
      },
    ];

    it.each([
      ['user_cancelled', 'progressSteps.cancelledByUser', '已由用户取消'],
      ['timeout', 'progressSteps.cancelledTimeout', '已取消（超时）'],
      ['session_ended', 'progressSteps.cancelledSessionEnded', '已取消（会话已结束）'],
      ['unknown', 'progressSteps.cancelledDefault', '工具调用已取消'],
      [undefined, 'progressSteps.cancelledDefault', '工具调用已取消'],
    ])('reason %s reads %s from the locale', async (cancelReason, key, text) => {
      locale.messages = { [key]: text };

      const step = await lastStep(cancelled(cancelReason));

      expect(step).toMatchObject({ status: 'warning', error: text });
    });

    it('a reason named like an Object member still reads as the default copy', async () => {
      locale.messages = { 'progressSteps.cancelledDefault': '工具调用已取消' };

      const step = await lastStep(cancelled('constructor'));

      expect(step.error).toBe('工具调用已取消');
    });
  });

  describe('agent_cancelled copy follows the reader language', () => {
    const stoppedRun = (data: unknown): AgentStreamEvent[] => [
      stepEvent('bash_code_execute_tool', 'call-1'),
      { type: AgentEventType.AGENT_CANCELLED, messageId: MESSAGE_ID, data } as AgentStreamEvent,
    ];

    it.each([
      ['en', en],
      ['zh', zh],
    ])('%s: a user Stop and a forced end each read their own shipped words', async (_language, shipped) => {
      const { runCancelled, runTerminated } = shipped.progressSteps;
      locale.messages = { 'progressSteps.runCancelled': runCancelled, 'progressSteps.runTerminated': runTerminated };

      const stopped = await lastStep(stoppedRun({ reason: 'user_cancelled' }));
      useChatStore.setState({ chatId: CHAT_ID, messages: [] });
      const forced = await lastStep(stoppedRun({ reason: 'estop' }));

      expect(stopped).toMatchObject({
        step_key: 'agent_cancelled',
        status: 'cancelled',
        items: [{ text: runCancelled }],
      });
      expect(forced).toMatchObject({ status: 'cancelled', items: [{ text: runTerminated }] });
    });

    it.each([
      ['a text payload from the harness event', 'Cancelled after 3 nodes'],
      ['no payload', undefined],
    ])('%s reads as a user Stop', async (_name, data) => {
      locale.messages = { 'progressSteps.runCancelled': '已取消' };

      const step = await lastStep(stoppedRun(data));

      expect(step.items).toEqual([{ text: '已取消' }]);
    });

    it('reads English before any translation is installed', async () => {
      const step = await lastStep(stoppedRun({ reason: 'timeout' }));

      expect(step.items).toEqual([{ text: 'Terminated' }]);
    });
  });

  describe('a cancelled run carries one cancelled step', () => {
    const cancelEvent = (reason: string): AgentStreamEvent =>
      ({ type: AgentEventType.AGENT_CANCELLED, messageId: MESSAGE_ID, data: { reason } }) as AgentStreamEvent;
    const cancelledSteps = (message: Message) =>
      (message.progressSteps ?? []).filter((step) => step.step_key === 'agent_cancelled');

    it('a cancel event repeated on one run leaves a single cancelled step', async () => {
      const message = await streamTurn([
        stepEvent('bash_code_execute_tool', 'call-1'),
        cancelEvent('user_cancelled'),
        cancelEvent('estop'),
      ]);

      expect(cancelledSteps(message)).toHaveLength(1);
    });

    it('the cancel event of the server adds no second step to a run the user already stopped locally', async () => {
      await streamTurn([stepEvent('bash_code_execute_tool', 'call-1')]);
      useChatStore.setState((draft) => {
        draft.messages = settleStoppedRun(draft.messages, MESSAGE_ID);
      });

      const message = await streamTurn([cancelEvent('user_cancelled')]);

      expect(cancelledSteps(message)).toHaveLength(1);
      expect(message.completionStatus).toBe('cancelled');
    });
  });

  it('tool_stdout_chunk streams terminal output into the step', async () => {
    const stdoutChunk = (data: string): AgentStreamEvent => ({
      type: AgentEventType.TOOL_STDOUT_CHUNK,
      messageId: MESSAGE_ID,
      data,
    });

    const step = await lastStep([
      stepEvent('bash_code_execute_tool', 'call-1'),
      stdoutChunk('line 1\n'),
      stdoutChunk('line 2'),
    ]);

    expect(step.stdout).toBe('line 1\nline 2');
  });

  it('tool_evicted_ref files the stored output on the step that produced it', async () => {
    const message = await streamTurn([
      stepEvent('bash_code_execute_tool', 'call-1'),
      stepEvent('file_read_tool', 'call-2'),
      {
        type: AgentEventType.TOOL_EVICTED_REF,
        messageId: MESSAGE_ID,
        data: { evicted_ref: 'output_1.txt', tool_call_id: 'call-1', stored_chars: 4096 },
      },
    ]);
    const [producer, newest] = message.progressSteps ?? [];

    expect(producer).toMatchObject({ evicted_file_ref: 'output_1.txt', evicted_stored_chars: 4096 });
    expect(newest.evicted_file_ref).toBeUndefined();
  });

  it('tool_image_output attaches the image to the message', async () => {
    const message = await streamTurn([
      stepEvent('image_tool', 'call-1'),
      {
        type: AgentEventType.TOOL_IMAGE_OUTPUT,
        messageId: MESSAGE_ID,
        tool_name: 'image_tool',
        data: { url: 'https://example.com/chart.png', mime_type: 'image/png' },
      },
    ]);

    expect(message.toolImages).toEqual([
      { url: 'https://example.com/chart.png', mimeType: 'image/png', toolName: 'image_tool' },
    ]);
  });

  it('file_mutation_failed lists the files the turn could not write', async () => {
    const files = [{ path: 'notes.md', tool: 'file_write_tool', error_preview: 'read-only' }];
    const message = await streamTurn([
      stepEvent('file_write_tool', 'call-1'),
      { type: AgentEventType.FILE_MUTATION_FAILED, messageId: MESSAGE_ID, data: { files } },
    ]);

    expect(message.fileMutationFailures).toEqual(files);
  });

  it('message_end hands the finished answer to the follow-up suggestions', async () => {
    await streamTurn([
      stepEvent('file_read_tool', 'call-1'),
      { type: AgentEventType.MESSAGE, messageId: MESSAGE_ID, data: 'The answer.' },
      { type: AgentEventType.MESSAGE_END, messageId: MESSAGE_ID },
    ]);

    await vi.waitFor(() => expect(processSuggestions).toHaveBeenCalledTimes(1));
    expect(processSuggestions).toHaveBeenCalledWith(
      expect.objectContaining({ messageId: MESSAGE_ID, role: 'assistant', content: 'The answer.' }),
    );
  });
});
