import { describe, expect, it } from 'vitest';

import { offerableSearchProviders } from '@/lib/search/searchProviders';

const providers = [
  { slug: 'tavily', acceptsNewConfig: true },
  { slug: 'google_pse', acceptsNewConfig: false },
  { slug: 'brave', acceptsNewConfig: true },
];

const slugs = (offered: readonly { slug: string }[]) => offered.map((entry) => entry.slug);

describe('offerableSearchProviders', () => {
  it('leaves out a provider that takes no new configuration when none exists yet', () => {
    expect(slugs(offerableSearchProviders(providers, undefined))).toEqual(['tavily', 'brave']);
    expect(slugs(offerableSearchProviders(providers, null))).toEqual(['tavily', 'brave']);
  });

  it('keeps the provider the edited configuration already uses, in its place', () => {
    expect(slugs(offerableSearchProviders(providers, 'google_pse'))).toEqual(['tavily', 'google_pse', 'brave']);
  });

  it('does not bring the closed provider back for a configuration that uses another one', () => {
    expect(slugs(offerableSearchProviders(providers, 'tavily'))).toEqual(['tavily', 'brave']);
  });
});
