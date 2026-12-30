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

const REQUIRE_SPECIFIER_RE = /\brequire\(\s*['"]([^'"]+)['"]\s*\)/g;

export function extractPreviewModuleSpecifiers(compiledCode: string): string[] {
  const found = new Set<string>();
  for (const match of compiledCode.matchAll(REQUIRE_SPECIFIER_RE)) {
    found.add(match[1]);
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
