import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import { resolveProgressSteps } from '@/components/features/message-box/assistant-message/messagePayloads';
import ProgressSteps from '@/components/features/message-box/progress-steps/ProgressSteps';
import type { Message } from '@/store/chat/types';
import { collapseResumedToolSteps } from '../resumedToolSteps';
import { hydratedApprovalChain } from './resumedToolStepsFixture';

const translate = vi.hoisted(
  () =>
    (key: string, values?: Record<string, string | number>): string =>
      values === undefined ? key : `${key}:${JSON.stringify(values)}`,
);
vi.mock('next-intl', () => ({ useTranslations: () => translate, useLocale: () => 'en' }));

/** The step titles a reader sees after opening the step panel of each assistant row, in row order. */
function openedTitles(rows: Message[]): string[][] {
  return rows
    .filter((row) => row.role === 'assistant')
    .map((row) => {
      const { unmount } = render(
        <ProgressSteps messageId={row.messageId} steps={resolveProgressSteps(row)} loading={false} />,
      );
      fireEvent.click(screen.getByTestId('progress-steps-toggle'));
      const titles = screen.queryAllByRole('heading', { level: 4 }).map((heading) => heading.textContent ?? '');
      unmount();
      return titles;
    });
}

const timesShown = (titles: string[][], call: 'a' | 'b' | 'c'): number =>
  titles.flat().filter((title) => title.includes(`approval_scratch_${call}`)).length;

describe('the step panels of a reloaded approval chain', () => {
  it('shows every command twice when the stored rows are rendered as they are', () => {
    const titles = openedTitles(hydratedApprovalChain());

    expect([timesShown(titles, 'a'), timesShown(titles, 'b'), timesShown(titles, 'c')]).toEqual([2, 2, 2]);
  });

  it('shows every command once, in the row that ran it, after the rows pass through the projection', () => {
    const titles = openedTitles(collapseResumedToolSteps(hydratedApprovalChain()));

    expect([timesShown(titles, 'a'), timesShown(titles, 'b'), timesShown(titles, 'c')]).toEqual([1, 1, 1]);
    expect(titles.map((row) => row.length)).toEqual([1, 2, 2, 2]);
    expect(titles.map((row) => row.filter((title) => title === 'Analyzing Query').length)).toEqual([1, 1, 1, 1]);
    expect(titles[1][1]).toContain('approval_scratch_a');
    expect(titles[2][1]).toContain('approval_scratch_b');
    expect(titles[3][1]).toContain('approval_scratch_c');
  });
});
