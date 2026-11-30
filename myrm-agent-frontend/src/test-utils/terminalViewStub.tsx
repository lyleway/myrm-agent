/**
 * [INPUT]
 * - @/components/features/terminal/TerminalView::TerminalViewHandle (type only)
 * - @/hooks/terminal/useTerminalConnection::TerminalConnectionState (type only)
 * - @/services/terminal::TerminalSize (type only)
 *
 * [OUTPUT]
 * - StubTerminalView: stands in for `LazyTerminalView`; renders a marker and records the props it was given
 * - terminalViewStub: what the screens under test handed it, and what its "screen" has selected
 *
 * [POS]
 * Test double of the terminal view for screens that host one (the workbench shell panel, the login terminal). Those
 * tests are about what the screen does around the view: which session it shows, what it does with the size and the
 * state the view reports, what it reads from the selection. The view itself is tested with a fake emulator. Use as
 * `vi.mock('.../LazyTerminalView', async () => ({ LazyTerminalView: (await import('@/test-utils/terminalViewStub')).StubTerminalView }))`.
 */

import { useEffect, useImperativeHandle, type Ref } from 'react';
import type { TerminalViewHandle } from '@/components/features/terminal/TerminalView';
import type { TerminalConnectionState } from '@/hooks/terminal/useTerminalConnection';
import type { TerminalSize } from '@/services/terminal';

interface StubTerminalViewProps {
  sessionId: string | null;
  onSize?: (size: TerminalSize) => void;
  onStateChange?: (state: TerminalConnectionState) => void;
  focusOnMount?: boolean;
  ref?: Ref<TerminalViewHandle>;
}

interface Recorded {
  props: Omit<StubTerminalViewProps, 'ref'> | null;
  /** What `getSelection` answers. */
  selection: string;
  focusCalls: number;
}

export const terminalViewStub: Recorded = { props: null, selection: '', focusCalls: 0 };

export function resetTerminalViewStub(): void {
  terminalViewStub.props = null;
  terminalViewStub.selection = '';
  terminalViewStub.focusCalls = 0;
}

export function StubTerminalView({ ref, ...props }: StubTerminalViewProps) {
  useImperativeHandle(ref, () => ({
    focus: () => {
      terminalViewStub.focusCalls += 1;
    },
    getSelection: () => terminalViewStub.selection,
  }));
  // Recorded once the screen is on show, which is when a test looks at it.
  useEffect(() => {
    terminalViewStub.props = props;
  });
  return <div data-testid="terminal-view" data-session={props.sessionId ?? ''} />;
}
