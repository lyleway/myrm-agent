/** @vitest-environment jsdom */
import { renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useMessageInputWidth } from '../useMessageInputWidth';
import { installResizeObserverStub, ResizeObserverStub } from './resizeObserverStub';

const WIDTH_VAR = '--message-input-width';
const publishedWidth = () => document.documentElement.style.getPropertyValue(WIDTH_VAR);

/** A column whose width can change between measurements, like a message list beside a side panel. */
function makeColumn(initialWidth: number, scrollWidth = initialWidth) {
  const element = document.createElement('div');
  const measurement = { width: initialWidth, scrollWidth };
  Object.defineProperty(element, 'clientWidth', { get: () => measurement.width });
  Object.defineProperty(element, 'scrollWidth', { get: () => measurement.scrollWidth });
  return { ref: { current: element }, measurement };
}

describe('useMessageInputWidth', () => {
  beforeEach(() => {
    installResizeObserverStub();
  });

  afterEach(() => {
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
    document.documentElement.style.removeProperty(WIDTH_VAR);
  });

  it('publishes the column width once the column reports its size, not before', () => {
    const { ref } = makeColumn(812);
    renderHook(() => useMessageInputWidth(ref));
    const [observer] = ResizeObserverStub.instances;
    expect(observer.observed).toEqual([ref.current]);
    expect(publishedWidth()).toBe('');

    observer.notify();

    expect(publishedWidth()).toBe('812px');
  });

  it('falls back to 740px when the column has no measurable width', () => {
    const { ref } = makeColumn(0);
    renderHook(() => useMessageInputWidth(ref));

    ResizeObserverStub.instances[0].notify();

    expect(publishedWidth()).toBe('740px');
  });

  it('follows the column when its width changes without the window resizing', () => {
    const { ref, measurement } = makeColumn(143);
    renderHook(() => useMessageInputWidth(ref));
    const [observer] = ResizeObserverStub.instances;
    observer.notify();
    expect(publishedWidth()).toBe('143px');

    measurement.width = 820;
    observer.notify();

    expect(publishedWidth()).toBe('820px');
  });

  it('writes only when the width changed, so a column that only grows taller costs nothing', () => {
    const { ref, measurement } = makeColumn(800);
    renderHook(() => useMessageInputWidth(ref));
    const [observer] = ResizeObserverStub.instances;
    const setProperty = vi.spyOn(document.documentElement.style, 'setProperty');

    observer.notify();
    observer.notify();
    observer.notify();
    expect(setProperty).toHaveBeenCalledTimes(1);

    measurement.width = 900;
    observer.notify();
    expect(setProperty).toHaveBeenCalledTimes(2);
  });

  it('leaves the width alone while there is no column to measure', () => {
    renderHook(() => useMessageInputWidth({ current: null }));

    expect(ResizeObserverStub.instances).toHaveLength(0);
    expect(publishedWidth()).toBe('');
  });

  it('observes the new column when the ref changes, and releases the one it replaced', () => {
    const first = makeColumn(500);
    const second = makeColumn(900);
    const { rerender } = renderHook(({ columnRef }) => useMessageInputWidth(columnRef), {
      initialProps: { columnRef: first.ref },
    });

    rerender({ columnRef: second.ref });

    const [replaced, current] = ResizeObserverStub.instances;
    expect(replaced.disconnect).toHaveBeenCalledTimes(1);
    expect(current.observed).toEqual([second.ref.current]);
    current.notify();
    expect(publishedWidth()).toBe('900px');
  });

  it('clamps to clientWidth when horizontally scrollable content makes scrollWidth wider', () => {
    const { ref } = makeColumn(358, 468);
    renderHook(() => useMessageInputWidth(ref));

    ResizeObserverStub.instances[0].notify();

    expect(publishedWidth()).toBe('358px');
  });

  it('releases the observer when unmounted', () => {
    const { ref } = makeColumn(700);
    const { unmount } = renderHook(() => useMessageInputWidth(ref));

    unmount();

    expect(ResizeObserverStub.instances[0].disconnect).toHaveBeenCalledTimes(1);
  });
});
