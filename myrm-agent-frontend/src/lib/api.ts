/**
 * [INPUT]
 * - @/lib/deploy-mode (POS: 前端部署模式与基础地址解析层)
 * - @/lib/api-url::API_BASE_URL, BACKEND_BASE_URL, getApiUrl, getBackendOrigin, getStorageUrl, getWebuiUrl, getWsUrl (POS: URL 拼接层)
 * - @/lib/api-error::ApiError, inferRetriable, inferSeverity (POS: API 错误模型层)
 * - @/lib/api-error-toast::showApiError (POS: API 错误提示层)
 * - @/lib/mobileRemotePath::isMobileRemoteSurface (POS: 当前页是否为配对手机遥控面)
 * - @/lib/mobileRemoteBridge::getMobileRemoteFetchNow (POS: 移动页已登记的封锁即发请求)
 * - @/lib/mobileRemote (POS: 仅手机遥控面动态加载的加密封锁传输实现)
 *
 * [OUTPUT]
 * - API_BASE_URL / BACKEND_BASE_URL / getApiUrl / getBackendOrigin / getWebuiUrl / getWsUrl / getStorageUrl: 重新导出 `@/lib/api-url` 的 URL 拼接工具，调用方只认本入口。
 * - ApiError / ErrorSeverity / showApiError: 重新导出错误模型（`@/lib/api-error`）与错误提示（`@/lib/api-error-toast`），调用方只认本入口。
 * - fetchWithTimeout / apiRequest: 前端统一请求入口（local gate + `BACKEND_UNREACHABLE`；relay UI locale via `Accept-Language`；运输失败后 `markLocalBackendUnreachable` 失效缓存；`fetchWithTimeout` 为直连调用 SSOT；401/403 强登出拦截（跳登录页，登录后回到当前页面；配对手机的遥控面不跳，它凭配对令牌而非密码访问）；`apiRequest` 抛出的 `ApiError` 自带 `replayRequest`，错误 toast 的重试按钮重放的就是这个错误自己的请求）
 *
 * [POS]
 * 前端 API 接入层。统一封装请求基址、超时、错误归一化、存储 URL 拼接以及安全拦截（全局强登出），避免脏配置污染请求链路。
 */
import { buildAuthLoginPath, buildAuthLoginPathForPage } from '@/lib/auth-redirect';
import { ensureLocalBackendReady, markLocalBackendUnreachable } from '@/lib/backend-health';
import { getApiUrl } from '@/lib/api-url';
import { ApiError, inferRetriable, inferSeverity } from '@/lib/api-error';
import { showApiError } from '@/lib/api-error-toast';
import {
  type AuthFailure,
  isLocalMode,
  resolveE2eApiBase,
  shouldRedirectToLoginOnAuthFailure,
} from '@/lib/deploy-mode';
import { BACKEND_UNREACHABLE_CODE, resolveBackendUnreachableMessage } from '@/lib/local-backend-dev';
import { clearAuthToken } from '@/lib/guest';
import { isMobileRemoteSurface } from '@/lib/mobileRemotePath';
import { getMobileRemoteFetchNow } from '@/lib/mobileRemoteBridge';
import { getClientLocale, resolveBackendLocale } from '@/lib/utils/locale';

const AUTH_LOGIN_PATH = buildAuthLoginPath();

function redirectToLoginAfterAuthFailure(failure: AuthFailure): void {
  if (
    typeof window === 'undefined' ||
    !shouldRedirectToLoginOnAuthFailure(failure, { pairedPhoneSurface: isMobileRemoteSurface() })
  ) {
    return;
  }
  clearAuthToken();
  if (!window.location.pathname.startsWith(AUTH_LOGIN_PATH)) {
    window.location.href = buildAuthLoginPathForPage(window.location);
  }
}

export {
  API_BASE_URL,
  BACKEND_BASE_URL,
  getApiUrl,
  getBackendOrigin,
  getStorageUrl,
  getWebuiUrl,
  getWsUrl,
} from '@/lib/api-url';
export { ApiError, type ErrorSeverity } from '@/lib/api-error';
export { showApiError } from '@/lib/api-error-toast';

function withRequestDefaults(options: RequestInit, signal: AbortSignal | undefined): RequestInit {
  const incomingHeaders =
    options.headers instanceof Headers
      ? Object.fromEntries(options.headers.entries())
      : ((options.headers as Record<string, string> | undefined) ?? {});
  return {
    // 强制禁用浏览器 HTTP 缓存，防止在开发模式下缓存 502/ECONNREFUSED 错误
    cache: 'no-store',
    ...options,
    headers: incomingHeaders,
    signal,
    // 默认携带 credentials 以确保 SSE 和普通请求都发送认证 cookie。
    // SHPOIB E2E: private :180xx auth is loopback-trusted; omit cookies on cross-origin SSE.
    // Applied after spread so callers cannot accidentally override with credentials: 'include'.
    credentials: options.credentials ?? (resolveE2eApiBase() ? 'omit' : 'include'),
  };
}

/**
 * 页面卸载（`pagehide`）时发出的即发即忘请求。
 * 请求必须同步发出：标签页关闭时，`fetchWithTimeout` 先 await 的就绪探测之后的代码可能永远不会执行。
 */
export const fetchOnPageExit = (endpoint: string, options: RequestInit = {}): void => {
  const request = { ...withRequestDefaults(options, undefined), keepalive: true };
  const url = getApiUrl(endpoint);
  if (isMobileRemoteSurface()) {
    const sendSealed = getMobileRemoteFetchNow();
    if (sendSealed) {
      sendSealed(url, request).catch(() => undefined);
    }
    return;
  }
  fetch(url, request).catch(() => undefined);
};

/**
 * 带超时控制的 fetch 函数。
 * 当调用者已传入 signal 时，通过 AbortSignal.any() 将取消信号与超时信号组合，
 * 两者任一触发即中止请求。传 timeout=0 可禁用超时（仅由 signal 控制）。
 */
export const fetchWithTimeout = async (
  endpoint: string,
  options: RequestInit = {},
  timeout: number = 30000,
): Promise<Response> => {
  await assertLocalBackendReadyForRequest();

  const url = getApiUrl(endpoint);
  const callerSignal = options.signal;

  const signals: AbortSignal[] = [];
  if (callerSignal) {
    signals.push(callerSignal);
  }
  if (timeout > 0) {
    signals.push(AbortSignal.timeout(timeout));
  }

  const combinedSignal = signals.length > 0 ? AbortSignal.any(signals) : undefined;

  try {
    const request = withRequestDefaults(options, combinedSignal);
    const response = isMobileRemoteSurface()
      ? await (await import('@/lib/mobileRemote')).remoteFetch(url, request)
      : await fetch(url, request);

    // 全局 401/403 强制登出拦截 (底层 Fetch 拦截)
    if (response.status === 401) {
      redirectToLoginAfterAuthFailure('unauthenticated');
    } else if (response.status === 403) {
      const companionFeatureGate = typeof url === 'string' && url.includes('/companion/');
      if (!companionFeatureGate) {
        redirectToLoginAfterAuthFailure('forbidden');
      }
    }

    if (typeof window !== 'undefined' && isLocalMode() && !response.ok && response.status >= 500) {
      const errorText = await response.clone().text();
      if (isNextProxyPlainTextError(response.status, errorText, false)) {
        await throwLocalBackendUnreachable(await resolveBackendUnreachableMessage());
      }
    }

    return response;
  } catch (error) {
    if (error instanceof Error && error.name === 'AbortError') {
      throw error;
    }
    if (error instanceof Error && error.name === 'TimeoutError') {
      throw new ApiError(
        '请求超时，请检查网络连接或稍后重试',
        40408,
        [],
        undefined,
        'TIMEOUT_ERROR',
        'high',
        true, // 超时可重试
        3000, // 3秒后重试
      );
    }
    if (error instanceof Error && error.message.includes('Failed to fetch')) {
      if (typeof window !== 'undefined' && isLocalMode()) {
        await throwLocalBackendUnreachable(await resolveBackendUnreachableMessage());
      }
      throw new ApiError(
        '无法连接到服务器，请检查服务是否启动',
        50003,
        [],
        undefined,
        'NETWORK_ERROR',
        'high',
        true, // 网络错误可重试
        5000, // 5秒后重试
      );
    }
    throw error;
  }
};

function createBackendUnreachableError(message: string): ApiError {
  return new ApiError(message, 503, [], undefined, BACKEND_UNREACHABLE_CODE, 'high', true, 5000);
}

async function throwLocalBackendUnreachable(message: string): Promise<never> {
  markLocalBackendUnreachable();
  throw createBackendUnreachableError(message);
}

function isNextProxyPlainTextError(status: number, errorText: string, parsedJson: boolean): boolean {
  if (status < 500 || parsedJson) {
    return false;
  }
  const trimmed = errorText.trim();
  return (
    trimmed === 'Internal Server Error' ||
    trimmed.startsWith('Internal Server Error') ||
    trimmed === 'Bad Gateway' ||
    trimmed === 'Gateway Timeout'
  );
}

async function assertLocalBackendReadyForRequest(): Promise<void> {
  if (typeof window === 'undefined' || !isLocalMode()) {
    return;
  }
  if (process.env.NODE_ENV !== 'production') {
    if (typeof sessionStorage !== 'undefined' && sessionStorage.getItem('e2e_warm_platform_readiness') === 'true') {
      return;
    }
    if (resolveE2eApiBase()) {
      const runtimeReady = window.__MYRM_E2E_RUNTIME_READY__;
      if (runtimeReady) {
        await runtimeReady;
      }
      return;
    }
  }
  const ready = await ensureLocalBackendReady();
  if (!ready) {
    throw createBackendUnreachableError(await resolveBackendUnreachableMessage());
  }
}

/**
 * 获取认证 token
 */
const getAuthToken = (): string | null => {
  if (typeof window === 'undefined') {
    return null;
  }
  return localStorage.getItem('auth_token');
};

// 动态 import 断静态环：api 被 store→llm-config 链反向依赖，静态 import useConfigStore 会成环
async function resolveAcceptLanguageHeader(): Promise<string | undefined> {
  const { default: useConfigStore } = await import('@/store/useConfigStore');
  return resolveBackendLocale(useConfigStore.getState().personalSettings?.locale, getClientLocale());
}

/**
 * 通用API请求函数
 * @param endpoint - API端点
 * @param options - 请求选项，支持 silent: true 禁用自动错误显示
 */
export const apiRequest = async <T = unknown>(
  endpoint: string,
  options: RequestInit & { silent?: boolean; timeout?: number } = {},
): Promise<T> => {
  const { silent, timeout, ...fetchOptions } = options;

  try {
    await assertLocalBackendReadyForRequest();

    // 获取认证 token
    const token = getAuthToken();

    // 如果是FormData，不设置Content-Type，让浏览器自动处理
    const headers: Record<string, string> =
      fetchOptions.body instanceof FormData
        ? { ...(fetchOptions.headers as Record<string, string>) }
        : { 'Content-Type': 'application/json', ...(fetchOptions.headers as Record<string, string>) };

    // 添加认证头
    if (token) {
      headers['Authorization'] = `Bearer ${token}`;
    }

    const acceptLanguage = await resolveAcceptLanguageHeader();
    if (acceptLanguage && !headers['Accept-Language']) {
      headers['Accept-Language'] = acceptLanguage;
    }

    const response = await fetchWithTimeout(
      endpoint,
      {
        ...fetchOptions,
        headers,
      },
      timeout ?? 30000,
    );

    if (!response.ok) {
      const errorText = await response.text();
      let errorMessage = errorText || `请求失败: ${response.status}`;
      let errorDetails = [];
      let traceId;
      let businessCode;
      let detailPayload: Record<string, unknown> | undefined;
      let parsedErrorJson = false;

      try {
        if (errorText) {
          const errorData = JSON.parse(errorText);
          parsedErrorJson = true;
          const detail = errorData.detail;
          if (detail && typeof detail === 'object') {
            detailPayload = detail as Record<string, unknown>;
            errorMessage = detail.message || detail.error || errorMessage;
            if (detail.error && typeof detail.error === 'object') {
              errorDetails = detail.error.details || [];
              traceId = detail.error.trace_id;
            }
            businessCode = detail.code ?? errorData.code;
          } else {
            errorMessage = errorData.detail || errorData.message || errorData.error || errorMessage;
            if (errorData.error) {
              errorDetails = errorData.error.details || [];
              traceId = errorData.error.trace_id;
            }
            businessCode = errorData.code;
          }
        }
      } catch {
        // Ignore parse error, use raw text
      }

      if (
        typeof window !== 'undefined' &&
        isLocalMode() &&
        isNextProxyPlainTextError(response.status, errorText, parsedErrorJson)
      ) {
        markLocalBackendUnreachable();
        businessCode = BACKEND_UNREACHABLE_CODE;
        errorMessage = await resolveBackendUnreachableMessage();
      }

      // 拦截 Vault 锁定错误 (423)
      if (response.status === 423) {
        if (typeof window !== 'undefined') {
          window.dispatchEvent(new CustomEvent('vault-locked'));
        }
      }

      const apiError = new ApiError(
        errorMessage,
        response.status,
        errorDetails,
        traceId,
        businessCode ? String(businessCode) : undefined,
        inferSeverity(response.status, businessCode),
        inferRetriable(response.status, businessCode),
      );
      if (detailPayload) {
        apiError.data = detailPayload;
      }
      throw apiError;
    }

    // 处理空响应（204 No Content 或无 JSON body）
    const contentLength = response.headers.get('content-length');
    const contentType = response.headers.get('content-type') || '';
    if (response.status === 204 || contentLength === '0' || !contentType.includes('application/json')) {
      return {} as T;
    }

    const responseData = await response.json();

    // 直接使用新的标准响应格式
    if (responseData.success === false) {
      const businessCode = responseData.code || 50001;
      const httpStatus = response.status;

      // 全局 401/403 强制登出拦截 (针对业务错误码)
      if (businessCode === 40101) {
        redirectToLoginAfterAuthFailure('unauthenticated');
      } else if (businessCode === 40301) {
        redirectToLoginAfterAuthFailure('forbidden');
      }

      throw new ApiError(
        responseData.message || '请求失败',
        httpStatus, // HTTP状态码
        responseData.error?.details || [],
        responseData.error?.trace_id,
        String(businessCode), // businessCode转为字符串存储
        inferSeverity(httpStatus, businessCode), // 传入businessCode进行精准判断
        inferRetriable(httpStatus, businessCode), // 传入businessCode进行精准判断
        responseData.error?.retry_after,
      );
    }

    return responseData.data || responseData;
  } catch (error) {
    if (error instanceof ApiError) {
      // The error owns the request that raised it, so a retry replays this request and not whichever one ran last
      // (polls and parallel calls keep running while the toast is open). The replay drops `silent`: its own
      // failure has to report itself.
      error.replayRequest = () => apiRequest(endpoint, { ...fetchOptions, timeout });
      // 全局错误拦截和显示
      if (!silent) {
        showApiError(error);
      }
    }
    throw error;
  }
};
