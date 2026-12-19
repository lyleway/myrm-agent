'use client';

/**
 * Edit then approve on the real card: what the person did not touch goes back as it came, what they edited goes back
 * as the kind of value it was, and what cannot be that kind is refused where it was typed. The cases are the edit
 * vectors the harness reads too (`shared/config/approval_edit_vectors.json`); each one is typed into the card's boxes.
 */
import { fireEvent, render, screen } from '@testing-library/react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import SingleApprovalCard from '@/components/features/chat-window/SingleApprovalCard';
import { EDIT_VECTORS, editVectorById } from '@/lib/approval/__tests__/editVectors';
import { scopeToAllowAlwaysValue } from '@/lib/approval/allowAlwaysScope';
import type { ToolApprovalRequest } from '@/store/chat/types';

import { approvalRequest, kit } from './approvalKit';

const stableT = (key: string, values?: Record<string, unknown>) => (values ? `${key}:${JSON.stringify(values)}` : key);

vi.mock('next-intl', () => ({
  useLocale: () => 'en',
  useTranslations: () => stableT,
}));

vi.mock('sonner', async () => (await import('./approvalKit')).sonnerMock());

vi.mock('@/store/useDesktopInspectorStore', () => ({
  default: (selector: (state: { viewData: null }) => unknown) => selector({ viewData: null }),
  selectScopedDesktopViewData: () => null,
}));

vi.mock('@/store/useBrowserInspectorStore', () => ({
  default: (selector: (state: { viewData: null }) => unknown) => selector({ viewData: null }),
  selectScopedBrowserViewData: () => null,
}));

/** The box the edit view gives a key: the one beside the label that names it. */
function boxOf(key: string): HTMLInputElement | HTMLTextAreaElement {
  const box = screen.getByText(key, { selector: 'label' }).parentElement?.querySelector('input, textarea');
  if (!box) {
    throw new Error(`The edit view has no box for ${key}`);
  }
  return box as HTMLInputElement | HTMLTextAreaElement;
}

/**
 * Opens the edit view of a call, types the edits into its boxes, asks for a standing allowance when told to, and
 * confirms; returns what the card answered.
 */
function editAndConfirm(request: ToolApprovalRequest, edits: Record<string, string>, alwaysAllow = false) {
  const onResolve = vi.fn(async () => {});
  render(<SingleApprovalCard request={request} onResolve={onResolve} isLoading={false} />);
  fireEvent.click(screen.getByRole('button', { name: 'edit' }));
  for (const [key, text] of Object.entries(edits)) {
    fireEvent.change(boxOf(key), { target: { value: text } });
  }
  if (alwaysAllow) {
    fireEvent.click(screen.getByRole('checkbox', { name: 'allowAlwaysAfterEdit' }));
  }
  fireEvent.click(screen.getByRole('button', { name: 'confirmEdit' }));
  return onResolve;
}

const toolCall = (toolInput: Record<string, unknown>) => approvalRequest({ toolName: 'sql_query_tool', toolInput });

describe('SingleApprovalCard edit then approve', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it.each(EDIT_VECTORS.map((vector) => [vector.id, vector] as const))('answers as vector %s expects', (_id, vector) => {
    const onResolve = editAndConfirm(toolCall(vector.shown), vector.edits);

    if (vector.invalid.length > 0) {
      expect(onResolve).not.toHaveBeenCalled();
      expect(kit.toast.error).toHaveBeenCalledExactlyOnceWith(
        `editValidationError:${JSON.stringify({ fields: vector.invalid.join(', ') })}`,
      );
      for (const key of Object.keys(vector.shown)) {
        expect(boxOf(key).className.includes('border-destructive')).toBe(vector.invalid.includes(key));
      }
    } else if (vector.payload === null) {
      expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'approve', {
        allow_always: undefined,
        ttl_seconds: undefined,
        guidance: undefined,
      });
    } else {
      expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'edit', {
        edited_args: vector.payload,
        allow_always: false,
        ttl_seconds: undefined,
        guidance: undefined,
      });
    }
  });

  it('sends a call full of text that reads like other types back unchanged but for the one field edited', () => {
    const { shown } = editVectorById('text-shaped-like-other-types-stays-text');

    const onResolve = editAndConfirm(toolCall(shown), { body: '{"a": 2}' });

    expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'edit', {
      edited_args: { ...shown, body: '{"a": 2}' },
      allow_always: false,
      ttl_seconds: undefined,
      guidance: undefined,
    });
  });

  it('lists every key of a long call in the order of the call, in the preview and in the edit view', () => {
    const call = Object.fromEntries(Array.from({ length: 12 }, (_, index) => [`k${index + 1}`, `v${index + 1}`]));
    const keys = Object.keys(call);
    const onResolve = vi.fn(async () => {});

    const { container } = render(
      <SingleApprovalCard request={toolCall(call)} onResolve={onResolve} isLoading={false} />,
    );

    expect(Object.keys(JSON.parse(container.querySelector('pre')?.textContent ?? '{}'))).toEqual(keys);

    fireEvent.click(screen.getByRole('button', { name: 'edit' }));

    expect(screen.getAllByText(/^k\d+$/, { selector: 'label' }).map((label) => label.textContent)).toEqual(keys);
  });

  it('sends every key of a long call back with the last one, which only the edit view of every key can reach', () => {
    const call = Object.fromEntries(Array.from({ length: 12 }, (_, index) => [`k${index + 1}`, `v${index + 1}`]));

    const onResolve = editAndConfirm(toolCall(call), { k12: 'changed' });

    expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'edit', {
      edited_args: { ...call, k12: 'changed' },
      allow_always: false,
      ttl_seconds: undefined,
      guidance: undefined,
    });
  });

  describe('with a standing allowance asked for', () => {
    const call = { query: 'select 1', limit: 10 };
    const allowance = scopeToAllowAlwaysValue('tool', 'session');

    it('sends the allowance along with the edited call', () => {
      const onResolve = editAndConfirm(toolCall(call), { limit: '20' }, true);

      expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'edit', {
        edited_args: { ...call, limit: 20 },
        allow_always: allowance,
        ttl_seconds: -1,
        guidance: undefined,
      });
    });

    it('approves the call as it is, with the allowance, when nothing was edited', () => {
      const onResolve = editAndConfirm(toolCall(call), {}, true);

      expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'approve', {
        allow_always: allowance,
        ttl_seconds: -1,
        guidance: undefined,
      });
    });
  });

  describe('of a shell call', () => {
    const SPANS = { command_spans: [{ startIndex: 0, endIndex: 2 }], command_span_risks: ['safe'] };

    it('goes back whole, without the span metadata the harness added', () => {
      const request = approvalRequest({
        toolInput: { command: 'ls -la', timeout: 30, run_in_background: true, ...SPANS },
      });

      const onResolve = editAndConfirm(request, { command: 'ls -l' });

      expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'edit', {
        edited_args: { command: 'ls -l', timeout: 30, run_in_background: true },
        allow_always: false,
        ttl_seconds: undefined,
        guidance: undefined,
      });
    });

    const others = Object.fromEntries(Array.from({ length: 11 }, (_, index) => [`opt${index + 1}`, index + 1]));
    const longCall = approvalRequest({ toolInput: { ...others, command: 'ls -la', ...SPANS } });

    it('offers every argument of a long call, the command first', () => {
      render(<SingleApprovalCard request={longCall} onResolve={vi.fn(async () => {})} isLoading={false} />);
      fireEvent.click(screen.getByRole('button', { name: 'edit' }));

      const labels = screen.getAllByText(/^(command|opt\d+)$/, { selector: 'label' });
      expect(labels.map((label) => label.textContent)).toEqual(['command', ...Object.keys(others)]);
    });

    it('sends every argument of a long call back with the last one, edited', () => {
      const onResolve = editAndConfirm(longCall, { opt11: '99' });

      expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'edit', {
        edited_args: { ...others, command: 'ls -la', opt11: 99 },
        allow_always: false,
        ttl_seconds: undefined,
        guidance: undefined,
      });
    });

    it('is approved, not edited, when nothing was touched and an argument is null', () => {
      const request = approvalRequest({ toolInput: { command: 'ls -la', timeout: null, ...SPANS } });

      const onResolve = editAndConfirm(request, {});

      expect(onResolve).toHaveBeenCalledExactlyOnceWith('req-1', 'approve', {
        allow_always: undefined,
        ttl_seconds: undefined,
        guidance: undefined,
      });
    });

    it('keeps a command that reads like JSON as the text it is', () => {
      const request = approvalRequest({ toolInput: { command: 'ls -la', timeout: 30, ...SPANS } });

      const onResolve = editAndConfirm(request, { command: '{"broken":' });

      expect(onResolve.mock.calls[0]).toMatchObject(['req-1', 'edit', { edited_args: { command: '{"broken":' } }]);
    });
  });
});
