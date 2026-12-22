import { describe, it, expect } from 'vitest';
import {
  isAbsolutePath,
  isWindowsFormPath,
  normalizeDisplayPath,
  formatPathForDisplay,
  validateWorkspacePath,
  workspaceRelativePath,
} from '../pathValidation';

describe('pathValidation - Windows, POSIX & UNC support', () => {
  it('identifies absolute paths correctly across platforms', () => {
    expect(isAbsolutePath('/usr/local/bin')).toBe(true);
    expect(isAbsolutePath('C:\\Windows\\System32')).toBe(true);
    expect(isAbsolutePath('d:/workspace/code')).toBe(true);
    expect(isAbsolutePath('\\\\nas-server\\share\\repo')).toBe(true);
    expect(isAbsolutePath('relative/path')).toBe(false);
  });

  it('normalizes display paths with unified forward slashes and capitalized drive letters', () => {
    expect(normalizeDisplayPath('c:\\my projects\\agent\\')).toBe('C:/my projects/agent');
    expect(normalizeDisplayPath('\\\\server\\share\\subfolder\\')).toBe('//server/share/subfolder');
    expect(normalizeDisplayPath('/var/log/myrm//')).toBe('/var/log/myrm');
  });

  it('formats paths gracefully for UI chips with center truncation', () => {
    expect(formatPathForDisplay('/short/path', 30)).toBe('/short/path');
    const longPath = 'C:/Users/Administrator/Projects/DeepResearch/SubModules/App';
    const formatted = formatPathForDisplay(longPath, 25);
    expect(formatted).toContain('...');
    expect(formatted.length).toBeLessThanOrEqual(25);
  });

  it('validates and normalizes workspace paths including ~, POSIX, Windows and UNC', () => {
    // 1. Empty / whitespace
    expect(validateWorkspacePath('')).toEqual({
      valid: false,
      normalizedPath: '',
      errorKey: 'workspacePathEmpty',
    });
    expect(validateWorkspacePath('   ')).toEqual({
      valid: false,
      normalizedPath: '',
      errorKey: 'workspacePathEmpty',
    });

    // 2. Invalid control chars
    expect(validateWorkspacePath('/path/with\nnewline')).toEqual({
      valid: false,
      normalizedPath: '',
      errorKey: 'workspacePathInvalidChars',
    });
    expect(validateWorkspacePath('/path/with\x00null')).toEqual({
      valid: false,
      normalizedPath: '',
      errorKey: 'workspacePathInvalidChars',
    });

    // 3. Home directory paths ~
    expect(validateWorkspacePath('~')).toEqual({
      valid: true,
      normalizedPath: '~',
    });
    expect(validateWorkspacePath('~/projects/my-app')).toEqual({
      valid: true,
      normalizedPath: '~/projects/my-app',
    });
    expect(validateWorkspacePath('~\\projects\\my-app\\')).toEqual({
      valid: true,
      normalizedPath: '~/projects/my-app',
    });

    // 4. Absolute POSIX & Windows & UNC
    expect(validateWorkspacePath('/var/www/project/')).toEqual({
      valid: true,
      normalizedPath: '/var/www/project',
    });
    expect(validateWorkspacePath('c:\\Users\\Dev\\Repo\\')).toEqual({
      valid: true,
      normalizedPath: 'C:/Users/Dev/Repo',
    });
    expect(validateWorkspacePath('\\\\nas-server\\share\\repo\\')).toEqual({
      valid: true,
      normalizedPath: '//nas-server/share/repo',
    });

    // 5. Relative paths (invalid)
    expect(validateWorkspacePath('relative/path/project')).toEqual({
      valid: false,
      normalizedPath: '',
      errorKey: 'workspacePathMustBeAbsolute',
    });
    expect(validateWorkspacePath('./subfolder')).toEqual({
      valid: false,
      normalizedPath: '',
      errorKey: 'workspacePathMustBeAbsolute',
    });
  });
});

describe('isWindowsFormPath', () => {
  it.each([
    ['C:\\Users\\me', true],
    ['c:/Users/me', true],
    ['\\\\nas\\share\\repo', true],
    ['C:', false],
    ['/usr/local', false],
    ['//nas/share', false],
    ['relative\\path', false],
    ['~/projects', false],
    ['', false],
  ])('judges %j by its own writing: %s', (path, expected) => {
    expect(isWindowsFormPath(path)).toBe(expected);
  });
});

describe('workspaceRelativePath', () => {
  const REL = [
    // POSIX 根：逐段比较、保留大小写、折叠重复分隔符、反斜杠只是文件名字符
    ['/vault/chat', '/vault/chat/a.md', 'a.md'],
    ['/vault/chat/', '/vault/chat/sub/a.md', 'sub/a.md'],
    ['/vault/chat', '/vault/chat/sub/', 'sub'],
    ['/vault/chat', '/vault/chat//sub///a.md', 'sub/a.md'],
    ['/vault/chat', '/vault/chat/.hidden/a..b', '.hidden/a..b'],
    ['/vault/chat', '/vault/chat/a\\b.md', 'a\\b.md'],
    ['/', '/a/b.md', 'a/b.md'],
    // 等于根得 `.`
    ['/vault/chat', '/vault/chat', '.'],
    ['/vault/chat', '/vault/chat/', '.'],
    ['/', '/', '.'],
    // Windows 写法：忽略大小写比较、分隔符混用、盘符根、UNC、重复分隔符，结果保留 path 自己的大小写
    ['C:\\Users\\me\\ws', 'C:\\Users\\me\\ws\\sub\\a.md', 'sub/a.md'],
    ['C:/Users/me/ws', 'C:\\Users\\me\\ws\\a.md', 'a.md'],
    ['c:\\Users\\me\\ws', 'C:\\USERS\\me\\ws\\Sub\\A.md', 'Sub/A.md'],
    ['C:\\Users\\me\\ws\\', 'C:\\Users\\me\\ws', '.'],
    ['C:\\', 'C:\\a.md', 'a.md'],
    ['C:\\ws', 'C:\\\\ws\\\\a.md', 'a.md'],
    ['\\\\nas\\share\\ws', '\\\\nas\\share\\ws\\sub\\a.md', 'sub/a.md'],
    // 小写化会改变长度的字符（U+0130）不能让按段切片错位
    ['C:\\İ\\ws', 'C:\\İ\\ws\\ÅB.md', 'ÅB.md'],
  ] as const;
  const NONE = [
    // 不在根下，前缀必须落在分隔符边界
    ['/vault/chat', '/vault/chat-1/a.md'],
    ['/vault/chat', '/vault/chatter'],
    ['/vault/chat', '/vault'],
    ['/vault/chat', '/other/a.md'],
    ['/Vault', '/vault/a.md'],
    ['C:\\Users\\me\\ws', 'C:\\Users\\me\\ws-2\\a.md'],
    ['C:\\Users\\me\\ws', 'D:\\Users\\me\\ws\\a.md'],
    ['C:\\ws', '\\\\nas\\share\\ws\\a.md'],
    // 两者写法不同：只凭路径自己的写法判断，不猜
    ['/vault/chat', 'C:\\vault\\chat\\a.md'],
    ['C:\\ws', '/ws/a.md'],
    // `..` 段不能换出相对路径
    ['/vault/chat', '/vault/chat/../x.md'],
    ['C:\\ws', 'C:\\ws\\..\\x.md'],
    // 任一为空
    ['', '/a'],
    ['/a', ''],
    ['', ''],
  ] as const;

  it.each(REL)('relates %j and %j as %j', (root, path, expected) => {
    expect(workspaceRelativePath(root, path)).toBe(expected);
  });

  it.each(NONE)('fails closed for %j and %j', (root, path) => {
    expect(workspaceRelativePath(root, path)).toBeUndefined();
  });
});
