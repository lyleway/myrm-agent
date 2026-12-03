/** @vitest-environment jsdom */
import { cleanup, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import type { MockLocale } from '@/test-utils/realIntl';

const intl = vi.hoisted(() => ({ locale: 'en' as MockLocale }));

vi.mock('next-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => intl.locale));

import type { BackgroundTask } from '@/services/background-tasks';
import { BackgroundTaskRow } from '../BackgroundTaskRow';

function failedShellTask(errorCategory: string): BackgroundTask {
  return {
    kind: 'shell',
    task_id: 'task-1',
    prompt: 'bun run build',
    status: 'failed',
    created_at: 1_790_000_000,
    completed_at: 1_790_000_060,
    result_preview: null,
    exit_code: 137,
    error_category: errorCategory,
  };
}

function renderRow(task: BackgroundTask) {
  return render(
    <BackgroundTaskRow
      task={task}
      allowSteer={false}
      allowShellInput={false}
      steerTaskId={null}
      shellInputTaskId={null}
      steerInput=""
      shellInput=""
      onSteerInputChange={vi.fn()}
      onShellInputChange={vi.fn()}
      onToggleSteer={vi.fn()}
      onToggleShellInput={vi.fn()}
      onSteer={vi.fn()}
      onShellInputSend={vi.fn()}
      onShellInputClose={vi.fn()}
      onPromptOptionSelect={vi.fn()}
      onCancel={vi.fn()}
      onStopLeftover={vi.fn()}
      onNavigateChat={vi.fn()}
    />,
  );
}

describe('BackgroundTaskRow error category', () => {
  afterEach(() => {
    cleanup();
    intl.locale = 'en';
  });

  it('shows the translated reason a failed shell task ended with', () => {
    renderRow(failedShellTask('oom_killed'));

    expect(screen.getByText('OOM Killed')).toBeInTheDocument();
    expect(screen.queryByText(/errorCategories/)).toBeNull();
  });

  it('follows the interface language', () => {
    intl.locale = 'zh';
    renderRow(failedShellTask('segfault'));

    expect(screen.getByText('段错误 (Segfault)')).toBeInTheDocument();
  });

  it('shows a category the language pack does not know as the server sent it', () => {
    renderRow(failedShellTask('brand_new_category'));

    expect(screen.getByText('brand_new_category')).toBeInTheDocument();
    expect(screen.queryByText(/errorCategories/)).toBeNull();
  });
});

function blockedVoiceTask(): BackgroundTask {
  return {
    kind: 'agent',
    task_id: 'task-2',
    prompt: 'run the long analysis',
    status: 'blocked',
    created_at: 1_790_000_000,
    completed_at: null,
    result_preview: null,
    chat_id: 'chat-1',
  };
}

describe('BackgroundTaskRow blocked task', () => {
  afterEach(() => {
    cleanup();
    intl.locale = 'en';
  });

  it('shows a task waiting for the user as blocked with its reason pointer, not as a failure or as running', () => {
    const { container } = renderRow(blockedVoiceTask());

    expect(screen.getByText('Blocked')).toBeInTheDocument();
    expect(screen.getByTestId('background-task-blocked-hint')).toHaveTextContent(
      'Stopped and waiting for you. The chat says why.',
    );
    expect(screen.queryByText('Failed')).toBeNull();
    // The spinner is the running style: a blocked task does not move.
    expect(container.querySelector('.animate-spin')).toBeNull();
    expect(container.querySelector('.text-amber-500')).not.toBeNull();
  });

  it('offers the way to the chat that holds the reason, and nothing that only a running task has', () => {
    renderRow(blockedVoiceTask());

    expect(screen.getByRole('button', { name: /Go to/ })).toBeInTheDocument();
    expect(screen.queryByTestId('background-task-cancel')).toBeNull();
  });

  it('follows the interface language', () => {
    intl.locale = 'zh';
    renderRow(blockedVoiceTask());

    expect(screen.getByText('已阻塞')).toBeInTheDocument();
    expect(screen.getByTestId('background-task-blocked-hint')).toHaveTextContent('已暂停，等你处理，原因见聊天消息。');
  });

  it('shows no blocked hint on a task in any other state', () => {
    renderRow({ ...blockedVoiceTask(), status: 'failed' });

    expect(screen.queryByTestId('background-task-blocked-hint')).toBeNull();
  });
});
