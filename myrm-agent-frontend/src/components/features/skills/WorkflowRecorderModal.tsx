'use client';

import React, { useCallback, useEffect, useState } from 'react';
import { useTranslations } from 'next-intl';
import { Video, Square, CheckCircle2, AlertTriangle, FileCode, ArrowRight, Loader2, X } from 'lucide-react';
import {
  WorkflowIntentPlan,
  startDesktopRecording,
  stopDesktopRecording,
  getDesktopRecordingSession,
  analyzeDesktopPlan,
  compileDesktopPlan,
  publishDesktopSkill,
} from '@/services/skill/recorder';
import { PlanReviewPanel, RecordingStatusPanel } from './WorkflowRecorderPanels';

interface WorkflowRecorderModalProps {
  isOpen: boolean;
  onClose: () => void;
  onPublished?: (skillName: string) => void;
}

export const WorkflowRecorderModal: React.FC<WorkflowRecorderModalProps> = ({ isOpen, onClose, onPublished }) => {
  const t = useTranslations('skills.workflowRecorder');
  const [step, setStep] = useState<'idle' | 'recording' | 'review' | 'preview' | 'published'>('idle');
  const [sessionId, setSessionId] = useState<string>('');
  const [skillName, setSkillName] = useState<string>('Custom Desktop Workflow');
  const [intentHint, setIntentHint] = useState<string>('');
  const [eventCount, setEventCount] = useState<number>(0);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [plan, setPlan] = useState<WorkflowIntentPlan | null>(null);
  const [compiledMarkdown, setCompiledMarkdown] = useState<string>('');
  // Whether the server is capturing the demonstration through platform AX; false means the
  // platform exposes no capture (or permission was denied) and steps are entered manually.
  const [captureActive, setCaptureActive] = useState<boolean>(false);
  // Why capture is unavailable (permission not granted vs platform unsupported), surfaced as
  // actionable guidance rather than a silent downgrade to manual entry.
  const [captureIssue, setCaptureIssue] = useState<'permission' | 'unsupported' | null>(null);
  // Older events evicted once the session hit its cap. Non-zero means the trace was clipped, so
  // the user is told the resulting skill may be missing its opening steps.
  const [eventsDropped, setEventsDropped] = useState<number>(0);
  // Name of an already-published skill the user tried to reuse; drives the replace confirmation.
  const [publishConflict, setPublishConflict] = useState<string | null>(null);

  // Map a server capture error onto the guidance the dialog shows.
  const resolveCaptureIssue = (captureError: string | null): 'permission' | 'unsupported' | null => {
    if (!captureError) {
      return null;
    }
    return captureError.includes('permission') ? 'permission' : 'unsupported';
  };

  // Poll the live session so the interaction count reflects real capture, and so a capture
  // that stops mid-recording (permission revoked, backend failure) is reflected immediately.
  useEffect(() => {
    if (step !== 'recording' || !sessionId) {
      return;
    }
    let cancelled = false;
    const tick = async () => {
      try {
        const state = await getDesktopRecordingSession(sessionId);
        if (cancelled) {
          return;
        }
        setEventCount(state.events_count);
        setEventsDropped(state.events_dropped ?? 0);
        setCaptureActive(state.capture_active);
        // Show the guidance whenever capture reports an issue, including while it is paused
        // waiting for the user to grant screen access — that is exactly when they need to know.
        setCaptureIssue(resolveCaptureIssue(state.capture_error));
      } catch {
        // A transient poll failure must not disturb the recording UI.
      }
    };
    const timer = setInterval(tick, 1000);
    void tick();
    return () => {
      cancelled = true;
      clearInterval(timer);
    };
  }, [step, sessionId]);

  // Closing the dialog while a session is still recording must stop the server-side capture
  // loop: otherwise the platform would keep polling and the session would stay resident.
  // The dialog is mounted for the lifetime of the settings panel, so a dismissed session must
  // be reset on open: otherwise reopening shows stale progress — including a "recording" view
  // for a session the close handler already stopped. The reset happens while rendering the
  // open transition, so the stale view is never painted.
  const [wasOpen, setWasOpen] = useState(false);
  if (isOpen !== wasOpen) {
    setWasOpen(isOpen);
    if (isOpen) {
      setStep('idle');
      setSessionId('');
      setEventCount(0);
      setEventsDropped(0);
      setCaptureActive(false);
      setCaptureIssue(null);
      setPublishConflict(null);
      setError(null);
      setPlan(null);
      setCompiledMarkdown('');
    }
  }

  const handleClose = useCallback(() => {
    if (step === 'recording' && sessionId) {
      void stopDesktopRecording(sessionId).catch(() => {
        // The dialog is closing regardless; a failed stop must not block it.
      });
    }
    onClose();
  }, [step, sessionId, onClose]);

  const handleStart = async () => {
    setError(null);
    setLoading(true);
    try {
      const newSessionId = `rec-${Date.now()}`;
      setSessionId(newSessionId);
      const started = await startDesktopRecording(newSessionId);
      setCaptureActive(started.capture_active);
      // The start response already reports why capture is off; showing it immediately avoids a
      // window where the dialog gives a generic message instead of the actionable one.
      setCaptureIssue(started.capture_active ? null : resolveCaptureIssue(started.capture_error));
      setEventCount(0);
      setStep('recording');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to start recording');
    } finally {
      setLoading(false);
    }
  };

  const handleStopAndAnalyze = async () => {
    if (!sessionId) {
      return;
    }
    setError(null);
    setLoading(true);
    try {
      await stopDesktopRecording(sessionId);
      const res = await analyzeDesktopPlan(sessionId, skillName, intentHint);
      setPlan(res.plan);
      setStep('review');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to analyze recording');
    } finally {
      setLoading(false);
    }
  };

  const handleCompileAndPreview = async () => {
    if (!plan) {
      return;
    }
    setError(null);
    setLoading(true);
    try {
      const res = await compileDesktopPlan(plan);
      setCompiledMarkdown(res.markdown_content);
      setStep('preview');
    } catch (err: unknown) {
      setError(err instanceof Error ? err.message : 'Failed to compile plan');
    } finally {
      setLoading(false);
    }
  };

  const handlePublish = async (overwrite = false) => {
    if (!sessionId || !compiledMarkdown || !plan) {
      return;
    }
    setError(null);
    setLoading(true);
    try {
      await publishDesktopSkill(sessionId, plan.name, compiledMarkdown, plan.description || '', overwrite);
      setStep('published');
      onPublished?.(plan.name);
    } catch (err: unknown) {
      // A duplicate name is not a failure the user caused by mistake: it means a skill with this
      // name already exists, so offer to replace it instead of dead-ending the recording.
      const message = err instanceof Error ? err.message : '';
      if (message.includes('already exists')) {
        setPublishConflict(plan.name);
        setError(null);
      } else {
        setError(message || 'Failed to publish skill');
      }
    } finally {
      setLoading(false);
    }
  };

  if (!isOpen) {
    return null;
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 backdrop-blur-sm p-4">
      <div className="relative w-full max-w-3xl rounded-xl border border-border bg-card shadow-2xl overflow-hidden flex flex-col max-h-[85vh]">
        {/* Header */}
        <div className="flex items-center justify-between border-b border-border px-6 py-4 bg-muted/30">
          <div className="flex items-center gap-2">
            <Video className="h-5 w-5 text-primary" />
            <h3 className="font-semibold text-lg text-foreground">{t('title')}</h3>
          </div>
          <button
            onClick={handleClose}
            className="rounded-lg p-1.5 text-muted-foreground hover:bg-muted hover:text-foreground transition"
            aria-label="Close"
          >
            <X className="h-5 w-5" />
          </button>
        </div>

        {/* Content Body */}
        <div className="p-6 overflow-y-auto flex-1 space-y-6">
          {error && (
            <div className="flex items-center gap-2 p-3 rounded-lg bg-destructive/10 border border-destructive/20 text-destructive-text text-sm">
              <AlertTriangle className="h-4 w-4 shrink-0" />
              <span>{error}</span>
            </div>
          )}

          {step === 'idle' && (
            <div className="space-y-4">
              <p className="text-sm text-muted-foreground leading-relaxed">{t('idleDesc')}</p>
              <div className="space-y-3">
                <label className="text-xs font-medium text-foreground">{t('workflowNameLabel')}</label>
                <input
                  type="text"
                  value={skillName}
                  onChange={(e) => setSkillName(e.target.value)}
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/40"
                  placeholder={t('workflowNamePlaceholder')}
                />
              </div>
              <div className="space-y-3">
                <label className="text-xs font-medium text-foreground">{t('intentHintLabel')}</label>
                <input
                  type="text"
                  value={intentHint}
                  onChange={(e) => setIntentHint(e.target.value)}
                  className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary/40"
                  placeholder={t('intentHintPlaceholder')}
                />
              </div>
            </div>
          )}

          {step === 'recording' && (
            <RecordingStatusPanel
              captureActive={captureActive}
              captureIssue={captureIssue}
              eventCount={eventCount}
              eventsDropped={eventsDropped}
            />
          )}

          {step === 'review' && plan && <PlanReviewPanel plan={plan} onChange={setPlan} />}

          {step === 'preview' && (
            <div className="space-y-3">
              <h4 className="text-sm font-semibold text-foreground flex items-center gap-2">
                <FileCode className="h-4 w-4 text-primary" />
                {t('previewTitle')}
              </h4>
              <pre className="p-4 rounded-lg border border-border bg-muted/40 text-xs font-mono text-foreground overflow-x-auto max-h-60 leading-relaxed">
                {compiledMarkdown}
              </pre>
              {publishConflict !== null && (
                <div className="flex items-start gap-2 p-3 rounded-lg bg-warning/10 border border-warning/20 text-warning text-xs leading-relaxed">
                  <AlertTriangle className="h-4 w-4 shrink-0 mt-0.5" />
                  <span>{t('publishConflictNotice', { name: publishConflict })}</span>
                </div>
              )}
            </div>
          )}

          {step === 'published' && (
            <div className="text-center py-8 space-y-3">
              <CheckCircle2 className="h-10 w-10 text-primary mx-auto" />
              <h4 className="font-semibold text-foreground">{t('publishSuccessTitle')}</h4>
              <p className="text-xs text-muted-foreground max-w-sm mx-auto">
                {t('publishSuccessDesc', { name: plan?.name || skillName })}
              </p>
            </div>
          )}
        </div>

        {/* Footer Actions */}
        <div className="flex items-center justify-between border-t border-border px-6 py-4 bg-muted/30">
          <button
            type="button"
            onClick={handleClose}
            className="px-4 py-2 rounded-lg text-sm text-muted-foreground hover:bg-muted transition"
          >
            {step === 'published' ? t('close') : t('cancel')}
          </button>

          <div className="flex items-center gap-3">
            {step === 'idle' && (
              <button
                type="button"
                onClick={handleStart}
                disabled={loading}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:bg-primary/90 transition disabled:opacity-50"
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Video className="h-4 w-4" />}
                {t('startRecording')}
              </button>
            )}

            {step === 'recording' && (
              <button
                type="button"
                onClick={handleStopAndAnalyze}
                disabled={loading}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-destructive text-destructive-foreground text-sm font-medium hover:bg-destructive/90 transition disabled:opacity-50"
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Square className="h-4 w-4" />}
                {t('stopAndAnalyze')}
              </button>
            )}

            {step === 'review' && (
              <button
                type="button"
                onClick={handleCompileAndPreview}
                disabled={loading}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:bg-primary/90 transition disabled:opacity-50"
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <ArrowRight className="h-4 w-4" />}
                {t('compilePreview')}
              </button>
            )}

            {step === 'preview' && (
              <button
                type="button"
                onClick={() => void handlePublish(publishConflict !== null)}
                disabled={loading}
                className="inline-flex items-center gap-2 px-4 py-2 rounded-lg bg-primary text-primary-foreground text-sm font-medium hover:bg-primary/90 transition disabled:opacity-50"
              >
                {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <CheckCircle2 className="h-4 w-4" />}
                {publishConflict !== null ? t('replaceSkill') : t('publishSkill')}
              </button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
};

export default WorkflowRecorderModal;
