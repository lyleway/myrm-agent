/** 手机遥控 API 请求失败时携带 HTTP 状态码的错误类型。 */
export class MobileApiError extends Error {
  readonly status: number;

  constructor(status: number) {
    super(`Mobile API failed: ${status}`);
    this.name = 'MobileApiError';
    this.status = status;
  }
}
