import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { SearchServiceConfigItem, ValidationResult } from '@/store/config/types';

import SearchServiceCard from '../SearchServiceCard';

const brave = (overrides: Partial<SearchServiceConfigItem> = {}): SearchServiceConfigItem => ({
  id: 'c1',
  name: 'Work Brave',
  enabled: false,
  priority: 1,
  search_service: 'brave',
  api_key: 'stored-key',
  createdAt: 1,
  ...overrides,
});

const onEdit = vi.fn();
const onDelete = vi.fn();
const onEnable = vi.fn();
const onValidate = vi.fn<(config: unknown) => Promise<ValidationResult>>();

const mount = (config: SearchServiceConfigItem = brave(), conflictingService?: SearchServiceConfigItem) =>
  render(
    <SearchServiceCard
      config={config}
      conflictingService={conflictingService}
      onEdit={onEdit}
      onDelete={onDelete}
      onEnable={onEnable}
      onValidate={onValidate}
    />,
  );

const clickEnable = () => fireEvent.click(screen.getByRole('button', { name: 'searchService.enable' }));

beforeEach(() => {
  onEdit.mockReset();
  onDelete.mockReset();
  onEnable.mockReset();
  onValidate.mockReset();
});
afterEach(cleanup);

describe('SearchServiceCard enabling', () => {
  it('verifies the stored configuration and enables it with the latency the check measured', async () => {
    onValidate.mockResolvedValue({ success: true, latency: 120 });

    mount(brave({ api_base: 'https://api.example.com', extra_params: { region: 'eu' } }));
    clickEnable();

    await waitFor(() => expect(onEnable).toHaveBeenCalledWith(120));
    expect(onValidate).toHaveBeenCalledWith({
      search_service: 'brave',
      api_key: 'stored-key',
      api_base: 'https://api.example.com',
      extra_params: { region: 'eu' },
    });
  });

  it('keeps the button busy while the check runs and gives it back afterwards', async () => {
    let finish: (result: ValidationResult) => void = () => undefined;
    onValidate.mockReturnValue(new Promise<ValidationResult>((resolve) => (finish = resolve)));

    mount();
    clickEnable();
    await waitFor(() => expect(screen.queryByRole('button', { name: 'searchService.enable' })).toBeNull());

    finish({ success: true, latency: 1 });
    expect(await screen.findByRole('button', { name: 'searchService.enable' })).toBeEnabled();
  });

  it('enables a SearXNG configuration whose check failed, with zero latency, and still says what failed', async () => {
    onValidate.mockResolvedValue({ success: false, message: 'SearXNG is down', retriable: false });

    mount(brave({ search_service: 'searxng', api_key: null }));
    clickEnable();

    await waitFor(() => expect(onEnable).toHaveBeenCalledWith(0));
    expect(screen.getByText('SearXNG is down')).toBeInTheDocument();
  });

  it('shows why the check could not run, whatever was thrown, and enables nothing', async () => {
    mount();

    onValidate.mockRejectedValueOnce(new Error('network down'));
    clickEnable();
    expect(await screen.findByText('network down')).toBeInTheDocument();

    onValidate.mockRejectedValueOnce('plain failure');
    clickEnable();
    expect(await screen.findByText('plain failure')).toBeInTheDocument();
    expect(onEnable).not.toHaveBeenCalled();
  });
});

describe('SearchServiceCard taking over a priority', () => {
  const holder = brave({ id: 'c2', name: null, search_service: 'tavily', enabled: true });

  it('asks before taking the priority of another enabled configuration and checks only after the answer', async () => {
    onValidate.mockResolvedValue({ success: true, latency: 5 });

    mount(brave(), holder);
    clickEnable();

    const question = await screen.findByRole('alertdialog');
    expect(within(question).getByText('searchService.enableConflictTitle')).toBeInTheDocument();
    expect(onValidate).not.toHaveBeenCalled();

    fireEvent.click(within(question).getByRole('button', { name: 'common.confirm' }));
    await waitFor(() => expect(onEnable).toHaveBeenCalledWith(5));
  });

  it('leaves everything as it was when the question is declined, for a configuration without a name too', async () => {
    mount(brave({ name: null }), holder);
    clickEnable();

    fireEvent.click(within(await screen.findByRole('alertdialog')).getByRole('button', { name: 'common.cancel' }));

    await waitFor(() => expect(screen.queryByRole('alertdialog')).toBeNull());
    expect(onValidate).not.toHaveBeenCalled();
    expect(onEnable).not.toHaveBeenCalled();
  });
});

describe('SearchServiceCard presentation and actions', () => {
  it('shows an enabled configuration as enabled, with its latency and without an enable button', () => {
    mount(brave({ enabled: true, latency: 42 }));

    expect(screen.getByText('searchService.enabled')).toBeInTheDocument();
    expect(screen.getByText('42ms')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'searchService.enable' })).toBeNull();
  });

  it('shows no latency line, and no stray zero, when the check measured nothing', () => {
    const { container } = mount(brave({ enabled: true, latency: 0 }));

    expect(container.textContent).not.toMatch(/\d/);
    expect(screen.queryByText(/ms$/)).toBeNull();
  });

  it('names a configuration that has no name by its provider', () => {
    mount(brave({ name: null }));

    expect(screen.getByRole('heading', { level: 3 })).toHaveTextContent('Brave Search');
  });

  it('labels a named configuration with its provider too', () => {
    mount();

    expect(screen.getByRole('heading', { level: 3 })).toHaveTextContent('Work Brave');
    expect(screen.getByText('Brave Search')).toBeInTheDocument();
  });

  it('hands editing to the page, and deleting only after the user confirms', async () => {
    mount();

    fireEvent.click(screen.getByTitle('common.edit'));
    expect(onEdit).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByTitle('common.delete'));
    const question = await screen.findByRole('alertdialog');
    expect(onDelete).not.toHaveBeenCalled();

    fireEvent.click(within(question).getByRole('button', { name: 'common.delete' }));
    await waitFor(() => expect(onDelete).toHaveBeenCalledTimes(1));
  });
});
