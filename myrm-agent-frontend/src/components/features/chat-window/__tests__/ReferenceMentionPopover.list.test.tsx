import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ReferenceSuggestion } from '@/services/chat';
import { ReferenceMentionPopover } from '../ReferenceMentionPopover';

// What the list tells the popover primitive about focus and outside interaction, kept for the test to fire.
const popoverContent = vi.hoisted(() => ({
  onOpenAutoFocus: undefined as ((event: Event) => void) | undefined,
  onInteractOutside: undefined as ((event: Event) => void) | undefined,
}));

vi.mock('@/components/primitives/popover', () => ({
  Popover: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  PopoverContent: ({
    children,
    onOpenAutoFocus,
    onInteractOutside,
  }: {
    children: React.ReactNode;
    onOpenAutoFocus?: (event: Event) => void;
    onInteractOutside?: (event: Event) => void;
  }) => {
    popoverContent.onOpenAutoFocus = onOpenAutoFocus;
    popoverContent.onInteractOutside = onInteractOutside;
    return <div>{children}</div>;
  },
  PopoverAnchor: () => null,
}));

const MAIN: ReferenceSuggestion = {
  source: 'workspace',
  reference_type: 'workspace_file',
  kind: 'file',
  label: 'src/main.ts',
  basename: 'src/main.ts',
  directory: 'src',
  relative_path: 'src/main.ts',
  file_id: 'f1',
  description: null,
  size: 1024,
  score_tier: 'exact',
  score: 1.0,
  match_ranges: [],
};

const UTILS: ReferenceSuggestion = {
  ...MAIN,
  label: 'src/utils.ts',
  basename: 'src/utils.ts',
  relative_path: 'src/utils.ts',
  file_id: 'f2',
  size: 512,
};

function suggestion(name: string, fields: Partial<ReferenceSuggestion> = {}): ReferenceSuggestion {
  return { ...MAIN, label: name, basename: name, relative_path: name, ...fields };
}

// The translator is the global identity one, so a rendered key is the sentence that was chosen.
function renderPopover(results: ReferenceSuggestion[], props: { open?: boolean; onSelect?: () => void } = {}) {
  return render(
    <ReferenceMentionPopover
      open={props.open ?? true}
      results={results}
      selectedIndex={0}
      query=""
      searching={false}
      onSelect={props.onSelect ?? vi.fn()}
    />,
  );
}

describe('ReferenceMentionPopover with suggestions', () => {
  it('renders nothing while closed', () => {
    const { container } = renderPopover([MAIN, UTILS], { open: false });

    expect(container.firstChild).toBeNull();
  });

  it('hands the suggestion that was clicked to onSelect', () => {
    const onSelect = vi.fn();
    renderPopover([MAIN, UTILS], { onSelect });

    fireEvent.click(screen.getByRole('button', { name: /src\/utils\.ts/ }));

    expect(onSelect).toHaveBeenCalledExactlyOnceWith(UTILS);
  });

  it('badges references from other tools, translating only the generic label', () => {
    const external = (['external:codex', 'external:other'] as const).map((source, index) => ({
      ...MAIN,
      source,
      label: `ref-${index}`,
      basename: `ref-${index}`,
      relative_path: `ref-${index}`,
    }));
    renderPopover(external);

    expect(screen.getByText('Codex')).toBeInTheDocument();
    expect(screen.getByText('externalSource')).toBeInTheDocument();
  });

  it('shows each size in the unit that reads best', () => {
    renderPopover([512, 2048, 3 * 1024 * 1024].map((size) => suggestion(`file-${size}.ts`, { size })));

    expect(screen.getByText('512B')).toBeInTheDocument();
    expect(screen.getByText('2KB')).toBeInTheDocument();
    expect(screen.getByText('3.0MB')).toBeInTheDocument();
  });

  it('shows no size for a reference that has none', () => {
    renderPopover([suggestion('note.ts', { size: null })]);

    expect(screen.queryByText(/^\d+(\.\d)?(B|KB|MB)$/)).not.toBeInTheDocument();
  });

  it('highlights the matched part of a name', () => {
    renderPopover([suggestion('alpha.ts', { match_ranges: [[0, 3]] })]);

    expect(screen.getByText('alp', { selector: '.font-semibold' })).toBeInTheDocument();
  });

  it('leaves a name whose match range does not fit it plain', () => {
    const malformed: Array<[number, number]> = [
      [4, 2],
      [-1, 2],
      [50, 60],
    ];
    renderPopover(malformed.map((range, index) => suggestion(`name-${index}.ts`, { match_ranges: [range] })));

    // A highlighted name is split across nodes, so only an untouched one is found whole.
    for (const index of malformed.keys()) {
      expect(screen.getByText(`name-${index}.ts`)).toBeInTheDocument();
    }
  });

  it('keeps the composer focused and the list open when the pointer lands elsewhere', () => {
    renderPopover([MAIN]);
    const opened = new Event('focus', { cancelable: true });
    const outside = new Event('pointerdown', { cancelable: true });

    popoverContent.onOpenAutoFocus?.(opened);
    popoverContent.onInteractOutside?.(outside);

    expect(opened.defaultPrevented).toBe(true);
    expect(outside.defaultPrevented).toBe(true);
  });
});
