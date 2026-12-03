/** @vitest-environment jsdom */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ApiError } from '@/lib/api';
import SkillDiscoverTab from '../SkillDiscoverTab';

import type { DiscoverySearchResult } from '@/services/skill';

const toastMock = vi.hoisted(() => vi.fn());
const uninstallMock = vi.hoisted(() => vi.fn());

const DISCOVER_T: Record<string, string> = {
  searchPlaceholder: 'Search skills',
  importUrl: 'Import URL',
  install: 'Install',
  installing: 'Installing',
  installed: 'Installed',
  update: 'Update',
  updateAvailable: 'Update available',
  uninstall: 'Uninstall',
  uninstalling: 'Uninstalling',
  uninstallConfirm: 'Remove this skill?',
  uninstalled: 'Uninstalled',
  uninstallFailed: 'Uninstall failed',
  scanning: 'Scanning',
  previewFailed: 'Preview failed',
  installFailed: 'Install failed',
  forceUninstallTitle: 'Force uninstall?',
  forceUninstallDesc: '{name} is used by {count} other skill(s). Removing it will break them.',
  forceUninstall: 'Force Uninstall',
  scanCancel: 'Cancel',
  noResults: 'No results',
  noResultsDesc: 'Try another keyword',
  browseEmptyTitle: 'Browse skills',
  browseEmptyDesc: 'Search to explore',
  recommendedTitle: 'Recommended skills',
  recommendedDesc: 'Third-party skills, not officially maintained',
  thirdParty: 'Third-party',
  license: 'License: {license}',
  allTags: 'All',
  'source.github': 'GitHub',
  'source.recommended': 'Recommended',
};

const stableT = Object.assign(
  (key: string, values?: Record<string, string>): string => {
    const template = DISCOVER_T[key] ?? key;
    if (!values) {
      return template;
    }
    return template.replace(/\{(\w+)\}/g, (_, name: string) => values[name] ?? `{${name}}`);
  },
  { has: (key: string): boolean => key in DISCOVER_T },
);

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@/hooks/shared/useToast', () => ({
  toast: toastMock,
}));

vi.mock('next/navigation', () => ({
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ replace: vi.fn() }),
  usePathname: () => '/settings/skills',
}));

vi.mock('@/store/useChatStore', () => ({
  default: () => ({ agentConfig: { agentId: 'builtin-general' } }),
}));

vi.mock('../ScanConfirmDialog', () => ({ default: () => null }));
vi.mock('../SkillUrlImportDialog', () => ({ default: () => null }));
vi.mock('../SkillSourcesPanel', () => ({ default: () => null }));
vi.mock('../SkillRegistryMirrorPanel', () => ({ default: () => null }));

const discoveryHookMock = vi.hoisted(() => ({
  results: [] as DiscoverySearchResult[],
  showingRecommended: false,
  isSearching: false,
  isInstalling: null,
  isPreviewing: null,
  isUninstalling: null,
  previewResult: null,
  searchError: null as string | null,
  installError: null as string | null,
  installSuccess: null,
  search: vi.fn(),
  browse: vi.fn(),
  preview: vi.fn(),
  install: vi.fn(),
  update: vi.fn(),
  uninstall: uninstallMock,
  clearPreview: vi.fn(),
  clearResults: vi.fn(),
}));

vi.mock('@/hooks/agent/useSkillDiscovery', () => ({
  useSkillDiscovery: () => discoveryHookMock,
}));

const installedSkill: DiscoverySearchResult = {
  id: 'github-skill',
  name: 'GitHub Helper',
  description: 'Automates GitHub workflows',
  source: 'github',
  author: 'myrm',
  install_url: 'https://example.com/skills/github-helper',
  install_method: 'clawhub',
  version: '1.2.0',
  stars: 42,
  downloads: 300,
  tags: ['dev'],
  readme_url: null,
  subdirectory: null,
  installed_version: '1.2.0',
  installed_skill_id: 'local::github-helper',
  upgrade_available: false,
};

describe('SkillDiscoverTab force-uninstall flow', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    discoveryHookMock.results = [installedSkill];
    discoveryHookMock.searchError = null;
    discoveryHookMock.installError = null;
    uninstallMock.mockReset();
  });

  it('surfaces the dependent list and force-uninstalls with force=true on 409', async () => {
    const guardError = new ApiError('Skill is referenced by 2 skills', 409, [], undefined, 'DEPENDENTS_EXIST');
    guardError.data = {
      code: 'DEPENDENTS_EXIST',
      impacted_dependents: ['dep-a', 'dep-b'],
    };
    uninstallMock.mockRejectedValueOnce(guardError).mockResolvedValue({
      success: true,
      skill_id: 'local::github-helper',
      skill_name: 'GitHub Helper',
    });

    render(<SkillDiscoverTab />);

    fireEvent.click(screen.getByRole('button', { name: /Uninstall/ }));
    fireEvent.click(screen.getByRole('button', { name: /^Uninstall$/ }));

    await waitFor(() => {
      expect(screen.getByText('Force uninstall?')).toBeInTheDocument();
    });
    expect(screen.getByText('dep-a')).toBeInTheDocument();
    expect(screen.getByText('dep-b')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /Force Uninstall/ }));

    await waitFor(() => {
      expect(uninstallMock).toHaveBeenCalledWith('local::github-helper', true);
    });
    expect(toastMock).toHaveBeenCalledWith(expect.objectContaining({ title: 'Uninstalled GitHub Helper' }));
  });

  it('uninstalls directly without a force dialog when no dependents exist', async () => {
    uninstallMock.mockResolvedValue({
      success: true,
      skill_id: 'local::github-helper',
      skill_name: 'GitHub Helper',
    });

    const onInstalled = vi.fn();
    render(<SkillDiscoverTab onInstalled={onInstalled} />);

    fireEvent.click(screen.getByRole('button', { name: /Uninstall/ }));
    fireEvent.click(screen.getByRole('button', { name: /^Uninstall$/ }));

    await waitFor(() => {
      expect(uninstallMock).toHaveBeenCalledWith('local::github-helper');
    });
    expect(toastMock).toHaveBeenCalledWith(expect.objectContaining({ title: 'Uninstalled GitHub Helper' }));
    expect(onInstalled).toHaveBeenCalled();
  });
});

describe('SkillDiscoverTab error messages', () => {
  beforeEach(() => {
    discoveryHookMock.results = [];
    discoveryHookMock.searchError = null;
    discoveryHookMock.installError = null;
  });

  it('shows search and install errors in the destructive text colour', () => {
    discoveryHookMock.searchError = 'Search exploded';
    discoveryHookMock.installError = 'Install exploded';

    render(<SkillDiscoverTab />);

    expect(screen.getByText('Search exploded')).toHaveClass('text-destructive-text');
    expect(screen.getByText('Install exploded')).toHaveClass('text-destructive-text');
  });

  it('shows no error text when nothing failed', () => {
    render(<SkillDiscoverTab />);

    expect(screen.queryByText(/exploded/)).not.toBeInTheDocument();
  });
});

describe('SkillDiscoverTab recommended shelf', () => {
  const shelfSkill: DiscoverySearchResult = {
    ...installedSkill,
    id: 'emil',
    name: 'Emil Design',
    source: 'recommended',
    license: 'MIT',
    installed_version: null,
    installed_skill_id: null,
  };

  beforeEach(() => {
    vi.clearAllMocks();
    discoveryHookMock.results = [shelfSkill];
    discoveryHookMock.showingRecommended = true;
    discoveryHookMock.searchError = null;
    discoveryHookMock.installError = null;
  });

  afterEach(() => {
    discoveryHookMock.showingRecommended = false;
  });

  function typeInSearchBox(value: string) {
    const input = screen.getByPlaceholderText('Search skills');
    fireEvent.change(input, { target: { value } });
    fireEvent.keyDown(input, { key: 'Enter' });
  }

  it('loads the shelf when the tab opens, without searching', () => {
    render(<SkillDiscoverTab />);

    expect(discoveryHookMock.browse).toHaveBeenCalledTimes(1);
    expect(discoveryHookMock.search).not.toHaveBeenCalled();
  });

  it('introduces the shelf and marks each entry as third-party with its licence', () => {
    render(<SkillDiscoverTab />);

    expect(screen.getByText('Recommended skills')).toBeInTheDocument();
    expect(screen.getByText('Third-party skills, not officially maintained')).toBeInTheDocument();
    expect(screen.getByText('Emil Design')).toBeInTheDocument();
    expect(screen.getByText('Third-party')).toBeInTheDocument();
    expect(screen.getByText('License: MIT')).toBeInTheDocument();
  });

  it('does not put the shelf heading over search results', () => {
    discoveryHookMock.showingRecommended = false;
    discoveryHookMock.results = [installedSkill];

    render(<SkillDiscoverTab />);

    expect(screen.getByText('GitHub Helper')).toBeInTheDocument();
    expect(screen.queryByText('Recommended skills')).not.toBeInTheDocument();
  });

  it('searches for a keyword and returns to the shelf when the box is emptied', () => {
    render(<SkillDiscoverTab />);

    typeInSearchBox('design');
    expect(discoveryHookMock.search).toHaveBeenCalledWith('design');
    expect(discoveryHookMock.browse).toHaveBeenCalledTimes(1);

    typeInSearchBox('');
    expect(discoveryHookMock.search).toHaveBeenCalledTimes(1);
    expect(discoveryHookMock.browse).toHaveBeenCalledTimes(2);
  });

  it('falls back to the browse hint when there is no shelf to show', () => {
    discoveryHookMock.showingRecommended = false;
    discoveryHookMock.results = [];

    render(<SkillDiscoverTab />);

    expect(screen.getByText('Browse skills')).toBeInTheDocument();
    expect(screen.queryByText('Recommended skills')).not.toBeInTheDocument();
  });

  it('reports an empty keyword search instead of the browse hint', () => {
    discoveryHookMock.showingRecommended = false;
    discoveryHookMock.results = [];

    render(<SkillDiscoverTab />);
    typeInSearchBox('nothing-matches');

    expect(screen.getByText('No results')).toBeInTheDocument();
    expect(screen.queryByText('Browse skills')).not.toBeInTheDocument();
  });
});
