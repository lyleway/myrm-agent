import { render, screen } from '@testing-library/react';
import { useRef, type ReactNode } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { ComposerClearanceSpacer } from '../ComposerClearanceSpacer';
import { installResizeObserverStub, ResizeObserverStub } from './resizeObserverStub';

/** The message column of the chat: the filler first, then whatever the test puts after it. */
function Column({ children }: { children: ReactNode }) {
  const columnRef = useRef<HTMLDivElement>(null);
  return (
    <div ref={columnRef}>
      <ComposerClearanceSpacer columnRef={columnRef} className="min-h-40" />
      {children}
    </div>
  );
}

const dock = <div data-composer-dock data-testid="dock" style={{ bottom: '20px' }} />;

function setDockHeight(height: number) {
  vi.spyOn(HTMLElement.prototype, 'offsetHeight', 'get').mockReturnValue(height);
}

describe('composer clearance filler', () => {
  beforeEach(() => {
    installResizeObserverStub();
    vi.useFakeTimers({ toFake: ['requestAnimationFrame', 'cancelAnimationFrame'] });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.restoreAllMocks();
    vi.unstubAllGlobals();
  });

  it('is as tall as the composer plus its bottom offset and a margin', () => {
    setDockHeight(300);
    const { container } = render(<Column>{dock}</Column>);

    const spacer = container.firstElementChild?.firstElementChild as HTMLElement;
    expect(spacer.style.height).toBe('336px');
    expect(document.documentElement.style.getPropertyValue('--composer-dock-height')).toBe('320px');
    expect(spacer).toHaveClass('min-h-40');
  });

  it('counts a bottom offset that is not a number as zero', () => {
    setDockHeight(300);
    const { container } = render(
      <Column>
        <div data-composer-dock style={{ bottom: 'auto' }} />
      </Column>,
    );

    const spacer = container.firstElementChild?.firstElementChild as HTMLElement;
    expect(spacer.style.height).toBe('316px');
  });

  it('follows the composer when its size changes', () => {
    setDockHeight(300);
    const { container } = render(<Column>{dock}</Column>);
    const spacer = container.firstElementChild?.firstElementChild as HTMLElement;
    const [observer] = ResizeObserverStub.instances;
    expect(observer.observed).toEqual([screen.getByTestId('dock')]);

    setDockHeight(445.2);
    observer.notify();
    vi.advanceTimersToNextFrame();

    // 445.2 rounds up with the offset and margin: 445.2 + 20 + 16 = 481.2.
    expect(spacer.style.height).toBe('482px');
  });

  it('waits a frame after the composer reports a change, never resizing the column inside the observer callback', () => {
    setDockHeight(300);
    const { container } = render(<Column>{dock}</Column>);
    const spacer = container.firstElementChild?.firstElementChild as HTMLElement;
    const [observer] = ResizeObserverStub.instances;

    setDockHeight(400);
    observer.notify();
    expect(spacer.style.height).toBe('336px');

    vi.advanceTimersToNextFrame();
    expect(spacer.style.height).toBe('436px');
  });

  it('writes only the last height when the composer reports several changes within a frame', () => {
    setDockHeight(300);
    const { container } = render(<Column>{dock}</Column>);
    const spacer = container.firstElementChild?.firstElementChild as HTMLElement;
    const [observer] = ResizeObserverStub.instances;
    const writes: string[] = [];
    const height = Object.getOwnPropertyDescriptor(CSSStyleDeclaration.prototype, 'height');
    Object.defineProperty(spacer.style, 'height', {
      configurable: true,
      get: () => height?.get?.call(spacer.style) as string,
      set: (value: string) => {
        writes.push(value);
        height?.set?.call(spacer.style, value);
      },
    });

    for (const dockHeight of [350, 400, 450]) {
      setDockHeight(dockHeight);
      observer.notify();
    }
    vi.advanceTimersToNextFrame();

    expect(writes).toEqual(['486px']);
  });

  it('stops observing when the list unmounts, and drops the write still waiting for its frame', () => {
    setDockHeight(300);
    const { container, unmount } = render(<Column>{dock}</Column>);
    const spacer = container.firstElementChild?.firstElementChild as HTMLElement;
    const [observer] = ResizeObserverStub.instances;
    setDockHeight(400);
    observer.notify();

    unmount();
    vi.advanceTimersToNextFrame();

    expect(observer.disconnect).toHaveBeenCalledTimes(1);
    expect(spacer.style.height).toBe('336px');
    expect(document.documentElement.style.getPropertyValue('--composer-dock-height')).toBe('');
  });

  it('leaves the minimum height alone when there is no composer in the column', () => {
    const { container } = render(<Column>{null}</Column>);

    const spacer = container.firstElementChild?.firstElementChild as HTMLElement;
    expect(spacer.style.height).toBe('');
    expect(ResizeObserverStub.instances).toHaveLength(0);
  });

  it('ignores a composer that is not a direct child of the column', () => {
    setDockHeight(300);
    const { container } = render(
      <Column>
        <div>{dock}</div>
      </Column>,
    );

    const spacer = container.firstElementChild?.firstElementChild as HTMLElement;
    expect(spacer.style.height).toBe('');
    expect(ResizeObserverStub.instances).toHaveLength(0);
  });
});
