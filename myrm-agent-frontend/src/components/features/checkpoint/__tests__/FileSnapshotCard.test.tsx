/** @vitest-environment jsdom */
import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';

import FileSnapshotCard from '../FileSnapshotCard';
import { FileSnapshotInfo } from '@/services/checkpoint';

const translations: Record<string, string> = {
  'effects.database': 'database changes',
  'effects.container_cloud': 'container or cloud operations',
  'effects.network_mutation': 'network requests',
  'trigger.write_file': 'File written',
};

const tFn = (key: string, values?: Record<string, string | number>): string => {
  if (values?.effects !== undefined) {
    return String(values.effects);
  }
  return translations[key] ?? key;
};
tFn.has = (key: string): boolean => key in translations;

vi.mock('use-intl', () => ({
  useTranslations: () => tFn,
}));

const baseSnapshot = (overrides: Partial<FileSnapshotInfo> = {}): FileSnapshotInfo => ({
  snapshotId: 'snap-1',
  workingDir: '/ws',
  trigger: 'manual',
  createdAt: 1710000000,
  fileCount: 3,
  description: '',
  externalEffects: [],
  agentId: null,
  ...overrides,
});

const renderCard = (snapshot: FileSnapshotInfo) =>
  render(
    <FileSnapshotCard
      snapshot={snapshot}
      onRestore={() => {}}
      onViewDiff={() => {}}
      onDelete={() => {}}
      isLoading={false}
    />,
  );

describe('FileSnapshotCard', () => {
  it('labels a snapshot with the localized text of its trigger', () => {
    renderCard(baseSnapshot({ trigger: 'write_file' }));
    expect(screen.getByText('File written')).toBeInTheDocument();
  });

  it('shows the trigger itself when no localized text exists for it', () => {
    renderCard(baseSnapshot({ trigger: 'a_trigger_without_text' }));
    expect(screen.getByText('a_trigger_without_text')).toBeInTheDocument();
  });

  it('renders mapped plain-language labels for known external effects', () => {
    renderCard(baseSnapshot({ externalEffects: ['database', 'container_cloud'] }));
    const badge = screen.getByTitle('database changes, container or cloud operations');
    expect(badge).toBeInTheDocument();
  });

  it('falls back to the raw category for unknown external effects', () => {
    renderCard(baseSnapshot({ externalEffects: ['custom_effect'] }));
    const badge = screen.getByTitle('custom_effect');
    expect(badge).toBeInTheDocument();
  });

  it('shows the restore warning with mapped labels when restoring', () => {
    renderCard(baseSnapshot({ externalEffects: ['network_mutation'] }));
    fireEvent.click(screen.getByText('restore'));
    expect(screen.getByText('network requests')).toBeInTheDocument();
  });

  it('does not render external effects UI when none exist', () => {
    renderCard(baseSnapshot({ externalEffects: [] }));
    expect(screen.queryByText('externalEffects')).not.toBeInTheDocument();
  });

  it('requires confirmation before deleting a snapshot', () => {
    const onDelete = vi.fn();
    render(
      <FileSnapshotCard
        snapshot={baseSnapshot()}
        onRestore={() => {}}
        onViewDiff={() => {}}
        onDelete={onDelete}
        isLoading={false}
      />,
    );

    expect(onDelete).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole('button', { name: 'delete' }));
    expect(screen.getByText('deleteConfirm')).toBeInTheDocument();

    fireEvent.click(screen.getByText('confirmYes'));
    expect(onDelete).toHaveBeenCalledTimes(1);
    expect(onDelete).toHaveBeenCalledWith('snap-1');
  });

  it('opens only one confirmation panel at a time', () => {
    render(
      <FileSnapshotCard
        snapshot={baseSnapshot()}
        onRestore={() => {}}
        onViewDiff={() => {}}
        onDelete={() => {}}
        isLoading={false}
      />,
    );

    fireEvent.click(screen.getByText('restore'));
    expect(screen.queryByText('restore')).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: 'delete' }));
    expect(screen.getByText('deleteConfirm')).toBeInTheDocument();
    expect(screen.getByText('restore')).toBeInTheDocument();
  });
});
