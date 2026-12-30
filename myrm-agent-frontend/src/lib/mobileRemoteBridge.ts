/**
 * 页面卸载即发请求的轻量桥：只有 mobileRemote 模块在 /mobile 页面加载后登记 remoteFetchNow，
 * api.ts 无需静态引入 E2EE 加密层也能在卸载前同步使用已登记的封锁传输实现。
 */

type MobileRemoteFetchNow = (url: string, init?: RequestInit) => Promise<Response>;

let fetchNowImpl: MobileRemoteFetchNow | null = null;

export function registerMobileRemoteFetchNow(impl: MobileRemoteFetchNow): void {
  fetchNowImpl = impl;
}

export function getMobileRemoteFetchNow(): MobileRemoteFetchNow | null {
  return fetchNowImpl;
}
