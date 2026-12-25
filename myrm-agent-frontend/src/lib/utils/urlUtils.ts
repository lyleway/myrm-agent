/**
 * 检查文本是否是 http(s) URL。
 * 其他协议（javascript:、data:、file: 等）即便文本里提到了 http(s) 地址也不算，只是夹带了 URL 的文本同样不算。
 * 按原文判定、不先 trim：判定通过的文本，后面的 `new URL(text)` 与 `window.open(text)` 解析出的就是同一个地址。
 * @param text 要检查的文本。
 * @returns 如果文本是 http(s) URL，则返回true，否则返回false。
 */
export const isUrl = (text: string): boolean => {
  try {
    const { protocol } = new URL(text);
    return protocol === 'http:' || protocol === 'https:';
  } catch {
    return false;
  }
};

/**
 * 从URL中提取根域名。
 * @param url URL字符串。
 * @returns 根域名（例如，"google.com"）。如果解析失败，则返回原始URL。
 */
export const extractDomainFromUrl = (url: string): string => {
  try {
    // 首先检查是否真的是一个URL
    if (!isUrl(url)) {
      return url;
    }

    // 提取主机名
    const hostname = new URL(url).hostname;

    // 验证hostname是否有效
    if (!hostname || hostname.length === 0) {
      return url;
    }

    // 去除www前缀并获取根域名（一般为二级域名）
    return hostname.replace(/^www\./, '');
  } catch {
    return url;
  }
};

/**
 * 检查URL是否可能指向一个网页，而不是特定的文件资源（如PDF, image等）。
 * @param url 要检查的URL字符串。
 * @returns 如果URL不像是指向特定文件资源，则返回true，否则返回false。
 */
export const isWebpageUrl = (url: string): boolean => {
  if (!isUrl(url)) {
    return false;
  }
  try {
    const urlObject = new URL(url);
    const pathname = urlObject.pathname;

    if (pathname.endsWith('/')) {
      return true;
    }

    const lastDotIndex = pathname.lastIndexOf('.');

    if (lastDotIndex === -1 || lastDotIndex === 0) {
      return true;
    }

    const extension = pathname.substring(lastDotIndex);
    return extension.toLowerCase() === '.html';
  } catch (e) {
    console.error(`Error parsing URL path for webpage check: ${url}`, e);
    return false;
  }
};

/**
 * 将文本分割为普通文本和@链接的数组
 */
export const splitTextWithAtLinks = (text: string): Array<{ type: 'text' | 'link'; content: string }> => {
  const atLinkRegex =
    /@(https?:\/\/[^\s]+|www\.[^\s]+|[a-zA-Z0-9]+\.(com|org|net|io|cn|co|dev|ai|app|edu|gov|mil|info|biz|tv|me|pro|xyz|top|tech|cloud|online|site|website|shop|store|blog|news|media)[^\s]*)/gi;

  const parts: Array<{ type: 'text' | 'link'; content: string }> = [];
  let lastIndex = 0;
  let match;

  while ((match = atLinkRegex.exec(text)) !== null) {
    // 添加匹配前的文本
    if (match.index > lastIndex) {
      parts.push({
        type: 'text',
        content: text.substring(lastIndex, match.index),
      });
    }

    // 添加链接（包含@符号）
    parts.push({
      type: 'link',
      content: match[0],
    });

    lastIndex = match.index + match[0].length;
  }

  // 添加剩余的文本
  if (lastIndex < text.length) {
    parts.push({
      type: 'text',
      content: text.substring(lastIndex),
    });
  }

  return parts;
};

/**
 * Whether only this machine can open the host: `localhost` (and any `*.localhost`), the whole 127.0.0.0/8 block, the
 * IPv6 loopback `::1` and the unspecified address `0.0.0.0`. A browser normalizes `127.1` and the like to four
 * dotted parts, so only that form is recognized; IPv6 brackets are ignored.
 */
export function isLoopbackHost(hostname: string): boolean {
  const host = hostname
    .trim()
    .toLowerCase()
    .replace(/^\[|\]$/g, '');
  if (host === 'localhost' || host.endsWith('.localhost') || host === '::1' || host === '0.0.0.0') {
    return true;
  }
  const parts = host.split('.');
  return (
    parts.length === 4 && parts[0] === '127' && parts.every((part) => /^\d{1,3}$/.test(part) && Number(part) <= 255)
  );
}

/** Whether only this machine can open the link: its host is a loopback address. Text that is no URL is not one. */
export function isLoopbackUrl(url: string): boolean {
  try {
    return isLoopbackHost(new URL(url).hostname);
  } catch {
    return false;
  }
}

const QUICK_TUNNEL_DOMAIN = 'trycloudflare.com';

/**
 * Whether the link is served through a Cloudflare quick tunnel. That address belongs to one running tunnel: it does
 * not answer while this computer is off or asleep, and a restarted tunnel comes up under a new address, so the
 * link outlives neither. Text that is no URL is not one.
 */
export function isQuickTunnelUrl(url: string): boolean {
  try {
    return new URL(url).hostname.endsWith(`.${QUICK_TUNNEL_DOMAIN}`);
  } catch {
    return false;
  }
}

/** Trim and strip trailing slashes from a Public Ingress base URL. */
export function normalizePublicIngressBaseUrl(raw: string): string {
  const trimmed = raw.trim();
  if (!trimmed) {
    return '';
  }
  return trimmed.replace(/\/+$/, '');
}

/** Public Ingress must be empty or HTTPS for webhook/OAuth safety. */
export function isValidPublicIngressBaseUrl(url: string): boolean {
  if (!url) {
    return true;
  }
  try {
    return new URL(url).protocol === 'https:';
  } catch {
    return false;
  }
}

/**
 * 校验外部链接是否安全（严格仅允许 http: 与 https: 协议）。
 * 拦截 javascript:、data:、file: 等危险协议，防止 XSS 与 Tauri 桌面端沙箱逃逸。
 * 先去掉首尾空白再判定：调用方要拿去解析或打开的也得是去掉空白后的文本。
 */
export function isValidExternalUrl(url: string): boolean {
  return typeof url === 'string' && isUrl(url.trim());
}
