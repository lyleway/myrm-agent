import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import type { ReferenceSuggestion } from '@/services/chat';
import { ReferenceMentionPopover } from '../ReferenceMentionPopover';

vi.mock('@/components/primitives/popover', () => ({
  Popover: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
  PopoverContent: ({ children }: { children: React.ReactNode }) => <div>{children}</div>,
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
});
