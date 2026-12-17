import React, { useState, type ComponentProps } from 'react';
import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import EditModeView from '../EditModeView';
import type { AllowAlwaysDuration, AllowAlwaysScope } from '@/lib/approval/allowAlwaysScope';
import { initialEditedArgs, type InputEntry } from '@/lib/approval/editedArgs';

vi.mock('next-intl', () => ({
  useTranslations: () => {
    const messages: Record<string, string> = {
      editTitle: 'Edit Command & Arguments',
      confirmEdit: 'Confirm & Run Edited',
      cancel: 'Cancel',
      expired: 'This approval has expired',
      allowAlwaysAfterEdit: 'Remember and allow future matching calls',
      'allowAlwaysConfirm.scopeExact': 'Exact Command',
      'allowAlwaysConfirm.scopePattern': 'Similar Commands',
      'allowAlwaysConfirm.scopeTool': 'This Tool Only',
      'allowAlwaysConfirm.scopePermission': 'All Tools of This Type',
      'allowAlwaysConfirm.scopeExactDesc': 'Only auto-allow exact match',
      'allowAlwaysConfirm.scopePatternDesc': 'Auto-allow starting same way',
      'allowAlwaysConfirm.scopeToolDesc': 'Auto-allow all future calls to tool',
      'allowAlwaysConfirm.scopePermissionDesc': 'Auto-allow all in category',
      'allowAlwaysConfirm.scopePatternPreview': 'Will allow: {pattern}',
      'allowAlwaysConfirm.scopePatternUnavailable': 'Pattern matching unavailable',
      'allowAlwaysConfirm.durationSession': 'Current Session Only (Recommended)',
      'allowAlwaysConfirm.duration15m': '15 Minutes (Temporary Batch Run)',
      'allowAlwaysConfirm.duration1h': '1 Hour (Active Debugging)',
      'allowAlwaysConfirm.durationPermanent': 'Permanent (High Risk)',
      'allowAlwaysConfirm.durationSessionDesc': 'Auto-revokes when chat ends or refreshes.',
      'allowAlwaysConfirm.duration15mDesc': 'Skips approvals for 15 minutes.',
      'allowAlwaysConfirm.duration1hDesc': 'Skips approvals for 1 hour.',
      'allowAlwaysConfirm.durationPermanentDesc': 'Permanently bypasses approval.',
    };
    return (key: string, params?: Record<string, string>) => {
      let msg = messages[key] ?? key;
      if (params) {
        Object.entries(params).forEach(([k, v]) => {
          msg = msg.replace(`{${k}}`, v);
        });
      }
      return msg;
    };
  },
}));

function EditModeTestWrapper(props: {
  initialAllowAlways?: boolean;
  initialDuration?: AllowAlwaysDuration;
  onConfirmMock?: () => void;
  onCancelMock?: () => void;
}) {
  const [editedArgs, setEditedArgs] = useState<Record<string, string>>({ command: 'ls -la' });
  const [allowAlways, setAllowAlways] = useState(props.initialAllowAlways ?? true);
  const [scope, setScope] = useState<AllowAlwaysScope>('exact');
  const [duration, setDuration] = useState<AllowAlwaysDuration>(props.initialDuration ?? 'session');

  return (
    <EditModeView
      editedArgs={editedArgs}
      setEditedArgs={setEditedArgs}
      inputEntries={[['command', 'ls -la']]}
      isSingleStringParam={true}
      editValidationErrors={[]}
      allowAlwaysInEdit={allowAlways}
      setAllowAlwaysInEdit={setAllowAlways}
      allowAlwaysScopeInEdit={scope}
      setAllowAlwaysScopeInEdit={setScope}
      allowAlwaysDurationInEdit={duration}
      setAllowAlwaysDurationInEdit={setDuration}
      permissionTypeLabel="Terminal Execution"
      toolName="bash"
      shellCommand="ls -la"
      requestId="req-test-123"
      onConfirm={props.onConfirmMock ?? vi.fn()}
      onCancel={props.onCancelMock ?? vi.fn()}
      isLoading={false}
    />
  );
}

describe('EditModeView Duration & Scope Gates', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders duration selector and description when allowAlwaysInEdit is active', () => {
    render(<EditModeTestWrapper initialAllowAlways={true} initialDuration="session" />);

    expect(screen.getByText('Remember and allow future matching calls')).toBeInTheDocument();
    expect(screen.getByText('Current Session Only (Recommended)')).toBeInTheDocument();
    expect(screen.getByText('Auto-revokes when chat ends or refreshes.')).toBeInTheDocument();
  });

  it('renders different duration description when duration is 15m', () => {
    render(<EditModeTestWrapper initialAllowAlways={true} initialDuration="15m" />);

    expect(screen.getByText('15 Minutes (Temporary Batch Run)')).toBeInTheDocument();
    expect(screen.getByText('Skips approvals for 15 minutes.')).toBeInTheDocument();
  });

  it('triggers onConfirm when confirm button is clicked', () => {
    const handleConfirm = vi.fn();
    render(<EditModeTestWrapper onConfirmMock={handleConfirm} />);

    const confirmBtn = screen.getByRole('button', { name: 'Confirm & Run Edited' });
    fireEvent.click(confirmBtn);

    expect(handleConfirm).toHaveBeenCalledTimes(1);
  });
});

/** The box the view gives a key: the one beside the label that names it. */
function boxOf(key: string): HTMLInputElement | HTMLTextAreaElement {
  const box = screen.getByText(key, { selector: 'label' }).parentElement?.querySelector('input, textarea');
  if (!box) {
    throw new Error(`The edit view has no box for ${key}`);
  }
  return box as HTMLInputElement | HTMLTextAreaElement;
}

function EditManyTestWrapper(props: { entries: InputEntry[]; editValidationErrors?: string[] }) {
  const [editedArgs, setEditedArgs] = useState(() => initialEditedArgs(props.entries));

  return (
    <EditModeView
      editedArgs={editedArgs}
      setEditedArgs={setEditedArgs}
      inputEntries={props.entries}
      isSingleStringParam={false}
      editValidationErrors={props.editValidationErrors ?? []}
      allowAlwaysInEdit={false}
      setAllowAlwaysInEdit={vi.fn()}
      allowAlwaysScopeInEdit="exact"
      setAllowAlwaysScopeInEdit={vi.fn()}
      permissionTypeLabel="Database query"
      toolName="sql_query_tool"
      requestId="req-many"
      onConfirm={vi.fn()}
      onCancel={vi.fn()}
      isLoading={false}
      hideAllowAlways
    />
  );
}

describe('EditModeView boxes of a call with many arguments', () => {
  const entries: InputEntry[] = [
    ['query', 'select 1'],
    ['script', 'line1\nline2\nline3'],
    ['options', { depth: 2 }],
    ['limit', 10],
    ['note', null],
  ];

  it('gives every key a box in the order of the call: multi-line where the value spans lines, one line elsewhere', () => {
    render(<EditManyTestWrapper entries={entries} />);

    expect([...document.querySelectorAll('label')].map((label) => label.textContent)).toEqual(
      entries.map(([key]) => key),
    );
    expect(entries.map(([key]) => boxOf(key).tagName)).toEqual(['INPUT', 'TEXTAREA', 'TEXTAREA', 'INPUT', 'INPUT']);
  });

  it('keeps the line breaks that were not touched when one character changes', () => {
    render(<EditManyTestWrapper entries={entries} />);

    fireEvent.change(boxOf('script'), { target: { value: 'line1\nline2X\nline3' } });

    expect(boxOf('script')).toHaveValue('line1\nline2X\nline3');
    expect(boxOf('query')).toHaveValue('select 1');
    expect(boxOf('options')).toHaveValue('{\n  "depth": 2\n}');
  });

  it('writes what is typed into a one-line box under its own key, leaving the other boxes as they were', () => {
    render(<EditManyTestWrapper entries={entries} />);

    fireEvent.change(boxOf('query'), { target: { value: 'select 2' } });

    expect(boxOf('query')).toHaveValue('select 2');
    expect(boxOf('script')).toHaveValue('line1\nline2\nline3');
    expect(boxOf('limit')).toHaveValue('10');
  });

  it('keeps the same multi-line box under the cursor when the last line break is deleted', () => {
    render(<EditManyTestWrapper entries={entries} />);
    const box = boxOf('script');
    box.focus();

    fireEvent.change(box, { target: { value: 'line1line2line3' } });

    expect(boxOf('script')).toBe(box);
    expect(box).toHaveFocus();
  });

  it('marks the box of a refused field, whichever kind it is', () => {
    render(<EditManyTestWrapper entries={entries} editValidationErrors={['options', 'limit']} />);

    expect(entries.map(([key]) => boxOf(key).className.includes('border-destructive'))).toEqual([
      false,
      false,
      true,
      true,
      false,
    ]);
  });

  it('sizes a multi-line box to its text, between three and twelve rows', () => {
    const lines = (count: number) => Array.from({ length: count }, (_, index) => `line${index}`).join('\n');
    render(
      <EditManyTestWrapper
        entries={[
          ['short', lines(2)],
          ['medium', lines(5)],
          ['long', lines(40)],
        ]}
      />,
    );

    const rowsOf = (key: string) => (boxOf(key) as HTMLTextAreaElement).rows;
    expect([rowsOf('short'), rowsOf('medium'), rowsOf('long')]).toEqual([3, 5, 12]);
  });
});

function viewProps(overrides: Partial<ComponentProps<typeof EditModeView>> = {}): ComponentProps<typeof EditModeView> {
  return {
    editedArgs: { command: 'git status -s' },
    setEditedArgs: vi.fn(),
    inputEntries: [['command', 'git status -s']],
    isSingleStringParam: true,
    editValidationErrors: [],
    allowAlwaysInEdit: true,
    setAllowAlwaysInEdit: vi.fn(),
    allowAlwaysScopeInEdit: 'exact',
    setAllowAlwaysScopeInEdit: vi.fn(),
    allowAlwaysDurationInEdit: 'session',
    setAllowAlwaysDurationInEdit: vi.fn(),
    permissionTypeLabel: 'Terminal Execution',
    toolName: 'bash',
    shellCommand: 'git status -s',
    requestId: 'req-allow',
    onConfirm: vi.fn(),
    onCancel: vi.fn(),
    isLoading: false,
    ...overrides,
  };
}

const CONFIRM = 'Confirm & Run Edited';

describe('EditModeView allowance asked for with the edit', () => {
  it.each([
    ['exact', 'Only auto-allow exact match'],
    ['pattern', 'Auto-allow starting same way'],
    ['tool', 'Auto-allow all future calls to tool'],
    ['permission', 'Auto-allow all in category'],
  ] as const)('explains the %s scope', (scope, explanation) => {
    render(<EditModeView {...viewProps({ allowAlwaysScopeInEdit: scope })} />);

    expect(screen.getByText(explanation)).toBeInTheDocument();
  });

  it.each([
    ['1h', 'Skips approvals for 1 hour.'],
    ['permanent', 'Permanently bypasses approval.'],
  ] as const)('explains the %s duration', (duration, explanation) => {
    render(<EditModeView {...viewProps({ allowAlwaysDurationInEdit: duration })} />);

    expect(screen.getByText(explanation)).toBeInTheDocument();
  });

  it('hands the scope and the duration picked from their lists back', () => {
    const setScope = vi.fn();
    const setDuration = vi.fn();
    render(
      <EditModeView
        {...viewProps({ setAllowAlwaysScopeInEdit: setScope, setAllowAlwaysDurationInEdit: setDuration })}
      />,
    );
    const [scopeList, durationList] = screen.getAllByRole('combobox');

    fireEvent.keyDown(scopeList, { key: 'Enter' });
    fireEvent.click(screen.getByRole('option', { name: 'Similar Commands' }));
    fireEvent.keyDown(durationList, { key: 'Enter' });
    fireEvent.click(screen.getByRole('option', { name: '1 Hour (Active Debugging)' }));

    expect(setScope).toHaveBeenCalledExactlyOnceWith('pattern');
    expect(setDuration).toHaveBeenCalledExactlyOnceWith('1h');
  });

  it('turns the allowance on and off with its checkbox, and shows its choices only while it is on', () => {
    const setAllowAlways = vi.fn();
    const checkbox = () => screen.getByRole('checkbox', { name: 'Remember and allow future matching calls' });
    const { rerender } = render(
      <EditModeView {...viewProps({ allowAlwaysInEdit: false, setAllowAlwaysInEdit: setAllowAlways })} />,
    );
    expect(screen.queryByRole('combobox')).toBeNull();
    fireEvent.click(checkbox());

    rerender(<EditModeView {...viewProps({ allowAlwaysInEdit: true, setAllowAlwaysInEdit: setAllowAlways })} />);
    expect(screen.getAllByRole('combobox')).toHaveLength(2);
    fireEvent.click(checkbox());

    expect(setAllowAlways.mock.calls).toEqual([[true], [false]]);
  });

  it('shows no duration list when the surface offers none', () => {
    render(<EditModeView {...viewProps({ setAllowAlwaysDurationInEdit: undefined })} />);

    expect(screen.getAllByRole('combobox')).toHaveLength(1);
  });

  it('previews the pattern of the command typed into the box, or of the call while the box is blank', () => {
    const { rerender } = render(
      <EditModeView {...viewProps({ allowAlwaysScopeInEdit: 'pattern', editedArgs: { command: 'docker ps -a' } })} />,
    );
    expect(screen.getByText('Will allow: docker ps *')).toBeInTheDocument();

    rerender(<EditModeView {...viewProps({ allowAlwaysScopeInEdit: 'pattern', editedArgs: { command: '   ' } })} />);

    expect(screen.getByText('Will allow: git status *')).toBeInTheDocument();
  });

  it('says a compound command has no pattern, and will not confirm a remembered pattern that way', () => {
    render(
      <EditModeView {...viewProps({ allowAlwaysScopeInEdit: 'pattern', editedArgs: { command: 'ls && pwd' } })} />,
    );

    expect(screen.getByText('Pattern matching unavailable')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: CONFIRM })).toBeDisabled();
  });

  it.each([
    ['another scope is chosen', { allowAlwaysScopeInEdit: 'exact' }],
    ['no allowance is asked for', { allowAlwaysScopeInEdit: 'pattern', allowAlwaysInEdit: false }],
    ['the call has no command', { allowAlwaysScopeInEdit: 'pattern', shellCommand: '', isSingleStringParam: false }],
  ] as const)('still confirms a command without a pattern when %s', (_when, overrides) => {
    render(<EditModeView {...viewProps({ editedArgs: { command: 'ls && pwd' }, ...overrides })} />);

    expect(screen.getByRole('button', { name: CONFIRM })).toBeEnabled();
  });

  it('holds the confirm button and says why once the approval has expired', () => {
    render(<EditModeView {...viewProps({ isExpired: true })} />);

    expect(screen.getByText('This approval has expired')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: CONFIRM })).toBeDisabled();
  });

  it('holds both buttons while the answer is being sent, and cancels otherwise', () => {
    const onCancel = vi.fn();
    const { rerender } = render(<EditModeView {...viewProps({ onCancel })} />);
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }));
    expect(onCancel).toHaveBeenCalledOnce();

    rerender(<EditModeView {...viewProps({ onCancel, isLoading: true })} />);

    expect(screen.getByRole('button', { name: 'Cancel' })).toBeDisabled();
    expect(screen.getByRole('button', { name: CONFIRM })).toBeDisabled();
  });

  it('writes what is typed into the only box under its key', () => {
    const setEditedArgs = vi.fn();
    render(<EditModeView {...viewProps({ setEditedArgs })} />);

    fireEvent.change(screen.getByRole('textbox'), { target: { value: 'git log' } });

    expect(setEditedArgs).toHaveBeenCalledExactlyOnceWith({ command: 'git log' });
  });
});
