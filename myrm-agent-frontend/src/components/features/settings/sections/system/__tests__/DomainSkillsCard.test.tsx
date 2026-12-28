/** @vitest-environment jsdom */
import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import DomainSkillsCard from '../DomainSkillsCard';

const stableT = (key: string, values?: { count?: number }) =>
  values?.count === undefined ? key : `${key}:${values.count}`;
vi.mock('next-intl', () => ({ useTranslations: () => stableT }));
vi.mock('@/lib/utils/apiConfig', () => ({ getBackendUrl: () => 'http://api.test' }));
vi.mock('@/lib/utils/authHeaders', () => ({ getAuthHeaders: () => ({}) }));

const skills = [
  {
    id: 'x-com',
    name: 'X (Twitter)',
    domains: ['x.com', 'twitter.com'],
    python_tools: { get_timeline_posts: { name: 'get_timeline_posts', description: '' } },
  },
];

describe('DomainSkillsCard', () => {
  beforeEach(() => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => ({ ok: true, json: async () => skills })),
    );
  });

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('lists the builtin skills with their tool count and domains', async () => {
    render(<DomainSkillsCard />);

    expect(await screen.findByText('X (Twitter)')).toBeInTheDocument();
    expect(screen.getByText('tools:1')).toBeInTheDocument();
    expect(screen.getByText(/x\.com, twitter\.com/)).toBeInTheDocument();
  });

  it('offers no delete control, since builtin skills are defined in code', async () => {
    render(<DomainSkillsCard />);

    await screen.findByText('X (Twitter)');
    expect(screen.queryByTitle('delete')).toBeNull();
    expect(screen.queryByRole('button', { name: /delete/i })).toBeNull();
  });
});
