import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';
import React from 'react';
import { WorkflowRecorderModal } from '../WorkflowRecorderModal';
import * as skillService from '@/services/skill/recorder';

const stableT = (key: string, params?: Record<string, unknown>) => {
  if (params && 'count' in params) {
    return `${key} (${params.count})`;
  }
  return key;
};

vi.mock('next-intl', () => ({
  useTranslations: () => stableT,
}));

vi.mock('@/services/skill/recorder', () => ({
  startDesktopRecording: vi.fn().mockResolvedValue({
    session_id: 'rec-123',
    status: 'recording',
    started_at: 1000,
    capture_active: true,
    capture_error: null,
  }),
  stopDesktopRecording: vi
    .fn()
    .mockResolvedValue({ session_id: 'rec-123', status: 'stopped', event_count: 2, duration_seconds: 5 }),
  recordDesktopEvent: vi.fn().mockResolvedValue({ status: 'ok', recorded_count: 1 }),
  // Live session polling; the capture state is asserted through dialog copy, not the count.
  getDesktopRecordingSession: vi.fn().mockResolvedValue({
    session_id: 'rec-123',
    status: 'recording',
    events_count: 2,
    capture_active: true,
    capture_error: null,
  }),
  analyzeDesktopPlan: vi.fn().mockResolvedValue({
    plan: {
      name: 'Test Workflow Skill',
      description: 'Automated test workflow',
      intent: 'Automates actions',
      steps: [
        {
          step_id: 'step-1',
          title: 'Switch to Excel',
          description: 'Activate Excel spreadsheet',
          target_app: 'Excel',
        },
      ],
      variables: { val_1: 'sample' },
      allowed_tools: ['shell_execute'],
    },
    event_count: 2,
    validation_errors: [],
  }),
  compileDesktopPlan: vi.fn().mockResolvedValue({
    markdown_content: '---\nname: test-workflow-skill\n---\n# Test Workflow Skill',
    validation_errors: [],
  }),
  publishDesktopSkill: vi.fn().mockResolvedValue({
    skill_id: 'test-workflow-skill',
    skill_name: 'Test Workflow Skill',
    status: 'published',
    file_path: '/skills/test-workflow-skill/SKILL.md',
  }),
}));

// Drives the dialog from the idle view to the plan review step with the mocked demonstration.
async function openReviewStep(): Promise<void> {
  fireEvent.click(screen.getByText('startRecording'));
  await waitFor(() => expect(screen.getByText('stopAndAnalyze')).toBeInTheDocument());
  fireEvent.click(screen.getByText('stopAndAnalyze'));
  await waitFor(() => expect(screen.getByDisplayValue('Switch to Excel')).toBeInTheDocument());
}

describe('WorkflowRecorderModal', () => {
  it('renders correctly and completes the recording, review and compilation cycle', async () => {
    const handleClose = vi.fn();
    const handlePublished = vi.fn();

    render(<WorkflowRecorderModal isOpen={true} onClose={handleClose} onPublished={handlePublished} />);

    expect(screen.getByText('title')).toBeInTheDocument();
    expect(screen.getByText('startRecording')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('workflowNamePlaceholder')).toBeInTheDocument();
    expect(screen.getByPlaceholderText('intentHintPlaceholder')).toBeInTheDocument();

    // 1. Click Start Recording
    fireEvent.click(screen.getByText('startRecording'));
    await waitFor(() => {
      expect(screen.getByText('recordingActive')).toBeInTheDocument();
    });

    // 2. Click Stop and Analyze
    fireEvent.click(screen.getByText('stopAndAnalyze'));
    await waitFor(() => {
      expect(screen.getByText('reviewStepsTitle')).toBeInTheDocument();
      expect(screen.getByDisplayValue('Switch to Excel')).toBeInTheDocument();
    });
    expect(screen.getByLabelText('deleteStep')).toBeInTheDocument();

    // 3. Test Add Step
    const addBtn = screen.getByText('addStep');
    fireEvent.click(addBtn);
    expect(screen.getByDisplayValue('New Custom Action')).toBeInTheDocument();

    // 4. Click Compile & Preview
    fireEvent.click(screen.getByText('compilePreview'));
    await waitFor(() => {
      expect(screen.getByText('previewTitle')).toBeInTheDocument();
    });

    // 5. Click Publish Skill
    fireEvent.click(screen.getByText('publishSkill'));
    await waitFor(() => {
      expect(screen.getByText('publishSuccessTitle')).toBeInTheDocument();
      expect(handlePublished).toHaveBeenCalledWith('Test Workflow Skill');
    });
  });

  it('sends the edited step to the compiler with its other fields intact', async () => {
    const compile = vi.mocked(skillService.compileDesktopPlan);
    render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);
    await openReviewStep();

    fireEvent.change(screen.getByDisplayValue('Switch to Excel'), { target: { value: 'Open the workbook' } });
    fireEvent.change(screen.getByDisplayValue('Activate Excel spreadsheet'), {
      target: { value: 'Open the quarterly workbook' },
    });
    fireEvent.click(screen.getByText('compilePreview'));

    await waitFor(() => expect(screen.getByText('previewTitle')).toBeInTheDocument());
    expect(compile.mock.calls.at(-1)?.[0].steps).toEqual([
      {
        step_id: 'step-1',
        title: 'Open the workbook',
        description: 'Open the quarterly workbook',
        target_app: 'Excel',
      },
    ]);
  });

  it('numbers an added step after the existing ones and drops a deleted step from the plan', async () => {
    const compile = vi.mocked(skillService.compileDesktopPlan);
    render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);
    await openReviewStep();

    fireEvent.click(screen.getByText('addStep'));
    fireEvent.click(screen.getAllByLabelText('deleteStep')[0]);
    expect(screen.queryByDisplayValue('Switch to Excel')).not.toBeInTheDocument();
    fireEvent.click(screen.getByText('compilePreview'));

    await waitFor(() => expect(screen.getByText('previewTitle')).toBeInTheDocument());
    expect(compile.mock.calls.at(-1)?.[0].steps.map((step) => step.step_id)).toEqual(['step-2']);
  });

  it('does not render when isOpen is false', () => {
    const { container } = render(<WorkflowRecorderModal isOpen={false} onClose={vi.fn()} />);
    expect(container.firstChild).toBeNull();
  });

  it('surfaces a capture that stops mid-recording', async () => {
    const sessionPoll = vi.mocked(skillService.getDesktopRecordingSession);
    // Capture was running at start, then the platform reported it stopped (e.g. the user
    // revoked Accessibility access) — the dialog must stop implying a recording is running.
    sessionPoll.mockResolvedValue({
      session_id: 'rec-123',
      status: 'recording',
      events_count: 5,
      events_dropped: 0,
      capture_active: false,
      capture_error: 'desktop_capture_permission_required',
    });

    render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);
    fireEvent.click(screen.getByText('startRecording'));

    await waitFor(() => {
      expect(screen.getByText('captureUnavailableTitle')).toBeInTheDocument();
    });
    // The guidance must be actionable, not a generic notice.
    expect(screen.getByText('capturePermissionNotice')).toBeInTheDocument();
  });

  it('stops the server-side capture when closed mid-recording', async () => {
    const stopMock = vi.mocked(skillService.stopDesktopRecording);
    stopMock.mockClear();

    render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);
    fireEvent.click(screen.getByText('startRecording'));
    await waitFor(() => {
      expect(screen.getByText('recordingActive')).toBeInTheDocument();
    });

    // Dismissing the dialog must not leave the platform capture loop running.
    fireEvent.click(screen.getByLabelText('Close'));

    await waitFor(() => {
      expect(stopMock).toHaveBeenCalled();
    });
  });

  it('does not call stop when closing without an active recording', async () => {
    const stopMock = vi.mocked(skillService.stopDesktopRecording);
    stopMock.mockClear();

    render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);
    fireEvent.click(screen.getByLabelText('Close'));

    expect(stopMock).not.toHaveBeenCalled();
  });

  it('resets to a fresh session when reopened after being dismissed', async () => {
    const { rerender } = render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);

    fireEvent.click(screen.getByText('startRecording'));
    await waitFor(() => {
      expect(screen.getByText('recordingActive')).toBeInTheDocument();
    });

    // Close, then reopen: the dialog must not still claim a previous recording is in progress.
    rerender(<WorkflowRecorderModal isOpen={false} onClose={vi.fn()} />);
    rerender(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);

    expect(screen.getByText('startRecording')).toBeInTheDocument();
    expect(screen.queryByText('recordingActive')).not.toBeInTheDocument();
  });

  it('shows permission guidance while capture is paused waiting for access', async () => {
    const sessionPoll = vi.mocked(skillService.getDesktopRecordingSession);
    // Capture is still polling (waiting for the user to grant access), so the dialog must keep
    // telling them what to do instead of looking like a healthy recording.
    sessionPoll.mockResolvedValue({
      session_id: 'rec-123',
      status: 'recording',
      events_count: 0,
      events_dropped: 0,
      capture_active: true,
      capture_error: 'desktop_capture_permission_required',
    });

    render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);
    fireEvent.click(screen.getByText('startRecording'));

    await waitFor(() => {
      expect(screen.getByText('capturePermissionNotice')).toBeInTheDocument();
    });
  });

  it('discloses that capture is unavailable instead of fabricating a recording', async () => {
    const startMock = vi.mocked(skillService.startDesktopRecording);
    const sessionPoll = vi.mocked(skillService.getDesktopRecordingSession);
    // A platform without AX capture reports capture_active=false, so the modal must say so
    // rather than implying an automatic recording is running.
    startMock.mockResolvedValueOnce({
      session_id: 'rec-manual',
      status: 'recording',
      started_at: 1000,
      capture_active: false,
      capture_error: 'desktop_capture_unavailable: no AX backend',
    });
    sessionPoll.mockResolvedValue({
      session_id: 'rec-manual',
      status: 'recording',
      events_count: 0,
      events_dropped: 0,
      capture_active: false,
      capture_error: 'desktop_capture_unavailable: no AX backend',
    });

    render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);

    fireEvent.click(screen.getByText('startRecording'));

    await waitFor(() => {
      expect(screen.getByText('captureUnavailableTitle')).toBeInTheDocument();
    });
    // Platform-level unavailability is reported as unsupported, distinct from a permission ask.
    expect(screen.getByText('captureUnsupportedNotice')).toBeInTheDocument();
    // The automatic-capture copy must not be shown while capture is unavailable.
    expect(screen.queryByText('captureHint')).not.toBeInTheDocument();
  });

  it('discloses a clipped trace instead of presenting it as a complete recording', async () => {
    const sessionPoll = vi.mocked(skillService.getDesktopRecordingSession);
    // The server evicts the oldest events once the session cap is hit, so the resulting skill
    // would silently be missing its opening steps unless the dialog says so.
    sessionPoll.mockResolvedValue({
      session_id: 'rec-clipped',
      status: 'recording',
      events_count: 500,
      events_dropped: 12,
      capture_active: true,
      capture_error: null,
    });

    render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);
    fireEvent.click(screen.getByText('startRecording'));

    await waitFor(() => {
      expect(screen.getByText(/captureTraceTruncatedNotice/)).toBeInTheDocument();
    });
  });
});

it('never offers to fabricate recorded steps when capture is unavailable', async () => {
  const sessionPoll = vi.mocked(skillService.getDesktopRecordingSession);
  // A published skill must describe what the user actually did. Offering canned "add step"
  // buttons would let a user publish a workflow for an app they never touched, so no such
  // affordance may be rendered while capture is unavailable.
  sessionPoll.mockResolvedValue({
    session_id: 'rec-no-capture',
    status: 'recording',
    events_count: 0,
    events_dropped: 0,
    capture_active: false,
    capture_error: 'desktop_capture_unavailable: no desktop in this deployment',
  });

  render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);
  fireEvent.click(screen.getByText('startRecording'));

  await waitFor(() => {
    expect(screen.getByText('captureUnavailableTitle')).toBeInTheDocument();
  });
  expect(screen.queryByText('manualStepsLabel')).not.toBeInTheDocument();
  // No canned demo target may appear: it would be recorded as if the user acted on it.
  expect(screen.queryByText(/Excel Switch|Click Submit|Type Account/)).not.toBeInTheDocument();
  expect(vi.mocked(skillService.recordDesktopEvent)).not.toHaveBeenCalled();
});

it('offers to replace an existing skill instead of dead-ending the recording', async () => {
  const publish = vi.mocked(skillService.publishDesktopSkill);
  // A duplicate name comes back as a 409 from the server. The user has just finished recording,
  // so the dialog must let them replace the old skill rather than discarding the session.
  publish.mockRejectedValueOnce(new Error("A skill named 'weekly_export' already exists."));
  publish.mockResolvedValueOnce({
    skill_id: 'weekly_export',
    skill_name: 'Weekly Export',
    status: 'published',
    file_path: '/tmp/x',
  });

  render(<WorkflowRecorderModal isOpen={true} onClose={vi.fn()} />);
  fireEvent.click(screen.getByText('startRecording'));
  await waitFor(() => expect(screen.getByText('stopAndAnalyze')).toBeInTheDocument());
  fireEvent.click(screen.getByText('stopAndAnalyze'));
  await waitFor(() => expect(screen.getByText('compilePreview')).toBeInTheDocument());
  fireEvent.click(screen.getByText('compilePreview'));
  await waitFor(() => expect(screen.getByText('publishSkill')).toBeInTheDocument());

  fireEvent.click(screen.getByText('publishSkill'));
  await waitFor(() => expect(screen.getByText(/publishConflictNotice/)).toBeInTheDocument());

  // The retry must carry the explicit overwrite opt-in.
  fireEvent.click(screen.getByText('replaceSkill'));
  await waitFor(() => expect(screen.getByText('publishSuccessTitle')).toBeInTheDocument());
  expect(publish).toHaveBeenLastCalledWith(
    expect.any(String),
    expect.any(String),
    expect.any(String),
    expect.any(String),
    true,
  );
});
