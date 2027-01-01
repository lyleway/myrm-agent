/**
 * [INPUT]
 * - sucrase::transform (POS: 浏览器端 TSX/JSX 编译)
 * - ../constants/reactPreviewConstants::isPreviewModuleAllowed (POS: 离线白名单)
 *
 * [OUTPUT]
 * - PreviewCompileResult / compilePreviewCode / extractPreviewModuleSpecifiers
 *
 * [POS]
 * React 工件预览的离线编译门禁：编译失败或被引用模块不在白名单时 fail-closed，绝不把代码交给运行时再猜。
 */
import { transform } from 'sucrase';
import { isPreviewModuleAllowed } from '../constants/reactPreviewConstants';

export type PreviewCompileFailureKind = 'compile' | 'dependency';

export type PreviewCompileResult =
  | { ok: true; code: string; specifiers: string[] }
  | { ok: false; kind: PreviewCompileFailureKind; error: string; dependency?: string };

const REQUIRE_IDENTIFIER = 'require';
const REGEX_PRECEDING_KEYWORDS = new Set([
  'return',
  'throw',
  'case',
  'delete',
  'void',
  'typeof',
  'instanceof',
  'in',
  'of',
  'new',
  'yield',
  'await',
  'else',
  'do',
]);

function isIdentifierPart(char: string | undefined): boolean {
  return char !== undefined && /[A-Za-z0-9_$]/.test(char);
}

function skipQuoted(source: string, start: number, quote: string): number {
  let index = start + 1;
  while (index < source.length) {
    const char = source[index];
    if (char === '\\') {
      index += 2;
      continue;
    }
    if (char === quote) {
      return index + 1;
    }
    index += 1;
  }
  return index;
}

function skipLineComment(source: string, start: number): number {
  const newline = source.indexOf('\n', start + 2);
  return newline === -1 ? source.length : newline + 1;
}

function skipBlockComment(source: string, start: number): number {
  const end = source.indexOf('*/', start + 2);
  return end === -1 ? source.length : end + 2;
}

function skipTemplateExpression(source: string, start: number): number {
  let index = start;
  let depth = 1;
  while (index < source.length && depth > 0) {
    const char = source[index];
    if (char === "'" || char === '"') {
      index = skipQuoted(source, index, char);
      continue;
    }
    if (char === '`') {
      index = skipTemplate(source, index);
      continue;
    }
    if (char === '/' && source[index + 1] === '/') {
      index = skipLineComment(source, index);
      continue;
    }
    if (char === '/' && source[index + 1] === '*') {
      index = skipBlockComment(source, index);
      continue;
    }
    if (char === '{') {
      depth += 1;
    } else if (char === '}') {
      depth -= 1;
    }
    index += 1;
  }
  return index;
}

function skipTemplate(source: string, start: number): number {
  let index = start + 1;
  while (index < source.length) {
    const char = source[index];
    if (char === '\\') {
      index += 2;
      continue;
    }
    if (char === '`') {
      return index + 1;
    }
    if (char === '$' && source[index + 1] === '{') {
      index = skipTemplateExpression(source, index + 2);
      continue;
    }
    index += 1;
  }
  return index;
}

function previousTokenAllowsRegex(source: string, start: number): boolean {
  let index = start - 1;
  while (index >= 0 && /\s/.test(source[index])) {
    index -= 1;
  }
  if (index < 0) {
    return true;
  }
  if ('([{:;,=!?&|+-*%^~<>'.includes(source[index])) {
    return true;
  }
  if (!isIdentifierPart(source[index])) {
    return false;
  }
  let tokenStart = index;
  while (tokenStart >= 0 && isIdentifierPart(source[tokenStart])) {
    tokenStart -= 1;
  }
  return REGEX_PRECEDING_KEYWORDS.has(source.slice(tokenStart + 1, index + 1));
}

function skipRegexLiteral(source: string, start: number): number {
  let index = start + 1;
  let inClass = false;
  while (index < source.length) {
    const char = source[index];
    if (char === '\\') {
      index += 2;
      continue;
    }
    if (char === '[') {
      inClass = true;
    } else if (char === ']') {
      inClass = false;
    } else if (char === '/' && !inClass) {
      index += 1;
      while (index < source.length && /[a-z]/i.test(source[index])) {
        index += 1;
      }
      return index;
    } else if (char === '\n') {
      return start + 1;
    }
    index += 1;
  }
  return index;
}

export function extractPreviewModuleSpecifiers(compiledCode: string): string[] {
  const found = new Set<string>();
  const source = compiledCode;
  let index = 0;
  while (index < source.length) {
    const char = source[index];
    if (char === '/' && source[index + 1] === '/') {
      index = skipLineComment(source, index);
      continue;
    }
    if (char === '/' && source[index + 1] === '*') {
      index = skipBlockComment(source, index);
      continue;
    }
    if (char === "'" || char === '"') {
      index = skipQuoted(source, index, char);
      continue;
    }
    if (char === '`') {
      index = skipTemplate(source, index);
      continue;
    }
    if (char === '/' && previousTokenAllowsRegex(source, index)) {
      index = skipRegexLiteral(source, index);
      continue;
    }
    if (source.startsWith(REQUIRE_IDENTIFIER, index)) {
      let previous = index - 1;
      while (previous >= 0 && /\s/.test(source[previous])) {
        previous -= 1;
      }
      if (!isIdentifierPart(source[index - 1]) && source[previous] !== '.') {
        const afterIdentifier = source[index + REQUIRE_IDENTIFIER.length];
        if (!isIdentifierPart(afterIdentifier)) {
          let cursor = index + REQUIRE_IDENTIFIER.length;
          while (cursor < source.length && /\s/.test(source[cursor])) {
            cursor += 1;
          }
          if (source[cursor] === '(') {
            cursor += 1;
            while (cursor < source.length && /\s/.test(source[cursor])) {
              cursor += 1;
            }
            const quote = source[cursor];
            if (quote === "'" || quote === '"') {
              const end = skipQuoted(source, cursor, quote);
              if (end > cursor + 2 && source[end - 1] === quote) {
                found.add(source.slice(cursor + 1, end - 1));
                index = end;
                continue;
              }
            }
          }
        }
      }
    }
    index += 1;
  }
  return [...found];
}

function formatError(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export function compilePreviewCode(wrappedCode: string): PreviewCompileResult {
  let compiled: string;
  try {
    compiled = transform(wrappedCode, {
      transforms: ['typescript', 'jsx', 'imports'],
      jsxRuntime: 'classic',
      production: true,
    }).code;
  } catch (error) {
    return { ok: false, kind: 'compile', error: formatError(error) };
  }

  const specifiers = extractPreviewModuleSpecifiers(compiled);
  const unsupported = specifiers.filter((specifier) => !isPreviewModuleAllowed(specifier));
  if (unsupported.length > 0) {
    const dependency = unsupported[0];
    return {
      ok: false,
      kind: 'dependency',
      dependency,
      error: `Unsupported dependency: ${dependency}`,
    };
  }
  return { ok: true, code: compiled, specifiers };
}
