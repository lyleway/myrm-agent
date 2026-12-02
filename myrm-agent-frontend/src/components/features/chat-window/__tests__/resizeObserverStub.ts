import { vi } from 'vitest';

/** A ResizeObserver that reports only when a test says so, and records what it watches. */
export class ResizeObserverStub {
  static instances: ResizeObserverStub[] = [];
  readonly observed: Element[] = [];
  readonly disconnect = vi.fn();

  constructor(readonly callback: ResizeObserverCallback) {
    ResizeObserverStub.instances.push(this);
  }

  observe(element: Element) {
    this.observed.push(element);
  }

  unobserve() {}

  /** Reports a size change, as the browser does after layout. */
  notify() {
    this.callback([], this as unknown as ResizeObserver);
  }
}

/** Replaces the global ResizeObserver with the stub and forgets the observers of earlier tests. */
export function installResizeObserverStub(): typeof ResizeObserverStub {
  ResizeObserverStub.instances = [];
  vi.stubGlobal('ResizeObserver', ResizeObserverStub);
  return ResizeObserverStub;
}
