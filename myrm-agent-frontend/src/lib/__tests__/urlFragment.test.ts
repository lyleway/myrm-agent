import { afterEach, describe, expect, it, vi } from 'vitest';

import { fragmentParamOf, readFragmentParam, removeFragmentParam } from '../urlFragment';

const address = () => window.location.pathname + window.location.search + window.location.hash;
const goTo = (url: string) => window.history.replaceState(null, '', url);

afterEach(() => {
  vi.unstubAllGlobals();
  goTo('/');
});

describe('fragmentParamOf', () => {
  it('reads one parameter of the fragment of a link', () => {
    expect(fragmentParamOf('https://relay.example/mobile?x=1#e2ee=KEY&pair=tok', 'pair')).toBe('tok');
    expect(fragmentParamOf('/mobile#e2ee=KEY&pair=tok', 'e2ee')).toBe('KEY');
  });

  it('percent-decodes the value', () => {
    expect(fragmentParamOf('/mobile#e2ee=a%2Bb%2Fc%3D', 'e2ee')).toBe('a+b/c=');
  });

  it('has nothing for a link without the parameter, with an empty one or without a fragment', () => {
    expect(fragmentParamOf('/mobile#e2ee=KEY', 'pair')).toBeUndefined();
    expect(fragmentParamOf('/mobile#pair=', 'pair')).toBeUndefined();
    expect(fragmentParamOf('/mobile?pair=tok', 'pair')).toBeUndefined();
  });

  it('does not read the query as the fragment', () => {
    expect(fragmentParamOf('/mobile?pair=tok#e2ee=KEY', 'pair')).toBeUndefined();
  });
});

describe('readFragmentParam', () => {
  it('reads from the address of this page', () => {
    goTo('/mobile/status/c1?view=live#e2ee=KEY&pair=tok');

    expect(readFragmentParam('pair')).toBe('tok');
    expect(readFragmentParam('missing')).toBeUndefined();
  });

  it('has nothing without a window', () => {
    vi.stubGlobal('window', undefined);

    expect(readFragmentParam('pair')).toBeUndefined();
  });
});

describe('removeFragmentParam', () => {
  it('removes one parameter and keeps the others, the path and the query', () => {
    goTo('/mobile/status/c1?view=live#e2ee=a%2Bb&pair=tok');

    removeFragmentParam('pair');

    expect(address()).toBe('/mobile/status/c1?view=live#e2ee=a%2Bb');
  });

  it('leaves no fragment behind when it was the only parameter', () => {
    goTo('/mobile?view=live#pair=tok');

    removeFragmentParam('pair');

    expect(address()).toBe('/mobile?view=live');
  });

  it('replaces the entry instead of adding one to the history', () => {
    goTo('/mobile#pair=tok');
    const entries = window.history.length;

    removeFragmentParam('pair');

    expect(window.history.length).toBe(entries);
  });

  it('does not touch an address that does not carry the parameter', () => {
    goTo('/mobile?pair=tok#e2ee=KEY');
    const replace = vi.spyOn(window.history, 'replaceState');

    removeFragmentParam('pair');

    expect(replace).not.toHaveBeenCalled();
    expect(address()).toBe('/mobile?pair=tok#e2ee=KEY');
  });

  it('does nothing without a window', () => {
    vi.stubGlobal('window', undefined);

    expect(() => removeFragmentParam('pair')).not.toThrow();
  });
});
