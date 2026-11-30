// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import type { CronJob } from '@/services/cron.types';

// One function for every call: a `t` that is new on each render would re-run anything that depends on it.
const stableT = (key: string): string => `cron.${key}`;

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@/services/cron', () => ({
  updateCronJob: vi.fn(),
}));

vi.mock('sonner', () => ({
  toast: { success: vi.fn(), error: vi.fn() },
}));

import { toast } from 'sonner';
import { updateCronJob } from '@/services/cron';
import {
  CooldownEditor,
  ExpiresAtEditor,
  MaxFiresEditor,
  RunRetentionEditor,
  SkipIfActiveEditor,
} from '../CronLimitEditors';

const HOUR_MS = 3_600_000;
const DAY_MS = 86_400_000;

// The job columns hold UTC and the REST routes send them without an offset (`2031-01-15T02:30:00`). An editor that
// shows those digits, or reads the typed text in another zone than it showed it in, moves the expiry by the viewer's
// offset on every save, so the cases that depend on the zone run in three of them. The clock is that of 02:30 UTC.
const ZONES = [
  ['Asia/Shanghai', '2031-01-15T10:30'],
  ['America/New_York', '2031-01-14T21:30'],
  ['UTC', '2031-01-15T02:30'],
] as const;
const WIRE_FORMS = ['2031-01-15T02:30:00', '2031-01-15T02:30:00Z', '2031-01-15T02:30:00+00:00'] as const;

const jobWith = (fields: Partial<CronJob>): CronJob =>
  ({ id: 'job-1', fire_count: 0, ...fields }) as unknown as CronJob;

const jobExpiringIn = (days: number): CronJob =>
  jobWith({ expires_at: new Date(Date.now() + days * DAY_MS).toISOString() });

const pad = (n: number): string => String(n).padStart(2, '0');

/** The text a datetime-local input holds for `date`, read in the browser's own zone. */
const typedAs = (date: Date): string =>
  `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(date.getHours())}:${pad(date.getMinutes())}`;

const timeInput = (container: HTMLElement): HTMLInputElement =>
  container.querySelector('input[type="datetime-local"]') as HTMLInputElement;
const numberInput = (): HTMLInputElement => screen.getByRole('spinbutton') as HTMLInputElement;
const toggle = (name: string): HTMLElement => screen.getByRole('switch', { name });
const saveButton = (): HTMLButtonElement => screen.getByRole('button', { name: 'cron.save' }) as HTMLButtonElement;

describe('ExpiresAtEditor', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  afterEach(() => {
    vi.unstubAllEnvs();
  });

  it('tells a time that has passed apart from a failed save, and never asks the backend', () => {
    const { container } = render(<ExpiresAtEditor job={jobExpiringIn(3)} onUpdated={vi.fn()} />);

    fireEvent.change(timeInput(container), { target: { value: typedAs(new Date(Date.now() - DAY_MS)) } });
    fireEvent.click(saveButton());

    expect(toast.error).toHaveBeenCalledWith('cron.expiresAtPast');
    expect(toast.error).not.toHaveBeenCalledWith('cron.actionFail');
    expect(updateCronJob).not.toHaveBeenCalled();
  });

  it('saves a time ahead as an instant and reports it', async () => {
    vi.mocked(updateCronJob).mockResolvedValue(jobExpiringIn(7));
    const onUpdated = vi.fn();
    const { container } = render(<ExpiresAtEditor job={jobExpiringIn(3)} onUpdated={onUpdated} />);
    const typed = typedAs(new Date(Date.now() + 7 * DAY_MS));

    fireEvent.change(timeInput(container), { target: { value: typed } });
    fireEvent.click(saveButton());

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('cron.expiresAtUpdated'));
    expect(updateCronJob).toHaveBeenCalledWith('job-1', { expires_at: new Date(typed).toISOString() });
    expect(onUpdated).toHaveBeenCalledTimes(1);
  });

  it('keeps the generic message for a save the backend refuses for another reason', async () => {
    vi.mocked(updateCronJob).mockRejectedValue(new Error('boom'));
    const onUpdated = vi.fn();
    const { container } = render(<ExpiresAtEditor job={jobExpiringIn(3)} onUpdated={onUpdated} />);

    fireEvent.change(timeInput(container), { target: { value: typedAs(new Date(Date.now() + 7 * DAY_MS)) } });
    fireEvent.click(saveButton());

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('cron.actionFail'));
    expect(onUpdated).not.toHaveBeenCalled();
  });

  it('removes the expiry of a task whose expiry has passed', async () => {
    vi.mocked(updateCronJob).mockResolvedValue(jobExpiringIn(0));
    render(<ExpiresAtEditor job={jobExpiringIn(-3)} onUpdated={vi.fn()} />);

    fireEvent.click(toggle('cron.expiresAtLabel'));

    await waitFor(() => expect(toast.success).toHaveBeenCalledWith('cron.expiresAtCleared'));
    expect(updateCronJob).toHaveBeenCalledWith('job-1', { expires_at: null });
  });

  describe.each(ZONES)('in %s', (zone, clock) => {
    beforeEach(() => {
      vi.stubEnv('TZ', zone);
    });

    it.each(WIRE_FORMS)('shows the expiry %s on the clock of the viewer', (stored) => {
      const { container } = render(<ExpiresAtEditor job={jobWith({ expires_at: stored })} onUpdated={vi.fn()} />);

      expect(timeInput(container).value).toBe(clock);
    });

    it('saves what it shows as the instant the task already has', async () => {
      vi.mocked(updateCronJob).mockResolvedValue(jobExpiringIn(7));
      render(<ExpiresAtEditor job={jobWith({ expires_at: '2031-01-15T02:30:00' })} onUpdated={vi.fn()} />);

      fireEvent.click(saveButton());

      await waitFor(() =>
        expect(updateCronJob).toHaveBeenCalledWith('job-1', { expires_at: '2031-01-15T02:30:00.000Z' }),
      );
    });

    it('does not refuse as passed an expiry that is still ahead when it is saved unchanged', async () => {
      vi.mocked(updateCronJob).mockResolvedValue(jobExpiringIn(1));
      // A whole minute, which is all the input holds, so what it shows is exactly what is stored.
      const ahead = new Date(Math.ceil((Date.now() + HOUR_MS) / 60_000) * 60_000);
      render(<ExpiresAtEditor job={jobWith({ expires_at: ahead.toISOString().slice(0, 19) })} onUpdated={vi.fn()} />);

      fireEvent.click(saveButton());

      await waitFor(() => expect(updateCronJob).toHaveBeenCalledWith('job-1', { expires_at: ahead.toISOString() }));
      expect(toast.error).not.toHaveBeenCalled();
    });
  });

  it('follows the task when the expiry is changed or removed elsewhere', () => {
    vi.stubEnv('TZ', 'Asia/Shanghai');
    const { container, rerender } = render(
      <ExpiresAtEditor job={jobWith({ expires_at: '2031-01-01T00:00:00' })} onUpdated={vi.fn()} />,
    );
    expect(timeInput(container).value).toBe('2031-01-01T08:00');

    rerender(<ExpiresAtEditor job={jobWith({ expires_at: '2032-06-15T08:30:00Z' })} onUpdated={vi.fn()} />);
    expect(timeInput(container).value).toBe('2032-06-15T16:30');

    rerender(<ExpiresAtEditor job={jobWith({ expires_at: null })} onUpdated={vi.fn()} />);
    expect(toggle('cron.expiresAtLabel').getAttribute('aria-checked')).toBe('false');
    expect(timeInput(container)).toBeNull();
  });

  it('keeps what the user typed while the task keeps the same expiry', () => {
    const job = jobWith({ expires_at: '2031-01-01T00:00:00Z' });
    const { container, rerender } = render(<ExpiresAtEditor job={job} onUpdated={vi.fn()} />);

    fireEvent.change(timeInput(container), { target: { value: '2035-05-05T05:05' } });
    rerender(<ExpiresAtEditor job={{ ...job }} onUpdated={vi.fn()} />);

    expect(timeInput(container).value).toBe('2035-05-05T05:05');
  });
});

describe('CooldownEditor', () => {
  it('follows the task, and keeps what the user typed while the task keeps the same cooldown', () => {
    const { rerender } = render(<CooldownEditor job={jobWith({ cooldown_seconds: 60 })} onUpdated={vi.fn()} />);
    expect(numberInput().value).toBe('60');

    fireEvent.change(numberInput(), { target: { value: '90' } });
    rerender(<CooldownEditor job={jobWith({ cooldown_seconds: 60 })} onUpdated={vi.fn()} />);
    expect(numberInput().value).toBe('90');

    rerender(<CooldownEditor job={jobWith({ cooldown_seconds: 120 })} onUpdated={vi.fn()} />);
    expect(numberInput().value).toBe('120');
  });
});

describe('MaxFiresEditor', () => {
  it('follows the task, and offers the last limit again after the limit is removed elsewhere', () => {
    const { rerender } = render(<MaxFiresEditor job={jobWith({ max_fires: 50 })} onUpdated={vi.fn()} />);
    expect(numberInput().value).toBe('50');

    rerender(<MaxFiresEditor job={jobWith({ max_fires: 80 })} onUpdated={vi.fn()} />);
    expect(numberInput().value).toBe('80');

    rerender(<MaxFiresEditor job={jobWith({ max_fires: null })} onUpdated={vi.fn()} />);
    expect(toggle('cron.maxFiresLabel').getAttribute('aria-checked')).toBe('false');
    expect(screen.queryByRole('spinbutton')).toBeNull();

    fireEvent.click(toggle('cron.maxFiresLabel'));
    expect(numberInput().value).toBe('80');
  });
});

describe('SkipIfActiveEditor', () => {
  it('follows the task', () => {
    const { rerender } = render(<SkipIfActiveEditor job={jobWith({ skip_if_active: false })} onUpdated={vi.fn()} />);
    expect(toggle('cron.skipIfActiveLabel').getAttribute('aria-checked')).toBe('false');

    rerender(<SkipIfActiveEditor job={jobWith({ skip_if_active: true })} onUpdated={vi.fn()} />);
    expect(toggle('cron.skipIfActiveLabel').getAttribute('aria-checked')).toBe('true');
  });
});

describe('RunRetentionEditor', () => {
  it('follows the task, and keeps what the user typed while the task keeps the same retention', () => {
    const { rerender } = render(<RunRetentionEditor job={jobWith({ run_retention_days: 30 })} onUpdated={vi.fn()} />);
    expect(numberInput().value).toBe('30');

    fireEvent.change(numberInput(), { target: { value: '45' } });
    rerender(<RunRetentionEditor job={jobWith({ run_retention_days: 30 })} onUpdated={vi.fn()} />);
    expect(numberInput().value).toBe('45');

    rerender(<RunRetentionEditor job={jobWith({ run_retention_days: 90 })} onUpdated={vi.fn()} />);
    expect(numberInput().value).toBe('90');
  });
});
