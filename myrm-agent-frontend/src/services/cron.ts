import { apiRequest } from '@/lib/api';
import { parseServerTimestamp } from '@/lib/utils/timeUtils';

export type {
  ActiveHours,
  BlueprintDef,
  BlueprintFillResponse,
  BlueprintSlotDef,
  ConnectorFailureDetail,
  CreateCronJobRequest,
  CronBlockedAction,
  CronDelivery,
  CronJob,
  CronJobsListResponse,
  CronRun,
  CronRunsListResponse,
  CronSchedule,
  DeliveryHealth,
  EventTrigger,
  FailureAlertConfig,
  JobStatus,
  MonitorConfig,
  PauseReason,
  PollTrigger,
  PrerequisiteCheckResponse,
  RunStatus,
  SessionTarget,
  StreamTrigger,
  SystemEventTrigger,
  TriggerConfig,
  TriggerConfigRequest,
  UpdateCronJobRequest,
  UsageByDay,
  UsageByJob,
  UsageByModel,
  UsageStatsResponse,
  UsageSummary,
  WebhookTrigger,
} from './cron.types';

import type {
  BlueprintDef,
  BlueprintFillResponse,
  CreateCronJobRequest,
  CronJob,
  CronJobsListResponse,
  CronRunsListResponse,
  DeliveryHealth,
  PrerequisiteCheckRequest,
  PrerequisiteCheckResponse,
  UpdateCronJobRequest,
  UsageStatsResponse,
} from './cron.types';

export async function listCronJobs(params?: {
  limit?: number;
  offset?: number;
  search?: string;
  chat_id?: string;
}): Promise<CronJobsListResponse> {
  const query = new URLSearchParams();
  if (params?.limit) {
    query.set('limit', String(params.limit));
  }
  if (params?.offset) {
    query.set('offset', String(params.offset));
  }
  if (params?.search) {
    query.set('search', params.search);
  }
  if (params?.chat_id) {
    query.set('chat_id', params.chat_id);
  }
  const qs = query.toString();
  return apiRequest(`/cron${qs ? `?${qs}` : ''}`);
}

/**
 * How many scheduled tasks are bound to a chat. Only the server-side total is read, and a failed read stays quiet:
 * the caller is a badge that simply stays hidden.
 */
export async function countChatCronJobs(chatId: string): Promise<number> {
  const query = new URLSearchParams({ chat_id: chatId, limit: '1' });
  const { total } = await apiRequest<CronJobsListResponse>(`/cron?${query.toString()}`, { silent: true });
  return typeof total === 'number' && Number.isFinite(total) ? total : 0;
}

export async function createCronJob(data: CreateCronJobRequest): Promise<CronJob> {
  return apiRequest('/cron', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}

export async function getCronJob(id: string): Promise<CronJob> {
  return apiRequest(`/cron/${id}`);
}

export async function updateCronJob(id: string, data: UpdateCronJobRequest): Promise<CronJob> {
  return apiRequest(`/cron/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}

export async function deleteCronJob(id: string): Promise<void> {
  return apiRequest(`/cron/${id}`, { method: 'DELETE' });
}

export async function pauseCronJob(id: string): Promise<CronJob> {
  return apiRequest(`/cron/${id}/pause`, { method: 'POST' });
}

export async function resumeCronJob(id: string): Promise<CronJob> {
  return apiRequest(`/cron/${id}/resume`, { method: 'POST' });
}

/** Silent: the caller tells "already running" (409) from a failure, so the global error toast would double it. */
export async function triggerCronJob(id: string): Promise<void> {
  return apiRequest(`/cron/${id}/trigger`, { method: 'POST', silent: true });
}

export async function testCronDelivery(
  id: string,
  data?: {
    delivery?: { channel: string; target?: string };
    failure_delivery?: { channel: string; target?: string };
  },
): Promise<{ delivered: boolean }> {
  return apiRequest(`/cron/${id}/test-delivery`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data ?? {}),
    timeout: 60000,
  });
}

export async function duplicateCronJob(id: string): Promise<CronJob> {
  return apiRequest(`/cron/${id}/duplicate`, { method: 'POST' });
}

export async function resetMonitorBaseline(id: string): Promise<void> {
  return apiRequest(`/cron/${id}/reset-baseline`, { method: 'POST' });
}

export async function listCronRuns(
  jobId: string,
  params?: { limit?: number; offset?: number; status?: string },
): Promise<CronRunsListResponse> {
  const query = new URLSearchParams();
  if (params?.limit) {
    query.set('limit', String(params.limit));
  }
  if (params?.offset) {
    query.set('offset', String(params.offset));
  }
  if (params?.status) {
    query.set('status', params.status);
  }
  return apiRequest(`/cron/${jobId}/runs?${query.toString()}`);
}

export async function fetchUsageStats(days?: number): Promise<UsageStatsResponse> {
  const query = days !== undefined ? `?days=${days}` : '';
  return apiRequest(`/cron/stats/usage${query}`);
}

export async function listAllCronRuns(params?: {
  limit?: number;
  offset?: number;
  status?: string;
}): Promise<CronRunsListResponse> {
  const query = new URLSearchParams();
  if (params?.limit) {
    query.set('limit', String(params.limit));
  }
  if (params?.offset) {
    query.set('offset', String(params.offset));
  }
  if (params?.status) {
    query.set('status', params.status);
  }
  return apiRequest(`/cron/runs/all?${query.toString()}`);
}

export async function listBlueprints(): Promise<BlueprintDef[]> {
  return apiRequest('/cron/blueprints');
}

export async function fillBlueprint(
  blueprintId: string,
  values: Record<string, string>,
  locale?: string,
  tz?: string,
): Promise<BlueprintFillResponse> {
  return apiRequest('/cron/blueprints/fill', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      blueprint_id: blueprintId,
      values,
      locale: locale || 'en',
      tz: tz || undefined,
    }),
  });
}

export async function checkCronPrerequisite(data: PrerequisiteCheckRequest): Promise<PrerequisiteCheckResponse> {
  return apiRequest('/cron/prerequisite-check', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data),
  });
}

// A record over the status type, so a status added to the type cannot be left out of what is accepted.
const DELIVERY_HEALTH_STATUSES: Record<DeliveryHealth['status'], true> = {
  healthy: true,
  degraded: true,
  down: true,
};

// No status is the 204's empty body; a status this client does not know, or a time it cannot read, is no verdict it
// can show: the badge dates every verdict by that time.
function isDeliveryHealth(body: Partial<DeliveryHealth>): body is DeliveryHealth {
  return (
    typeof body.status === 'string' &&
    Object.hasOwn(DELIVERY_HEALTH_STATUSES, body.status) &&
    typeof body.last_attempt_at === 'string' &&
    !Number.isNaN(parseServerTimestamp(body.last_attempt_at).getTime())
  );
}

/**
 * What the latest delivery attempts say about the destination a job delivers to, or `null` when there is nothing to
 * judge. The server answers that with a 204, which `apiRequest` hands back as `{}`. Silent: the badge simply stays
 * away when the verdict cannot be had.
 */
export async function getJobDeliveryHealth(id: string): Promise<DeliveryHealth | null> {
  const body: Partial<DeliveryHealth> = await apiRequest(`/cron/${id}/delivery-health`, { silent: true });
  return isDeliveryHealth(body) ? body : null;
}
