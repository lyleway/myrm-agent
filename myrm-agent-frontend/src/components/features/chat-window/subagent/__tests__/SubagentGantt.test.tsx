// @vitest-environment jsdom
import { act, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { TreeNode } from '@/lib/utils/subagent/subagentTree';
import { MiniGantt } from '../SubagentGantt';

const stableT = (key: string) => key;

vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
}));

function makeNode(partial: Partial<TreeNode>): TreeNode {
  return {
    task_id: 'task-1',
    parent_task_id: '',
    agent_type: 'coder',
    description: 'Task',
    status: 'completed',
    progress: 100,
    children: [],
    ...partial,
  };
}

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('MiniGantt timer lifecycle', () => {
  it('does not start a timer while collapsed or when all spans are finished', () => {
    vi.useFakeTimers();
    const setIntervalSpy = vi.spyOn(window, 'setInterval');
    const completed = [
      makeNode({ task_id: 'a', startedAt: 1000, duration_seconds: 2 }),
      makeNode({ task_id: 'b', startedAt: 2000, duration_seconds: 3 }),
    ];
    render(<MiniGantt nodes={completed} />);
    expect(setIntervalSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('subagent-gantt-toggle'));
    expect(setIntervalSpy).not.toHaveBeenCalled();
  });

  it('starts only when expanded with a running/open-ended span and clears on collapse or completion', () => {
    vi.useFakeTimers();
    const setIntervalSpy = vi.spyOn(window, 'setInterval');
    const clearIntervalSpy = vi.spyOn(window, 'clearInterval');
    const running = [
      makeNode({ task_id: 'a', status: 'running', startedAt: 1000 }),
      makeNode({ task_id: 'b', status: 'completed', startedAt: 500, duration_seconds: 2 }),
    ];
    const { rerender, unmount } = render(<MiniGantt nodes={running} />);
    expect(setIntervalSpy).not.toHaveBeenCalled();

    fireEvent.click(screen.getByTestId('subagent-gantt-toggle'));
    expect(setIntervalSpy).toHaveBeenCalledTimes(1);
    expect(setIntervalSpy).toHaveBeenCalledWith(expect.any(Function), 1000);

    act(() => {
      vi.advanceTimersByTime(2000);
    });
    expect(screen.getByTestId('subagent-gantt')).toBeInTheDocument();

    const completed = [
      makeNode({ task_id: 'a', status: 'completed', startedAt: 1000, duration_seconds: 5 }),
      makeNode({ task_id: 'b', status: 'completed', startedAt: 500, duration_seconds: 2 }),
    ];
    rerender(<MiniGantt nodes={completed} />);
    expect(clearIntervalSpy).toHaveBeenCalledTimes(1);

    rerender(<MiniGantt nodes={running} />);
    expect(setIntervalSpy).toHaveBeenCalledTimes(2);
    unmount();
    expect(clearIntervalSpy).toHaveBeenCalledTimes(2);
  });

  it('does not render or schedule a timer for fewer than two spans', () => {
    vi.useFakeTimers();
    const setIntervalSpy = vi.spyOn(window, 'setInterval');
    const { container } = render(<MiniGantt nodes={[makeNode({ task_id: 'a', status: 'running', startedAt: 1000 })]} />);
    expect(container.firstChild).toBeNull();
    expect(setIntervalSpy).not.toHaveBeenCalled();
  });
});
