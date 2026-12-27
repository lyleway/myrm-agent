import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { CronJob, CronJobsListResponse } from '@/services/cron';
import CronJobList from '../CronJobList';

const cronStore = vi.hoisted(() => ({
  jobs: [] as CronJob[],
  loading: false,
  error: null as string | null,
  fetchJobs: vi.fn(),
  deleteJob: vi.fn(),
}));
const cronApi = vi.hoisted(() => ({ listCronJobs: vi.fn(), getCronJob: vi.fn() }));
const toast = vi.hoisted(() => ({ success: vi.fn(), error: vi.fn() }));
const searchParams = vi.hoisted(() => ({ current: new URLSearchParams() }));

vi.mock('next-intl', async () => {
  const { default: en } = await import('../../../../../locales/en.json');
  const translate = (key: string, values?: Record<string, string>): string => {
    const raw = key
      .split('.')
      .reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], en.cron);
    if (typeof raw !== 'string') {
      return key;
    }
    return Object.entries(values ?? {}).reduce((text, [name, value]) => text.replace(`{${name}}`, value), raw);
  };
  return { useTranslations: () => translate };
});
vi.mock('next/navigation', () => ({ useSearchParams: () => searchParams.current }));
vi.mock('@/store/useCronStore', () => ({ default: () => cronStore }));
vi.mock('@/services/cron', () => cronApi);
vi.mock('sonner', () => ({ toast }));
vi.mock('../CronStatsBar', () => ({ default: () => null }));
vi.mock('../SchedulerHealthBadge', () => ({ default: () => null }));
vi.mock('../CronJobCreateDialog', () => ({ default: () => null }));
vi.mock('../BlueprintCatalog', () => ({ default: () => null }));
vi.mock('../BlueprintFillDialog', () => ({ default: () => null }));
vi.mock('../CronJobCard', () => ({
  default: ({ job, onRequestDelete }: { job: CronJob; onRequestDelete: (job: CronJob) => void }) => (
    <button type="button" onClick={() => onRequestDelete(job)}>
      request-delete:{job.id}
    </button>
  ),
}));

const makeJob = (fields: Partial<CronJob> & Pick<CronJob, 'id' | 'name'>): CronJob =>
  ({ context_from: [], ...fields }) as CronJob;

const page = (items: CronJob[], hasMore: boolean): CronJobsListResponse => ({
  items,
  total: items.length,
  offset: 0,
  limit: 200,
  has_more: hasMore,
});

const openDeleteDialog = async (job: CronJob): Promise<void> => {
  fireEvent.click(screen.getByText(`request-delete:${job.id}`));
  await screen.findByText('Delete Scheduled Task');
};

describe('CronJobList deletion', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cronStore.jobs = [];
    cronStore.loading = false;
    cronStore.error = null;
    searchParams.current = new URLSearchParams();
  });

  it('discloses that run history and monitoring data are deleted, without a chat note for unbound jobs', async () => {
    const job = makeJob({ id: 'job-1', name: 'Daily digest' });
    cronStore.jobs = [job];
    cronApi.listCronJobs.mockResolvedValue(page([job], false));
    render(<CronJobList onSelectJob={vi.fn()} />);

    await openDeleteDialog(job);

    expect(screen.getByText(/run history and monitoring data will be deleted too/)).toBeTruthy();
    expect(screen.queryByText(/linked to will be kept/)).toBeNull();
  });

  it('adds the chat-kept note when the job is bound to a chat', async () => {
    const job = makeJob({ id: 'job-2', name: 'Chat watch', chat_id: 'chat-42' });
    cronStore.jobs = [job];
    cronApi.listCronJobs.mockResolvedValue(page([job], false));
    render(<CronJobList onSelectJob={vi.fn()} />);

    await openDeleteDialog(job);

    expect(screen.getByText(/linked to will be kept/)).toBeTruthy();
  });

  it('names referencing jobs found beyond the loaded list by reading every page', async () => {
    const target = makeJob({ id: 'job-1', name: 'Source' });
    const referrer = makeJob({ id: 'job-9', name: 'Downstream', context_from: ['job-1'] });
    cronStore.jobs = [target];
    cronApi.listCronJobs
      .mockResolvedValueOnce(page([target], true))
      .mockResolvedValueOnce(page([referrer], false));
    render(<CronJobList onSelectJob={vi.fn()} />);

    await openDeleteDialog(target);

    expect(screen.getByText(/Downstream/)).toBeTruthy();
    expect(cronApi.listCronJobs).toHaveBeenNthCalledWith(1, { limit: 200, offset: 0 });
    expect(cronApi.listCronJobs).toHaveBeenNthCalledWith(2, { limit: 200, offset: 1 });
  });

  it('keeps the dialog closed and reports the failure when the reference read fails', async () => {
    const job = makeJob({ id: 'job-1', name: 'Daily digest' });
    cronStore.jobs = [job];
    cronApi.listCronJobs.mockRejectedValue(new Error('offline'));
    render(<CronJobList onSelectJob={vi.fn()} />);

    fireEvent.click(screen.getByText('request-delete:job-1'));

    await waitFor(() => expect(toast.error).toHaveBeenCalledWith('Action failed'));
    expect(screen.queryByText('Delete Scheduled Task')).toBeNull();
  });
});

describe('CronJobList loading states', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    cronStore.jobs = [];
    cronStore.loading = false;
    cronStore.error = null;
  });

  it('shows the load failure with a retry instead of the empty state', () => {
    cronStore.error = 'Network down';
    render(<CronJobList onSelectJob={vi.fn()} />);

    expect(screen.getByText("Couldn't load scheduled tasks")).toBeTruthy();
    expect(screen.queryByText('No Scheduled Tasks')).toBeNull();

    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));

    expect(cronStore.fetchJobs).toHaveBeenCalledTimes(2);
    expect(cronStore.fetchJobs).toHaveBeenLastCalledWith(true, undefined);
  });

  it('shows the empty state only when nothing is loaded and nothing failed', () => {
    render(<CronJobList onSelectJob={vi.fn()} />);

    expect(screen.getByText('No Scheduled Tasks')).toBeTruthy();
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull();
  });
});
