/**
 * [INPUT] CodeMirror EditorView / Text / Decoration
 * [OUTPUT] monaco 兼容对象、Range 与 StandaloneCodeEditor 适配门面、补全提供者注册表
 * [POS] CodeMirror 6 实现与既有 Monaco 调用方之间的隔离层；不改变调用方使用的焦点/选区/装饰/命令语义。
 */
import { EditorSelection, StateEffect, StateField } from '@codemirror/state';
import type { Text } from '@codemirror/state';
import { Decoration, EditorView } from '@codemirror/view';
import type { DecorationSet } from '@codemirror/view';
import type {
  CompletionItem,
  CompletionProvider,
  IRange,
  ISelectionRange,
  IDisposable,
  IPosition,
  ModelDeltaDecoration,
  Monaco,
  StandaloneCodeEditor,
} from '@/lib/code-editor-types';

export class Range implements ISelectionRange {
  constructor(
    public startLineNumber: number,
    public startColumn: number,
    public endLineNumber: number,
    public endColumn: number,
  ) {}

  isEmpty(): boolean {
    return this.startLineNumber === this.endLineNumber && this.startColumn === this.endColumn;
  }
}

export const KEY_CODE = { KeyS: 1, KeyB: 2, KeyI: 3, KeyK: 4 } as const;
const KEY_CODE_TO_CHAR: Record<number, string> = { 1: 's', 2: 'b', 3: 'i', 4: 'k' };
export const KEY_MOD = { CtrlCmd: 0x800, Shift: 0x400, Alt: 0x200 } as const;

const completionProviders = new Map<string, Set<CompletionProvider>>();

export function getCompletionProviders(languageId: string): CompletionProvider[] {
  return [...(completionProviders.get(languageId) ?? [])];
}

const languagesFacade: Monaco['languages'] = {
  CompletionItemKind: { Variable: 6 },
  registerCompletionItemProvider(languageId, provider) {
    const set = completionProviders.get(languageId) ?? new Set<CompletionProvider>();
    set.add(provider);
    completionProviders.set(languageId, set);
    return { dispose: () => set.delete(provider) };
  },
};

export const monacoFacade: Monaco = {
  Range,
  KeyMod: KEY_MOD,
  KeyCode: KEY_CODE,
  editor: { EndOfLineSequence: { LF: 0, CRLF: 1 } },
  languages: languagesFacade,
  typescript: {
    typescriptDefaults: { setDiagnosticsOptions: () => undefined },
    javascriptDefaults: { setDiagnosticsOptions: () => undefined },
  },
};

export function offsetToPosition(doc: Text, offset: number): IPosition {
  const clamped = Math.max(0, Math.min(offset, doc.length));
  const line = doc.lineAt(clamped);
  return { lineNumber: line.number, column: clamped - line.from + 1 };
}

export function positionToOffset(doc: Text, position: IPosition): number {
  const line = doc.line(Math.max(1, Math.min(position.lineNumber, doc.lines)));
  return Math.max(line.from, Math.min(line.from + Math.max(position.column - 1, 0), line.to));
}

function rangeToOffsets(doc: Text, range: IRange): { from: number; to: number } {
  const from = positionToOffset(doc, { lineNumber: range.startLineNumber, column: range.startColumn });
  const to = positionToOffset(doc, { lineNumber: range.endLineNumber, column: range.endColumn });
  return from <= to ? { from, to } : { from: to, to: from };
}

function createTextModelForDoc(doc: Text): {
  getValue(): string;
  getValueInRange(range: IRange): string;
  getLinesContent(): string[];
  setValue(): void;
} {
  return {
    getValue: () => doc.toString(),
    getValueInRange: (range) => {
      const { from, to } = rangeToOffsets(doc, range);
      return doc.sliceString(from, to);
    },
    getLinesContent: () => doc.toString().split('\n'),
    setValue: () => undefined,
  };
}

export const setLineHighlights = StateEffect.define<DecorationSet>();

export const lineHighlightField: StateField<DecorationSet> = StateField.define<DecorationSet>({
  create: () => Decoration.none,
  update: (value, transaction) => {
    for (const effect of transaction.effects) {
      if (effect.is(setLineHighlights)) {
        return effect.value;
      }
    }
    return value;
  },
  provide: (field) => EditorView.decorations.from(field),
});

interface SavedDecoration {
  startLine: number;
  endLine: number;
  className: string;
}

export class EditorFacade implements StandaloneCodeEditor {
  private decorationIds = 0;
  private decorations = new Map<string, SavedDecoration>();
  private selectionListeners = new Set<() => void>();
  private contentListeners = new Set<() => void>();
  private scrollListeners = new Set<(event: { scrollTop: number }) => void>();
  private readonly scrollHandler: () => void;

  constructor(private readonly view: EditorView) {
    this.scrollHandler = () => {
      const scrollTop = this.view.scrollDOM.scrollTop;
      for (const listener of this.scrollListeners) {
        listener({ scrollTop });
      }
    };
    this.view.scrollDOM.addEventListener('scroll', this.scrollHandler, { passive: true });
  }

  notifySelectionChanged(): void {
    for (const listener of this.selectionListeners) {
      listener();
    }
  }

  notifyContentChanged(): void {
    for (const listener of this.contentListeners) {
      listener();
    }
  }

  getModel() {
    const view = this.view;
    const model = createTextModelForDoc(view.state.doc);
    return {
      ...model,
      getValue: () => view.state.doc.toString(),
      setValue: (value: string) => {
        view.dispatch({ changes: { from: 0, to: view.state.doc.length, insert: value } });
      },
      getValueInRange: (range: IRange) => {
        const { from, to } = rangeToOffsets(view.state.doc, range);
        return view.state.doc.sliceString(from, to);
      },
      getLinesContent: () => view.state.doc.toString().split('\n'),
      setEOL: (_sequence: number) => undefined,
    };
  }

  getValue(): string {
    return this.view.state.doc.toString();
  }

  deltaDecorations(oldDecorations: string[], newDecorations: ModelDeltaDecoration[]): string[] {
    for (const id of oldDecorations) {
      this.decorations.delete(id);
    }
    const newIds: string[] = [];
    for (const decoration of newDecorations) {
      const id = `d${++this.decorationIds}`;
      this.decorations.set(id, {
        startLine: decoration.range.startLineNumber,
        endLine: decoration.range.endLineNumber,
        className: decoration.options.className ?? '',
      });
      newIds.push(id);
    }
    const ranges: Array<ReturnType<typeof Decoration.line> extends infer D ? { decoration: D; from: number } : never> = [];
    const doc = this.view.state.doc;
    for (const saved of this.decorations.values()) {
      if (!saved.className) {
        continue;
      }
      const start = Math.max(1, Math.min(saved.startLine, doc.lines));
      const end = Math.max(start, Math.min(saved.endLine, doc.lines));
      for (let line = start; line <= end; line += 1) {
        ranges.push({ decoration: Decoration.line({ class: saved.className }), from: doc.line(line).from });
      }
    }
    ranges.sort((a, b) => a.from - b.from);
    const set = Decoration.set(
      ranges.map((item) => item.decoration.range(item.from)),
      true,
    );
    this.view.dispatch({ effects: setLineHighlights.of(set) });
    return newIds;
  }

  revealLineInCenter(lineNumber: number): void {
    const doc = this.view.state.doc;
    const line = doc.line(Math.max(1, Math.min(lineNumber, doc.lines)));
    this.view.dispatch({ effects: EditorView.scrollIntoView(line.from, { y: 'center' }) });
  }

  getSelection(): ISelectionRange | null {
    const selection = this.view.state.selection.main;
    const from = Math.min(selection.anchor, selection.head);
    const to = Math.max(selection.anchor, selection.head);
    const start = offsetToPosition(this.view.state.doc, from);
    const end = offsetToPosition(this.view.state.doc, to);
    return new Range(start.lineNumber, start.column, end.lineNumber, end.column);
  }

  setSelection(range: IRange): void {
    const { from, to } = rangeToOffsets(this.view.state.doc, range);
    this.view.dispatch({ selection: EditorSelection.create([EditorSelection.range(from, to)]) });
  }

  executeEdits(
    _source: string | undefined,
    edits: Array<{ range: IRange; text: string; forceMoveMarkers?: boolean }>,
  ): boolean {
    const changes = edits
      .map((edit) => ({ ...rangeToOffsets(this.view.state.doc, edit.range), insert: edit.text }))
      .sort((a, b) => a.from - b.from);
    this.view.dispatch({ changes });
    return true;
  }

  addCommand(keybinding: number, handler: () => void): string | null {
    const code = keybinding & 0xff;
    const char = KEY_CODE_TO_CHAR[code];
    if (!char) {
      return null;
    }
    const modifiers: string[] = [];
    if (keybinding & KEY_MOD.CtrlCmd) {
      modifiers.push('Mod');
    }
    if (keybinding & KEY_MOD.Shift) {
      modifiers.push('Shift');
    }
    if (keybinding & KEY_MOD.Alt) {
      modifiers.push('Alt');
    }
    const key = [...modifiers, char].join('-');
    this.keyBindings.set(key, handler);
    this.onKeyBindingChange?.();
    return key;
  }

  private keyBindings = new Map<string, () => void>();
  onKeyBindingChange: (() => void) | null = null;

  getKeyBindings(): Array<{ key: string; run: () => boolean }> {
    return [...this.keyBindings.entries()].map(([key, handler]) => ({
      key,
      run: () => {
        handler();
        return true;
      },
    }));
  }

  onDidChangeCursorSelection(listener: () => void): IDisposable {
    this.selectionListeners.add(listener);
    return { dispose: () => this.selectionListeners.delete(listener) };
  }

  onDidChangeModelContent(listener: () => void): IDisposable {
    this.contentListeners.add(listener);
    return { dispose: () => this.contentListeners.delete(listener) };
  }

  onDidScrollChange(listener: (event: { scrollTop: number }) => void): IDisposable {
    this.scrollListeners.add(listener);
    return { dispose: () => this.scrollListeners.delete(listener) };
  }

  getScrolledVisiblePosition(position: IPosition): { top: number; left: number; height: number } | null {
    const offset = positionToOffset(this.view.state.doc, position);
    const coords = this.view.coordsAtPos(offset);
    if (!coords) {
      return null;
    }
    const rect = this.view.dom.getBoundingClientRect();
    return {
      top: coords.top - rect.top,
      left: coords.left - rect.left,
      height: Math.max(coords.bottom - coords.top, 1),
    };
  }

  getDomNode(): HTMLElement {
    return this.view.dom;
  }

  getLayoutInfo(): { height: number } {
    return { height: this.view.scrollDOM.clientHeight || this.view.dom.clientHeight };
  }

  getScrollHeight(): number {
    return this.view.scrollDOM.scrollHeight;
  }

  getScrollTop(): number {
    return this.view.scrollDOM.scrollTop;
  }

  setScrollTop(value: number): void {
    this.view.scrollDOM.scrollTop = value;
  }

  focus(): void {
    this.view.focus();
  }

  saveViewState(): { anchor: number; head: number; scrollTop: number } | null {
    const selection = this.view.state.selection.main;
    return { anchor: selection.anchor, head: selection.head, scrollTop: this.view.scrollDOM.scrollTop };
  }

  restoreViewState(state: { anchor: number; head: number; scrollTop: number } | null): void {
    if (!state) {
      return;
    }
    this.view.dispatch({ selection: { anchor: state.anchor, head: state.head } });
    this.view.scrollDOM.scrollTop = state.scrollTop;
  }

  dispose(): void {
    this.view.scrollDOM.removeEventListener('scroll', this.scrollHandler);
    this.view.destroy();
  }
}

export function completionSourceForLanguage(languageId: string) {
  return async (context: {
    state: { doc: Text };
    pos: number;
  }): Promise<{ from: number; options: Array<{ label: string; apply: string; detail?: string; type?: string }> } | null> => {
    const providers = getCompletionProviders(languageId);
    if (providers.length === 0) {
      return null;
    }
    const doc = context.state.doc;
    const model = createTextModelForDoc(doc);
    const position = offsetToPosition(doc, context.pos);
    const options: Array<{ label: string; apply: string; detail?: string; type?: string }> = [];
    for (const provider of providers) {
      const result = await provider.provideCompletionItems(model, position);
      for (const suggestion of result.suggestions as CompletionItem[]) {
        const label = typeof suggestion.label === 'string' ? suggestion.label : suggestion.label.label;
        options.push({
          label,
          apply: suggestion.insertText,
          detail: suggestion.detail,
          type: suggestion.kind === 6 ? 'variable' : undefined,
        });
      }
    }
    return options.length > 0 ? { from: context.pos, options } : null;
  };
}
