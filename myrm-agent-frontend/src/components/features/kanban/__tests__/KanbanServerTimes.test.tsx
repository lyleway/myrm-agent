import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import type { KanbanTask } from '@/services/kanban';
import { KanbanTaskBlockedNotice } from '../KanbanTaskBlockedNotice';
import { formatDate, formatTime } from '../kanban-styles';

// The server stores UTC and sends the time of a task or event without an offset. 09:30 UTC is 17:30 in Asia/Shanghai
// (5:30 PM in a 12-hour locale); reading those digits as local time would show 09:30 / 9:30 AM instead.
const STAMPS = [
  '2026-11-30T09:30:00',
  '2026-11-30 09:30:00',
  '2026-11-30T09:30:00.000000',
  '2026-11-30T09:30:00Z',
  '2026-11-30T17:30:00+08:00',
];

function blockedTask(scheduledUntil: string): KanbanTask {
  return {
    task_id: 'task-1',
    board_id: 'board-1',
    title: 'Blocked until a time',
    description: '',
    status: 'blocked',
    priority: 'normal',
    retry_count: 0,
    max_retries: 3,
    consecutive_failures: 0,
    blocked_reason: 'Waiting for the reviewer',
    block_kind: 'scheduled',
    scheduled_until: scheduledUntil,
    result: '',
    error: '',
    metadata: {},
    extra_skill_ids: [],
    attachment_ids: [],
    attachments: [],
    dep_count: 0,
    children_total: 0,
    children_done: 0,
    comment_count: 0,
    created_at: '2026-11-30T00:00:00',
    updated_at: '2026-11-30T00:00:00',
  };
}

describe('kanban times the server sends as UTC without an offset', () => {
  beforeEach(() => {
    vi.stubEnv('TZ', 'Asia/Shanghai');
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it.each(STAMPS)('formatTime shows %s on the viewer clock', (stamp) => {
    expect(formatTime(stamp)).toMatch(/\b(17|05):30:00/);
  });

  it.each(STAMPS)('formatDate shows %s on the viewer clock', (stamp) => {
    expect(formatDate(stamp)).toMatch(/\b(17|05):30/);
  });

  it('shows the auto-unblock time of a scheduled task on the viewer clock', () => {
    render(<KanbanTaskBlockedNotice task={blockedTask('2026-11-30T09:30:00')} t={(key) => key} />);

    expect(screen.getByText(/autoUnblockAt: .*\b(17|5):30:00/)).toBeTruthy();
  });
});
