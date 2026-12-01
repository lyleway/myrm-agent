/**
 * [INPUT]
 * - 无（纯类型与纯函数，不依赖运行时模块）
 *
 * [OUTPUT]
 * - ErrorSeverity / ApiError: 后端错误响应归一后的前端错误模型；`@/lib/api` 重新导出，调用方只认该入口。`replayRequest` 由 `apiRequest` 挂上、重放这个错误自己的请求，没有它的错误不提供重试。
 * - inferSeverity / inferRetriable: 由 HTTP 状态码与业务码推断严重程度与可重试性。
 *
 * [POS]
 * API 错误模型层：错误对象的形状与分级规则，不发请求、不弹提示。
 */
/**
 * 错误严重程度
 */
export type ErrorSeverity = 'low' | 'medium' | 'high' | 'critical';

/**
 * API错误类
 */
export class ApiError extends Error {
  /** Structured detail payload from the backend 4xx/5xx response. */
  public data?: Record<string, unknown>;

  /**
   * Re-issues the request that failed with this error. `apiRequest` sets it, so only the errors it raised can offer
   * a retry; an error raised anywhere else knows no request and offers none.
   */
  public replayRequest?: () => Promise<unknown>;

  constructor(
    message: string,
    public code: number = 50001,
    public details: Array<{ field?: string; issue: string }> = [],
    public traceId?: string,
    public businessCode?: string,
    public severity?: ErrorSeverity,
    public retriable?: boolean,
    public retryAfter?: number,
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/**
 * 根据HTTP状态码和BusinessCode推断错误严重程度
 * @param httpCode - HTTP状态码
 * @param businessCode - 业务错误码（可选，数字或字符串）
 * @returns ErrorSeverity
 */
export function inferSeverity(httpCode: number, businessCode?: number | string): ErrorSeverity {
  // 优先根据BusinessCode精准判断
  if (businessCode !== undefined) {
    const code = Number(businessCode);

    // Critical: 认证和权限错误
    if (code === 40101 || code === 40301 || code === 53003) {
      return 'critical';
    }

    // High: 数据库错误、外部服务错误、AI错误
    if (code >= 51000 && code < 52000) {
      return 'high';
    } // 所有数据库错误 (51xxx)
    if (code >= 52000 && code < 53000) {
      return 'high';
    } // 外部服务错误 (52xxx)
    if (code === 53001 || code === 53002 || code === 53004) {
      return 'high';
    } // AI错误
    if (code === 42901 || code === 50008) {
      return 'high';
    } // 限流和超时

    // Medium: 客户端输入错误、资源错误
    if (code === 40001 || code === 40401 || code === 40901) {
      return 'medium';
    }

    // Low: 其他
    return 'low';
  }

  // 备选：根据HTTP状态码推断
  if (httpCode === 401 || httpCode === 403) {
    return 'critical';
  }
  if (httpCode >= 500) {
    return 'high';
  }
  if (httpCode === 429 || httpCode === 408) {
    return 'high';
  }
  if (httpCode >= 400) {
    return 'medium';
  }
  return 'low';
}

/**
 * 判断错误是否可重试
 * 基于HTTP状态码和BusinessCode判断
 * @param httpCode - HTTP状态码
 * @param businessCode - 业务错误码（可选，数字或字符串）
 * @returns boolean
 */
export function inferRetriable(httpCode: number, businessCode?: number | string): boolean {
  // 优先根据BusinessCode精准判断
  if (businessCode !== undefined) {
    const code = Number(businessCode);

    // 明确可重试的BusinessCode
    if (code === 51005) {
      return true;
    } // DB_STORAGE_BUSY
    if (code === 51004) {
      return true;
    } // DB_TIMEOUT_ERROR
    if (code === 53002) {
      return true;
    } // AI_RATE_LIMIT_ERROR
    if (code === 53004) {
      return true;
    } // AI_TIMEOUT_ERROR
    if (code === 42901) {
      return true;
    } // RATE_LIMIT_ERROR
    if (code === 50008) {
      return true;
    } // TIMEOUT_ERROR
    if (code === 50003) {
      return true;
    } // SERVICE_UNAVAILABLE
    if (code === 52001) {
      return true;
    } // EXTERNAL_SERVICE_ERROR
    if (code === 52002) {
      return true;
    } // SEARCH_SERVICE_ERROR
    if (code === 52003) {
      return true;
    } // FILE_SERVICE_ERROR

    // 明确不可重试的BusinessCode
    if (code === 40101 || code === 40301) {
      return false;
    } // AUTH/PERMISSION错误
    if (code === 40401 || code === 40901) {
      return false;
    } // 资源不存在/冲突
    if (code === 40001) {
      return false;
    } // 验证错误
    if (code === 51003) {
      return false;
    } // DB_INTEGRITY_ERROR
    if (code === 53003) {
      return false;
    } // AI_AUTH_ERROR
    if (code === 52004) {
      return false;
    } // SEARCH_CREDENTIALS_REJECTED: a retry sends the same credentials
  }

  // 备选：根据HTTP状态码推断
  if (httpCode === 408 || httpCode === 429) {
    return true;
  } // Timeout, Rate Limit
  if (httpCode === 502 || httpCode === 503 || httpCode === 504) {
    return true;
  } // Gateway errors
  if (httpCode === 500) {
    return true;
  } // Internal Server Error

  // 其他错误不可重试
  return false;
}
