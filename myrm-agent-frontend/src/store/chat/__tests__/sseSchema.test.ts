import { describe, expect, it } from 'vitest';
import { AgentEventType } from '../types';
import {
  HARNESS_AGENT_EVENT_TYPE_VALUES,
  HARNESS_SSE_EVENT_ALIASES,
  KNOWN_SSE_EVENT_TYPE_VALUES,
  isKnownSseEventType,
  normalizeSseEventType,
} from '../knownSseEventTypes';
import { parseSseEnvelope } from '../schema';

describe('sse schema', () => {
  it('includes every frontend AgentEventType value in the known set', () => {
    for (const value of Object.values(AgentEventType)) {
      expect(KNOWN_SSE_EVENT_TYPE_VALUES).toContain(value);
    }
  });

  it('includes every harness AgentEventType value in the known set', () => {
    for (const value of HARNESS_AGENT_EVENT_TYPE_VALUES) {
      expect(KNOWN_SSE_EVENT_TYPE_VALUES).toContain(value);
    }
  });

  it('normalizes harness cancelled to agent_cancelled', () => {
    expect(normalizeSseEventType('cancelled')).toBe(AgentEventType.AGENT_CANCELLED);
    expect(HARNESS_SSE_EVENT_ALIASES.cancelled).toBe(AgentEventType.AGENT_CANCELLED);
  });

  it('parseSseEnvelope accepts backend busy error envelope', () => {
    const event = parseSseEnvelope({
      type: 'error',
      error_type: 'AgentBusyError',
      status_code: 409,
      messageId: 'm-busy',
      data: 'Agent is busy processing another request for this session.',
    });
    expect(event).not.toBeNull();
    expect(event?.type).toBe('error');
  });

  it('parseSseEnvelope rejects unknown type', () => {
    expect(parseSseEnvelope({ type: 'totally_unknown_event', messageId: 'm1' })).toBeNull();
  });

  it('parseSseEnvelope accepts FILE_DIFF and normalizes cancelled', () => {
    const diff = parseSseEnvelope({
      type: AgentEventType.FILE_DIFF,
      messageId: 'm1',
      file_path: '/tmp/a',
      diff: '+',
    });
    expect(diff).not.toBeNull();
    expect(diff?.type).toBe(AgentEventType.FILE_DIFF);

    const cancelled = parseSseEnvelope({ type: 'cancelled', messageId: 'm1' });
    expect(cancelled?.type).toBe(AgentEventType.AGENT_CANCELLED);
  });

  it('isKnownSseEventType covers harness pass-through without alias', () => {
    expect(isKnownSseEventType('tool_approval_request')).toBe(true);
  });

  it('accepts the frames the server stream layer emits itself, the first of which has no messageId', () => {
    const started = parseSseEnvelope({ type: 'progress', data: { status: 'started', progress_pct: 5 } });
    expect(started?.type).toBe(AgentEventType.PROGRESS);

    const privacy = parseSseEnvelope({
      type: 'privacy_ladder_blocked',
      messageId: 'm1',
      level: 'L3',
      violation_type: 'path',
      reason: 'blocked',
      target_path: '/tmp/a',
    });
    expect(privacy?.type).toBe(AgentEventType.PRIVACY_LADDER_BLOCKED);

    const gate = parseSseEnvelope({
      type: 'missing_semantics_blocked',
      messageId: 'm1',
      error_code: 'ERR_MISSING_SANDBOX',
      category: 'sandbox',
      policy: 'fail_closed',
      message: 'The sandbox is unavailable.',
      remediation_hint: '',
      detail: null,
    });
    expect(gate?.type).toBe(AgentEventType.MISSING_SEMANTICS_BLOCKED);
  });
});
