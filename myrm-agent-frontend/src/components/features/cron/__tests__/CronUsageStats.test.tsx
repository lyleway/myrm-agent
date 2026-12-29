import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import CronUsageStats from '../CronUsageStats';
import { fetchUsageStats } from '@/services/cron';
import type { UsageStatsResponse } from '@/services/cron';

const stableT = (key: string) => key;
vi.mock('use-intl', () => ({
  useTranslations: () => stableT,
  useLocale: () => 'zh',
}));

vi.mock('@/services/cron', () => ({
  fetchUsageStats: vi.fn(),
}));

const EMPTY_USAGE: UsageStatsResponse = {
  summary: {
    total_runs: 0,
    success_runs: 0,
    total_input_tokens: 0,
    total_output_tokens: 0,
    total_tokens: 0,
    avg_tokens_per_run: 0,
    estimated_hours_saved: 0.0,
    roi_multiple: 0.0,
    estimated_value_saved_cents: 0.0,
    estimated_cost_cents: 0.0,
  },
  by_day: [],
  by_job: [],
  by_model: [],
};

describe('CronUsageStats - Productivity & ROI Visualizer', () => {
  const fetchMock = vi.mocked(fetchUsageStats);

  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders empty state when total_runs is 0', async () => {
    fetchMock.mockResolvedValue(EMPTY_USAGE);

    render(<CronUsageStats />);

    await waitFor(() => {
      expect(screen.getByText('noUsageData')).toBeInTheDocument();
    });
  });

  it('renders Productivity ROI card, saved hours, and by_job hours_saved metrics', async () => {
    const populatedData: UsageStatsResponse = {
      summary: {
        total_runs: 24,
        success_runs: 20,
        total_input_tokens: 120000,
        total_output_tokens: 80000,
        total_tokens: 200000,
        avg_tokens_per_run: 8333,
        estimated_hours_saved: 3.3,
        roi_multiple: 250.0,
        estimated_value_saved_cents: 10000.0,
        estimated_cost_cents: 40.0,
      },
      by_day: [
        {
          date: '2026-10-10',
          input_tokens: 120000,
          output_tokens: 80000,
          total_tokens: 200000,
          runs: 24,
        },
      ],
      by_job: [
        {
          job_id: 'job-1',
          job_name: 'Daily Article Digest',
          total_tokens: 120000,
          runs: 12,
          hours_saved: 2.0,
        },
        {
          job_id: 'job-2',
          job_name: 'GitHub PR Monitor',
          total_tokens: 80000,
          runs: 12,
          hours_saved: 1.3,
        },
      ],
      by_model: [
        {
          model: 'gpt-4o',
          total_tokens: 200000,
          runs: 24,
        },
      ],
    };
    fetchMock.mockResolvedValue(populatedData);

    render(<CronUsageStats />);

    await waitFor(() => {
      // 检查自动化生产力收益看板
      expect(screen.getByText('roiTitle')).toBeInTheDocument();
      expect(screen.getByText(/ROI 250x/)).toBeInTheDocument();
      expect(screen.getByText('3.3')).toBeInTheDocument();
      expect(screen.getByText('hoursSavedTotal')).toBeInTheDocument();
      expect(screen.getByText('productivityValue')).toBeInTheDocument();
      expect(screen.getByText('$100.0')).toBeInTheDocument();

      // 任务列表及预估省时列
      expect(screen.getByText('columnHoursSaved')).toBeInTheDocument();
      expect(screen.getByText('roiSubtitle')).toBeInTheDocument();
      expect(screen.getByText('hoursUnit')).toBeInTheDocument();
      expect(screen.getByText('Daily Article Digest')).toBeInTheDocument();
      expect(screen.getByText('2h')).toBeInTheDocument();
      expect(screen.getByText('GitHub PR Monitor')).toBeInTheDocument();
      expect(screen.getByText('1.3h')).toBeInTheDocument();
    });
  });

  it('lists the heartbeat by its title, not by its reserved stored name', async () => {
    fetchMock.mockResolvedValue({
      summary: {
        total_runs: 2,
        success_runs: 2,
        total_input_tokens: 600,
        total_output_tokens: 400,
        total_tokens: 1000,
        avg_tokens_per_run: 500,
        estimated_hours_saved: 0.1,
        roi_multiple: 1.0,
        estimated_value_saved_cents: 100.0,
        estimated_cost_cents: 1.0,
      },
      by_day: [],
      by_job: [{ job_id: 'hb', job_name: '__heartbeat__', total_tokens: 1000, runs: 2, hours_saved: 0.1 }],
      by_model: [],
    });

    render(<CronUsageStats />);

    await waitFor(() => {
      expect(screen.getByText('title')).toBeInTheDocument();
    });
    expect(screen.queryByText('__heartbeat__')).not.toBeInTheDocument();
  });

  it('keeps the loaded stats when the selected period is clicked again', async () => {
    fetchMock.mockResolvedValue(EMPTY_USAGE);
    render(<CronUsageStats />);
    await waitFor(() => {
      expect(screen.getByText('noUsageData')).toBeInTheDocument();
    });

    fireEvent.click(screen.getByText('period7d'));

    expect(screen.getByText('noUsageData')).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('triggers period reload when clicking period selector buttons', async () => {
    const baseData: UsageStatsResponse = {
      summary: {
        total_runs: 5,
        success_runs: 5,
        total_input_tokens: 10000,
        total_output_tokens: 5000,
        total_tokens: 15000,
        avg_tokens_per_run: 3000,
        estimated_hours_saved: 0.8,
        roi_multiple: 83.3,
        estimated_value_saved_cents: 2500.0,
        estimated_cost_cents: 3.0,
      },
      by_day: [],
      by_job: [],
      by_model: [],
    };
    fetchMock.mockResolvedValue(baseData);

    render(<CronUsageStats />);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(7);
    });

    const btn30d = screen.getByText('period30d');
    fireEvent.click(btn30d);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(30);
    });

    const btnAll = screen.getByText('periodAll');
    fireEvent.click(btnAll);

    await waitFor(() => {
      expect(fetchMock).toHaveBeenCalledWith(0);
    });
  });
});
