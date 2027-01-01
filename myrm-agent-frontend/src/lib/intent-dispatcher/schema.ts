/**
 * [INPUT]
 * - WHATWG URL parser (POS: intent URL 解析)
 *
 * [OUTPUT]
 * - UIPIntent: 统一 Intent 协议的六种强类型结构
 * - parseIntentUrl: 解析并严格白名单校验 intent URL；非法输入抛出 Error
 * - redactIntentUrl: 日志用凭据参数脱敏
 *
 * [POS]
 * 所有 deep link / OAuth 回调的入站门禁。解析前不信任任何输入字段；错误消息仅用于开发日志，
 * parseIntentUrl 的调用方只接收通过白名单与字段校验的强类型对象。
 */

export type UIPIntentScheme = 'myrmagent' | 'https' | 'http';

export interface ChatIntent {
  scheme: UIPIntentScheme;
  action: 'chat';
  id: string;
}

export interface AgentIntent {
  scheme: UIPIntentScheme;
  action: 'agent';
  id: string;
}

export interface QuickAskIntent {
  scheme: UIPIntentScheme;
  action: 'ask';
  text: string;
}

export interface OAuthIntent {
  scheme: UIPIntentScheme;
  action: 'oauth';
  path: 'callback';
  exchange: string;
  state: string;
}

export interface InstallSkillIntent {
  scheme: UIPIntentScheme;
  action: 'install-skill';
  url: string;
}

export interface AppIntent {
  scheme: UIPIntentScheme;
  action: 'app';
  id: string;
}

export type UIPIntent =
  | ChatIntent
  | AgentIntent
  | QuickAskIntent
  | OAuthIntent
  | InstallSkillIntent
  | AppIntent;

const APP_ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
const SENSITIVE_PARAMS = ['exchange', 'state', 'token'];

function requireNonEmpty(value: string, message: string): string {
  if (value.length === 0) {
    throw new Error(message);
  }
  return value;
}

function requireValidUrl(value: string): string {
  if (value.length === 0) {
    throw new Error('Valid URL is required');
  }
  try {
    new URL(value);
    return value;
  } catch {
    throw new Error('Valid URL is required');
  }
}

/** Masks credential-bearing query params so deep links can be logged safely. */
export function redactIntentUrl(rawUrl: string): string {
  try {
    const url = new URL(rawUrl);
    for (const key of SENSITIVE_PARAMS) {
      if (url.searchParams.has(key)) {
        url.searchParams.set(key, 'redacted');
      }
    }
    return url.toString();
  } catch {
    return '[unparseable-url]';
  }
}

/**
 * Parses a raw URL string into a strongly-typed UIP Intent.
 * Throws an error if the URL is invalid or the intent is not whitelisted.
 */
export function parseIntentUrl(rawUrl: string): UIPIntent {
  try {
    const url = new URL(rawUrl);
    const scheme = url.protocol.replace(':', '');
    if (scheme !== 'myrmagent' && scheme !== 'http' && scheme !== 'https') {
      throw new Error(`Unsupported scheme: ${scheme}`);
    }

    let action = '';
    let id = '';
    let path = '';
    if (scheme === 'myrmagent') {
      action = url.hostname;
      const pathParts = url.pathname.split('/').filter(Boolean);
      if (pathParts.length > 0) {
        if (action === 'oauth') {
          path = pathParts[0];
        } else {
          id = pathParts[0];
        }
      }
    } else {
      const pathParts = url.pathname.split('/').filter(Boolean);
      if (pathParts[0] !== 'intent' || pathParts.length < 2) {
        throw new Error('Not a valid intent URL path');
      }
      action = pathParts[1];
      if (pathParts.length > 2) {
        if (action === 'oauth') {
          path = pathParts[2];
        } else {
          id = pathParts[2];
        }
      }
    }

    switch (action) {
      case 'chat':
        return { scheme, action: 'chat', id: requireNonEmpty(id, 'Chat ID is required') };
      case 'agent':
        return { scheme, action: 'agent', id: requireNonEmpty(id, 'Agent ID is required') };
      case 'ask':
        return {
          scheme,
          action: 'ask',
          text: requireNonEmpty(url.searchParams.get('text') || '', 'Query text is required'),
        };
      case 'oauth': {
        if (path !== 'callback') {
          throw new Error('OAuth path must be callback');
        }
        return {
          scheme,
          action: 'oauth',
          path: 'callback',
          exchange: requireNonEmpty(url.searchParams.get('exchange') || '', 'Exchange id is required'),
          state: requireNonEmpty(url.searchParams.get('state') || '', 'State is required'),
        };
      }
      case 'app':
        if (!APP_ID_RE.test(id)) {
          throw new Error('A valid app ID is required');
        }
        return { scheme, action: 'app', id };
      case 'install-skill':
        return {
          scheme,
          action: 'install-skill',
          url: requireValidUrl(url.searchParams.get('url') || ''),
        };
      default:
        throw new Error(`Unsupported action: ${action}`);
    }
  } catch (error) {
    console.error('[UIP] Failed to parse intent URL:', redactIntentUrl(rawUrl), error);
    throw error;
  }
}
