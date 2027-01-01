import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import ReviewDiffRow, { reviewRowKey, type ReviewFileDiff } from '../ReviewDiffRow';

vi.mock('use-intl', async () => (await import('@/test-utils/realIntl')).createRealIntlMock(() => 'en'));
vi.mock('@/lib/diff/DiffViewer', () => ({
  DiffViewer: ({ diff, filePath }: { diff: string; filePath: string }) => (
    <pre data-testid="diff" data-path={filePath}>
      {diff}
    </pre>
  ),
}));

const change = (overrides: Partial<ReviewFileDiff> = {}): ReviewFileDiff => ({
  path: 'src/app/main.ts',
  operation: 'modify',
  original: 'old\n',
  current: 'new\n',
  isBinary: false,
  ...overrides,
});

function renderRow(diff: ReviewFileDiff, props: { expanded?: boolean } = {}) {
  const handlers = { onToggle: vi.fn(), onToggleLong: vi.fn(), onCopy: vi.fn() };
  render(
    <ReviewDiffRow
      diff={diff}
      rowKey="row-1"
      expanded={props.expanded ?? false}
      longExpanded={false}
      copied={false}
      {...handlers}
    />,
  );
  return handlers;
}

describe('ReviewDiffRow badge', () => {
  it.each([
    { operation: 'create', letter: 'A', tone: 'text-green-600' },
    { operation: 'delete', letter: 'D', tone: 'text-destructive-text' },
    { operation: 'rename', letter: 'R', tone: 'text-primary' },
    { operation: 'modify', letter: 'M', tone: 'text-yellow-600' },
  ])('marks a $operation with $letter, in the colour people read it by', ({ operation, letter, tone }) => {
    renderRow(change({ operation }));

    expect(screen.getByText(letter)).toHaveClass(tone);
  });

  it('reads any other operation as a modification', () => {
    renderRow(change({ operation: 'something-new' }));

    expect(screen.getByText('M')).toBeInTheDocument();
  });
});

describe('ReviewDiffRow header', () => {
  it('shows the folder apart from the file name, and the whole path as the title of the name', () => {
    renderRow(change());

    expect(screen.getByText('src/app/')).toBeInTheDocument();
    expect(screen.getByTitle('src/app/main.ts')).toHaveTextContent('main.ts');
  });

  it('shows how many lines were added and removed only when any were', () => {
    renderRow(change({ additions: 3, deletions: 1 }));
    expect(screen.getByText('+3/-1')).toBeInTheDocument();
  });

  it('leaves the counts out for a change without any', () => {
    renderRow(change());

    expect(screen.queryByText(/^\+\d+\/-\d+$/)).toBeNull();
  });

  it('says a file is too large to show, and shows no diff of it when expanded', () => {
    renderRow(change({ truncated: true }), { expanded: true });

    expect(screen.getAllByText(/too large/i).length).toBeGreaterThan(0);
    expect(screen.queryByTestId('diff')).toBeNull();
  });

  it('asks to be expanded under its own key', () => {
    const { onToggle } = renderRow(change());

    fireEvent.click(screen.getByRole('button', { expanded: false }));

    expect(onToggle).toHaveBeenCalledExactlyOnceWith('row-1');
  });
});

describe('ReviewDiffRow expanded', () => {
  it('shows what a deleted file used to hold as removed lines', async () => {
    renderRow(change({ operation: 'delete', original: 'gone line\n', current: null }), { expanded: true });

    const patch = (await screen.findByTestId('diff')).textContent ?? '';
    expect(patch).toContain('-gone line');
    expect(patch).not.toMatch(/^\+gone line/m);
  });

  it('shows what a new file holds as added lines', async () => {
    renderRow(change({ operation: 'create', original: null, current: 'fresh line\n' }), { expanded: true });

    expect((await screen.findByTestId('diff')).textContent).toContain('+fresh line');
  });

  it('copies the patch it shows', () => {
    const { onCopy } = renderRow(change(), { expanded: true });

    fireEvent.click(screen.getByRole('button', { name: /copy/i }));

    expect(onCopy).toHaveBeenCalledTimes(1);
    expect(onCopy.mock.calls[0][0]).toContain('+new');
    expect(onCopy.mock.calls[0][1]).toBe('row-1');
  });

  it('says there is no text to show for a binary file', () => {
    renderRow(change({ isBinary: true }), { expanded: true });

    expect(screen.queryByTestId('diff')).toBeNull();
    expect(screen.queryByRole('button', { name: /copy/i })).toBeNull();
  });
});

describe('reviewRowKey', () => {
  it('is the path alone for one message, and tells repeats of a path apart across messages', () => {
    expect(reviewRowKey(change())).toBe('src/app/main.ts');
    expect(reviewRowKey(change({ _msgId: 'm1' }))).toBe('m1::src/app/main.ts');
  });
});
