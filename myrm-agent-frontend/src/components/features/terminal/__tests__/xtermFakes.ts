/**
 * [OUTPUT]
 * - FakeTerminal / FakeFitAddon / FakeWebLinksAddon: stand-ins for the `@xterm/*` classes that record what the view does to them
 * - FakeResizeObserver: a ResizeObserver the test can trigger
 *
 * [POS]
 * Test doubles of the emulator. jsdom has no layout, so a real terminal cannot measure itself or render; the view's own
 * wiring (what it sends, when it refits, how it is coloured) is what these let the tests check. Used with
 * `vi.mock('@xterm/xterm', () => ({ Terminal: FakeTerminal }))` and the like.
 */

import type { ITheme } from '@xterm/xterm';

interface Disposable {
  dispose: () => void;
}

interface ResizeEvent {
  cols: number;
  rows: number;
}

export class FakeTerminal {
  static instances: FakeTerminal[] = [];

  static get last(): FakeTerminal {
    const terminal = FakeTerminal.instances[FakeTerminal.instances.length - 1];
    if (!terminal) {
      throw new Error('No terminal was constructed');
    }
    return terminal;
  }

  cols = 80;
  rows = 24;
  options: { theme?: ITheme; [name: string]: unknown };
  modes = { applicationCursorKeysMode: false };
  written: Uint8Array[] = [];
  resetCalls = 0;
  focusCalls = 0;
  disposed = false;
  selection = '';
  opened: HTMLElement | null = null;
  addons: object[] = [];
  keyHandler: ((event: KeyboardEvent) => boolean) | null = null;
  private dataHandlers = new Set<(data: string) => void>();
  private resizeHandlers = new Set<(event: ResizeEvent) => void>();

  constructor(options: { theme?: ITheme; [name: string]: unknown }) {
    this.options = options;
    FakeTerminal.instances.push(this);
  }

  loadAddon(addon: { activate?: (terminal: FakeTerminal) => void }): void {
    this.addons.push(addon);
    addon.activate?.(this);
  }

  open(host: HTMLElement): void {
    this.opened = host;
  }

  write(data: Uint8Array): void {
    this.written.push(data);
  }

  reset(): void {
    this.resetCalls += 1;
  }

  focus(): void {
    this.focusCalls += 1;
  }

  dispose(): void {
    this.disposed = true;
  }

  hasSelection(): boolean {
    return this.selection !== '';
  }

  getSelection(): string {
    return this.selection;
  }

  attachCustomKeyEventHandler(handler: (event: KeyboardEvent) => boolean): void {
    this.keyHandler = handler;
  }

  onData(handler: (data: string) => void): Disposable {
    this.dataHandlers.add(handler);
    return { dispose: () => this.dataHandlers.delete(handler) };
  }

  onResize(handler: (event: ResizeEvent) => void): Disposable {
    this.resizeHandlers.add(handler);
    return { dispose: () => this.resizeHandlers.delete(handler) };
  }

  /** The person typed `data`. */
  type(data: string): void {
    this.dataHandlers.forEach((handler) => handler(data));
  }

  /** The grid changed to `cols` by `rows`, as it does when a fit finds a different size. */
  resizeTo(cols: number, rows: number): void {
    this.cols = cols;
    this.rows = rows;
    this.resizeHandlers.forEach((handler) => handler({ cols, rows }));
  }
}

export class FakeFitAddon {
  /** What the next fit finds; `null` keeps the size as it is. */
  static nextSize: ResizeEvent | null = null;
  static instances: FakeFitAddon[] = [];

  fitCalls = 0;
  private terminal: FakeTerminal | null = null;

  constructor() {
    FakeFitAddon.instances.push(this);
  }

  activate(terminal: FakeTerminal): void {
    this.terminal = terminal;
  }

  fit(): void {
    this.fitCalls += 1;
    const size = FakeFitAddon.nextSize;
    if (size && this.terminal && (size.cols !== this.terminal.cols || size.rows !== this.terminal.rows)) {
      this.terminal.resizeTo(size.cols, size.rows);
    }
  }
}

export class FakeWebLinksAddon {
  static last: FakeWebLinksAddon | null = null;

  readonly handler: (event: MouseEvent, uri: string) => void;

  constructor(handler: (event: MouseEvent, uri: string) => void) {
    this.handler = handler;
    FakeWebLinksAddon.last = this;
  }
}

export class FakeResizeObserver {
  static instances: FakeResizeObserver[] = [];

  observed: Element | null = null;
  disconnected = false;

  constructor(private readonly callback: ResizeObserverCallback) {
    FakeResizeObserver.instances.push(this);
  }

  observe(element: Element): void {
    this.observed = element;
  }

  unobserve(): void {}

  disconnect(): void {
    this.disconnected = true;
  }

  /** The box of the observed element changed. */
  trigger(): void {
    this.callback([], this as unknown as ResizeObserver);
  }
}

/** Forgets what earlier tests built, so each starts from nothing. */
export function resetXtermFakes(): void {
  FakeTerminal.instances = [];
  FakeFitAddon.instances = [];
  FakeFitAddon.nextSize = null;
  FakeWebLinksAddon.last = null;
  FakeResizeObserver.instances = [];
}
