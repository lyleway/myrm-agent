/**
 * [INPUT]
 * - 无外部依赖（纯函数工具集）
 *
 * [OUTPUT]
 * - isAbsolutePath: 跨平台绝对路径判断
 * - isWindowsFormPath: 路径是否按 Windows 写法书写（盘符或 UNC 前缀）
 * - normalizePath: 路径分隔符统一为正斜杠并规范化
 * - normalizeDisplayPath: Windows 盘符与正斜杠展示规范化
 * - formatPathForDisplay: 智能居中省略与前缀路径展示截断
 * - validateWorkspacePath: 工作区路径输入校验、~ 用户目录展开与非法字符防护
 * - workspaceRelativePath: 工作区内文件的相对路径换算（服务端据此定位文件），换不出得 undefined
 *
 * [POS]
 * 全平台路径规范、工作区校验与展示截断。支持 POSIX、Windows 本地盘符与 Windows UNC 共享路径的识别、校验与安全规范化。
 */

/** 盘符（`C:\` 或 `C:/`）或反斜杠 UNC（`\\server`）开头 */
const WINDOWS_PATH_PREFIX = /^(?:[A-Za-z]:[\\/]|\\\\)/;

/**
 * 判断路径是否按 Windows 写法书写（盘符或 UNC 前缀）
 *
 * 形态只看路径自己的写法，不看浏览器所在系统：云托管的 server 跑在 Linux，浏览器可以是任何系统。
 * 只有 Windows 写法里反斜杠才是分隔符；POSIX 路径里的反斜杠是文件名的一部分。
 */
export const isWindowsFormPath = (path: string): boolean => WINDOWS_PATH_PREFIX.test(path);

/**
 * 校验是否为绝对路径
 * @param path 待验证路径
 * @returns 是否为绝对路径（Unix: /, Windows 盘符: C:\ 或 C:/, Windows UNC: \\server\share）
 */
export const isAbsolutePath = (path: string): boolean => {
  if (!path) {
    return false;
  }
  const trimmed = path.trim();

  // 1. Unix 路径与以正斜杠开头的 UNC 变体 (//server/share)
  if (trimmed.startsWith('/')) {
    return true;
  }

  // 2. Windows 本地盘符 (C:\ 或 C:/)
  if (/^[a-zA-Z]:[/\\]/.test(trimmed)) {
    return true;
  }

  // 3. Windows 网络共享 UNC 路径 (\\server\share)
  if (/^\\\\[^/\\]+/.test(trimmed)) {
    return true;
  }

  return false;
};

/**
 * 规范化路径：去除末尾冗余斜杠，并保留 Windows / POSIX / UNC 根路径
 * @param path 待规范化路径
 * @returns 规范化后的路径
 */
export const normalizePath = (path: string): string => {
  if (!path) {
    return path;
  }
  const trimmed = path.trim();

  // POSIX 根路径
  if (trimmed === '/') {
    return trimmed;
  }

  // Windows 本地盘符根路径 (C:\, C:/, D:\, etc.)
  if (/^[a-zA-Z]:[/\\]?$/.test(trimmed)) {
    return trimmed.endsWith('\\') || trimmed.endsWith('/') ? trimmed : `${trimmed}/`;
  }

  // Windows UNC 根共享路径 (\\server\share)
  if (/^\\\\[^/\\]+\\[^/\\]+[/\\]?$/.test(trimmed)) {
    return trimmed.replace(/[/\\]+$/, '');
  }

  // 去除末尾所有多余斜杠
  return trimmed.replace(/[/\\]+$/, '');
};

/**
 * 跨平台展示路径规范化：统一转为规范的正斜杠展示，同时规范盘符大写
 *
 * @param path 原始路径
 * @returns 适合 WebUI 与移动端展示的统一路径格式
 */
export const normalizeDisplayPath = (path: string): string => {
  if (!path) {
    return '';
  }
  let normalized = path.trim();

  // 处理 Windows UNC (\\server\share -> //server/share)
  const isUnc = /^\\\\[^/\\]+/.test(normalized) || /^\/\/[^/\\]+/.test(normalized);
  if (isUnc) {
    normalized = normalized.replace(/\\+/g, '/');
    if (!normalized.startsWith('//')) {
      normalized = '/' + normalized;
    }
    return normalizePath(normalized);
  }

  // 处理 Windows 本地盘符大写 (c:\ -> C:/)
  if (/^[a-z]:/i.test(normalized)) {
    const driveLetter = normalized[0].toUpperCase();
    normalized = `${driveLetter}:${normalized.slice(2).replace(/\\+/g, '/')}`;
    return normalizePath(normalized);
  }

  // POSIX 路径统一正斜杠
  normalized = normalized.replace(/\\+/g, '/').replace(/\/+/g, '/');
  return normalizePath(normalized);
};

/**
 * 格式化超长路径用于 UI 标签展示（居中省略）
 *
 * @param path 路径
 * @param maxLength 最大保留字符长度 (默认 36)
 */
export const formatPathForDisplay = (path: string, maxLength = 36): string => {
  const display = normalizeDisplayPath(path);
  if (!display || display.length <= maxLength) {
    return display;
  }

  const parts = display.split('/');
  if (parts.length <= 2) {
    const start = display.slice(0, Math.floor(maxLength / 2) - 2);
    const end = display.slice(-Math.floor(maxLength / 2) + 1);
    return `${start}...${end}`;
  }

  const first = parts[0] || (display.startsWith('//') ? `//${parts[2] || ''}` : '');
  const last = parts[parts.length - 1];
  const secondLast = parts[parts.length - 2];

  const candidate = `${first}/.../${secondLast}/${last}`;
  if (candidate.length <= maxLength) {
    return candidate;
  }

  return `${first}/.../${last}`.slice(0, maxLength - 3) + '...';
};

export interface WorkspacePathValidationResult {
  valid: boolean;
  normalizedPath: string;
  errorKey?: string;
}

/**
 * 验证并规范化工作区路径 (Project Directory)
 * 支持 POSIX 绝对路径、Windows 盘符、Windows UNC 以及 ~ 开头的家目录
 *
 * @param rawPath 用户输入的工作区路径
 * @returns 校验结果及规范化后的路径
 */
export const validateWorkspacePath = (rawPath: string): WorkspacePathValidationResult => {
  if (!rawPath || !rawPath.trim()) {
    return {
      valid: false,
      normalizedPath: '',
      errorKey: 'workspacePathEmpty',
    };
  }

  const trimmed = rawPath.trim();

  // 1. 检查是否存在非法控制字符（ASCII 0-31 以及 127 删除字符）
  const hasControlChars = Array.from(trimmed).some((char) => {
    const code = char.charCodeAt(0);
    return (code >= 0 && code <= 31) || code === 127;
  });
  if (hasControlChars) {
    return {
      valid: false,
      normalizedPath: '',
      errorKey: 'workspacePathInvalidChars',
    };
  }

  // 2. ~ 用户家目录路径 (例如 ~/my-project 或 ~user/project)
  if (trimmed === '~' || trimmed.startsWith('~/') || trimmed.startsWith('~\\')) {
    const displayNormalized = normalizeDisplayPath(trimmed);
    return {
      valid: true,
      normalizedPath: displayNormalized,
    };
  }

  // 3. 校验是否为绝对路径 (POSIX / Windows / UNC)
  if (!isAbsolutePath(trimmed)) {
    return {
      valid: false,
      normalizedPath: '',
      errorKey: 'workspacePathMustBeAbsolute',
    };
  }

  const displayNormalized = normalizeDisplayPath(trimmed);
  return {
    valid: true,
    normalizedPath: displayNormalized,
  };
};

/**
 * 路径按分隔符切成的段：Windows 写法的反斜杠视作分隔符，连续分隔符并成一个（路径开头的两个斜杠保留），忽略末尾分隔符
 */
const pathSegments = (path: string, windows: boolean): string[] =>
  (windows ? path.replace(/\\/g, '/') : path)
    .replace(/(?!^)\/{2,}/g, '/')
    .replace(/\/+$/, '')
    .split('/');

/**
 * 工作区内的相对路径（正斜杠）：服务端按它在工作区里定位文件
 *
 * 逐段比较，所以前缀必落在分隔符边界（`/ws` 不是 `/ws-2/a` 的根）。以根的写法为准：Windows 写法忽略大小写比较，
 * 结果保留 path 自己的大小写。等于根得 `.`。不在根下、两者写法不同、含 `..` 段、任一为空都换不出，得 undefined，
 * 由调用方提示失败，不猜一个路径。
 *
 * @param root 工作区根目录
 * @param path 工作区内文件或文件夹的完整路径
 */
export const workspaceRelativePath = (root: string, path: string): string | undefined => {
  const windows = isWindowsFormPath(root);
  if (!root || !path || isWindowsFormPath(path) !== windows) {
    return undefined;
  }

  const rootSegments = pathSegments(root, windows);
  const segments = pathSegments(path, windows);
  const same = (a: string, b: string): boolean => (windows ? a.toLowerCase() === b.toLowerCase() : a === b);
  if (segments.length < rootSegments.length || !rootSegments.every((segment, i) => same(segment, segments[i]))) {
    return undefined;
  }

  const rest = segments.slice(rootSegments.length);
  if (rest.includes('..')) {
    return undefined;
  }
  return rest.length > 0 ? rest.join('/') : '.';
};
