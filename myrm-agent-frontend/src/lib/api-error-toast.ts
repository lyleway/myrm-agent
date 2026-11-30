/**
 * [INPUT]
 * - @/lib/api-error::ApiError (POS: API 错误模型层)
 * - @/lib/utils/error-handling::redactErrorMessage, errorManager (POS: 错误信息脱敏与 30 秒去重；errorManager 动态加载，加载失败时不去重)
 * - @/lib/utils/toast::toast (POS: 兼容 shadcn/ui 与 Sonner 的 toast 包装器)
 * - @/services/i18nToastService::translateI18nKey (POS: store 等非 React 代码里的 toast 文案翻译)
 * - @/services/riskHeldToast::showRiskHeldRefusal (POS: 被风控规则拦下的文字的统一提示)
 *
 * [OUTPUT]
 * - showApiError: 把错误显示成 toast；`@/lib/api` 重新导出，调用方只认该入口。ApiError 按严重度定时长并经 30 秒去重；「重试」按钮只给可重试且带 `replayRequest` 的错误，点击重放这个错误自己的请求；`risk_held` 拒绝改用本地化的风控提示且绕过去重。
 *
 * [POS]
 * API 错误提示层：错误对象到 toast 的映射。不发请求；怎样重放由错误自带的 `replayRequest` 决定。
 */
import { ApiError } from '@/lib/api-error';
import { toast } from '@/lib/utils/toast';
import { translateI18nKey } from '@/services/i18nToastService';
import { showRiskHeldRefusal } from '@/services/riskHeldToast';
import { redactErrorMessage } from '@/lib/utils/error-handling';

interface ErrorDedupGate {
  shouldShow(error: ApiError): boolean;
}

const ALWAYS_SHOW_ERROR: ErrorDedupGate = {
  shouldShow: () => true,
};

function displayApiErrorToast(error: unknown, duration: number | undefined, dedupGate: ErrorDedupGate): void {
  if (error instanceof ApiError) {
    // A held text is refused every time the user sends it, so its notice is never deduplicated.
    if (showRiskHeldRefusal(error.data)) {
      return;
    }

    if (!dedupGate.shouldShow(error)) {
      return;
    }

    const message = redactErrorMessage(error.message);
    let description = message;

    if (error.details.length > 0) {
      const details = error.details
        .map((detail) => {
          const fieldStr = detail.field ? `${detail.field}: ` : '';
          return `${fieldStr}${redactErrorMessage(detail.issue)}`;
        })
        .join('; ');
      description = `${message}\n${translateI18nKey('common.apiErrorDetails')}: ${details}`;
    }

    if (error.traceId) {
      description += `\n${translateI18nKey('common.apiErrorTraceId')}: ${error.traceId}`;
    }

    const severity = error.severity || 'medium';
    let finalDuration = duration;

    if (!finalDuration) {
      switch (severity) {
        case 'critical':
          finalDuration = Infinity;
          break;
        case 'high':
          finalDuration = 10000;
          break;
        case 'medium':
          finalDuration = 5000;
          break;
        case 'low':
          return;
      }
    }

    // Only an error that carries its own request (attached by apiRequest) can offer to retry that request.
    const replay = error.retriable ? error.replayRequest : undefined;
    const toastAction = replay
      ? {
          label: translateI18nKey('common.retry'),
          onClick: () => {
            replay().catch((retryError) => {
              console.warn('重试失败:', retryError);
            });
          },
        }
      : undefined;

    if (severity === 'critical' || severity === 'high') {
      toast.error(description, {
        duration: finalDuration,
        action: toastAction,
      });
    } else if (severity === 'medium') {
      toast.warning(description, {
        duration: finalDuration,
        action: toastAction,
      });
    }
    return;
  }

  if (error instanceof Error) {
    toast({
      title: translateI18nKey('common.errorTitle'),
      description: redactErrorMessage(error.message),
      duration: duration || 5000,
      variant: 'destructive',
    });
    return;
  }

  toast({
    title: translateI18nKey('common.errorTitle'),
    description: translateI18nKey('common.unknownError'),
    duration: duration || 5000,
    variant: 'destructive',
  });
}

/**
 * 显示API错误提示
 * @param error - 错误对象
 * @param duration - 显示时长（毫秒），默认根据severity自动判断
 */
export const showApiError = (error: unknown, duration?: number): void => {
  void import('./utils/error-handling')
    .then(({ errorManager }) => {
      displayApiErrorToast(error, duration, errorManager);
    })
    .catch((importError) => {
      console.warn('Failed to load errorManager, showing error without dedup:', importError);
      displayApiErrorToast(error, duration, ALWAYS_SHOW_ERROR);
    });
};
