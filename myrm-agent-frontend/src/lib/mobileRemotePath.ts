/**
 * [INPUT]
 * - browser window.location.pathname (POS: 当前页面路径)
 * - @/lib/utils/urlUtils::isLoopbackHost (POS: 回环主机判断)
 *
 * [OUTPUT]
 * - isMobileRemotePath / isMobileRemoteSurface: 页面是否属于配对手机遥控面 (/mobile)
 * - buildMobileHubUrl: 生成手机可访问的绝对 Hub 链接，环回地址与裸路径返回 null
 *
 * [POS]
 * 手机遥控面里无需 E2EE 加密层的轻量判定与链接构造。首页布局、api 入口与设置页只引用这里，
 * @noble/* 加密实现仅由真正运行在 /mobile 或远程请求路径上的 mobileRemote 模块动态加载。
 */

import { isLoopbackHost } from '@/lib/utils/urlUtils';

/** `/mobile` 及其下所有路径。 */
export function isMobileRemotePath(pathname: string): boolean {
  return pathname === '/mobile' || pathname.startsWith('/mobile/');
}

export function isMobileRemoteSurface(): boolean {
  return typeof window !== 'undefined' && isMobileRemotePath(window.location.pathname);
}

function ownOriginForPhones(): string {
  if (typeof window === 'undefined') {
    return '';
  }
  const { protocol, hostname, origin } = window.location;
  if ((protocol !== 'http:' && protocol !== 'https:') || isLoopbackHost(hostname)) {
    return '';
  }
  return origin;
}

/**
 * 手机可打开的绝对链接：优先公网隧道/Ingress，否则取当前非回环来源。
 * 本机回环地址或裸路径无法给手机使用，返回 null；链接自身的 fragment（桌面公钥、配对令牌）保留。
 */
export function buildMobileHubUrl(mobilePath: string, tunnelPublicUrl: string, ingressBaseUrl: string): string | null {
  const base = tunnelPublicUrl || ingressBaseUrl || ownOriginForPhones();
  if (!base) {
    return null;
  }
  const normalizedPath = mobilePath.startsWith('/') ? mobilePath : `/${mobilePath}`;
  return `${base.replace(/\/$/, '')}${normalizedPath}`;
}
