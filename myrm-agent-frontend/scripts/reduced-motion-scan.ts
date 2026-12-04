/**
 * 减少动态效果守卫的静态扫描：找出“自己产出一份 HTML 文档、并且带动画”的宿主，检查它是否自带
 * `@media (prefers-reduced-motion: reduce)` 守卫。
 *
 * 为什么需要：守卫是按文档生效的。主文档的 `globals.css` 只覆盖 Next 渲染的那一份文档；AI 生成的
 * widget、浏览器扩展 Side Panel、Tauri 自定义协议页各自是**独立文档**，宿主样式表不作用于它们，
 * 必须各自带守卫。这类缺口在 jsdom 与普通单测里都看不见（样式不参与断言），只能静态拦。
 *
 * 判定口径：
 * 1. 候选文件 = 含 `<style>` 或 `<html` 的源码（自己拼 HTML），或 `.css` 样式表（被某个独立文档引入）；
 * 2. 只对“带动画”的候选报警：有 `animation:`、`transition:`、`@keyframes` 或 Tailwind 的 `animate-*` 工具类
 *    （`none` 是关掉动效的声明，不算）；
 * 3. 该文件里必须出现 `prefers-reduced-motion`；
 * 4. 白名单按文件给出理由，理由写在 `ALLOWED_WITHOUT_GUARD` 的条目里，不允许无理由豁免。
 *
 * 为什么要扫 `animate-*`：预置模板只写 Tailwind 工具类，关键帧由 CDN 的样式表提供，本地没有任何
 * `@keyframes`。只看 `@keyframes` 会把这类宿主整批漏掉。
 */

/**
 * 自己产出 HTML 文档的源码：内联 `<style>`，或直接拼 `<!DOCTYPE html>` / `<html>`。
 *
 * 注意：React 组件的 `<style jsx>`（styled-jsx）渲染进 Next 的主文档，不算独立文档——主文档的
 * `base.css` 的守卫已经覆盖它，所以 `.tsx` / `.jsx` 不参与“拼文档”判定。
 */
const EMITS_HTML = /<style[\s>]|<html[\s>]|<!DOCTYPE html>/i;
/**
 * 动画来源：CSS 声明、关键帧，或 Tailwind 的 `animate-*` 工具类（含任意值写法 `animate-[...]`）；
 * 首个命中的片段同时是报错里的证据。
 *
 * 为什么要算 `transition:`：过渡同样会连续重绘。`transition: all` 加一处 `:hover { transform: ... }`
 * 就是一段真实的位移动画（`decryptor_shell.py` 的生成页就是这样）；只盯 `animation` / `@keyframes`
 * 会把这类独立文档整批漏掉。
 *
 * 为什么 `none` 不算：`transition: none` 与 `animation: none` 是把动效关掉的声明，不是动效。
 * 端到端测试常往被测页面注入 `*, *::before, *::after { transition: none !important }` 来固定测量时刻，
 * 把它当动画，只做关闭的文件就会被要求再写一份守卫。
 */
const MOTION =
  /@keyframes\s+[\w-]+|\banimation\s*:(?!\s*none\b)[^;]{0,60}|\btransition\s*:(?!\s*none\b)[^;]{0,60}|\banimate-[\w[\]-]{0,40}/;
const HAS_GUARD = /prefers-reduced-motion/;
/**
 * 守卫必须落到通用选择器上，而不是只关掉一两个具名动画。
 *
 * 为什么单独判：文件里只要出现 `prefers-reduced-motion` 就算通过的话，全局样式里那两处
 * 只管 `.animate-node-pulse`（`component-styles.css`）与品牌按钮（`brand.css`）的窄补丁也能满足它——
 * 而真正的缺口正是“其余动画没人管”。
 * 允许换行与任意空白。
 */
const UNIVERSAL_GUARD = /\*\s*,\s*\*::before\s*,\s*\*::after\s*\{/;

/** 视为“样式表”的扩展名：它们本身不是文档，但会被某个独立文档引入。 */
const STYLESHEET_EXTENSIONS = new Set(['.css']);
/**
 * 可能自拼 HTML 文档的源码扩展名。刻意不含 `.tsx` / `.jsx`：React 组件的样式最终渲染进 Next
 * 主文档，由 `base.css` 的守卫覆盖，不需要自带。
 */
const SOURCE_EXTENSIONS = new Set(['.ts', '.mjs', '.js', '.rs', '.py', '.html']);

/**
 * 测试源码：夹具里的 HTML 片段是被测输入，不会作为文档交付给用户，所以不需要守卫。
 * 覆盖前端的 `__tests__/` 与 `*.test.*`，以及服务端 pytest 套件所在的 `tests/` 目录。
 */
const TEST_PATH = /(?:^|[\\/])(?:__tests__|tests)[\\/]|\.test\.(?:tsx?|mjs|js)$/;

/**
 * 路径是否属于测试源码。入参必须是相对仓库根的路径：绝对路径里恰好有一级叫 `tests` 的父目录时，
 * 整个仓库都会被误判成测试而静默漏扫。
 */
export function isTestSource(path: string): boolean {
  return TEST_PATH.test(path);
}

interface ReducedMotionSurface {
  /** 相对仓库根的路径。 */
  path: string;
  /** 命中的动画片段（首条），便于在报错里定位。 */
  evidence: string;
}

/**
 * 只保留“真正会进入文档的代码”，丢掉测试模块。
 *
 * 为什么必须剥：Rust 的宿主文件常在同一个文件里写单测，而单测会断言守卫字符串存在
 * （`assert!(html.contains("@media (prefers-reduced-motion: reduce)"))`）。若不剥掉测试段，
 * 把真正的守卫删了，扫描器仍会从断言里读到关键字，从而漏报——这是实测出来的假阴性。
 */
function stripTestRegions(path: string, source: string): string {
  const dot = path.lastIndexOf('.');
  const extension = dot === -1 ? '' : path.slice(dot);
  if (extension === '.rs') {
    // Rust 的测试模块惯例是文件末尾的 `#[cfg(test)] mod tests { ... }`。
    const index = source.indexOf('#[cfg(test)]');
    return index === -1 ? source : source.slice(0, index);
  }
  if (extension === '.py') {
    // Python 测试常放在同目录 tests/ 下，不在此文件内；但内联 `if __name__ == "__main__"` 之后的
    // 自检代码同样不该被当成生产样式，保守起见一并剥掉。
    const index = source.indexOf('if __name__ ==');
    return index === -1 ? source : source.slice(0, index);
  }
  return source;
}

/**
 * 判断单个文件是否需要自带守卫。返回 `undefined` 表示不适用（不是 HTML 宿主，或不带动画）。
 * 纯函数，无 IO，便于单测。
 */
export function findUnguardedMotionSurface(path: string, source: string): ReducedMotionSurface | undefined {
  const dot = path.lastIndexOf('.');
  const extension = dot === -1 ? '' : path.slice(dot);
  const isStylesheet = STYLESHEET_EXTENSIONS.has(extension);
  const isSource = SOURCE_EXTENSIONS.has(extension);
  if (!isStylesheet && !isSource) {
    return undefined;
  }
  const production = stripTestRegions(path, source);
  // 样式表只看自身；源码还要求它真的在拼 HTML 文档，否则像 `foo.ts` 里写个 animate 类名不算宿主。
  if (!isStylesheet && !EMITS_HTML.test(production)) {
    return undefined;
  }
  const evidence = MOTION.exec(production)?.[0];
  if (evidence === undefined) {
    return undefined;
  }
  // 被主文档 @import 的样式表由主文档的守卫统一覆盖，不属于“独立文档”。
  if (isStylesheet && isImportedIntoMainDocument(path)) {
    return undefined;
  }
  // 守卫要“真的兜住全部动画”：既出现在 reduce 媒体查询里，又落在通用选择器上。
  if (HAS_GUARD.test(production) && UNIVERSAL_GUARD.test(production)) {
    return undefined;
  }
  return { path, evidence };
}

/** 白名单：文件 → 不注入守卫的具体理由。 */
export const ALLOWED_WITHOUT_GUARD: Readonly<Record<string, string>> = {
  'myrm-agent-server/app/api/webui/welcome_page.py':
    '欢迎页只有一次性的 0.5s fadeIn，不是循环动画；且它只在本地启动引导时出现一次',
  'myrm-agent-server/app/api/chats/test_fixtures/artifact_share.py':
    '图表页只是把 Chart.js 的动画关掉（`animation: false`），页面里没有任何动效；它是分享页 e2e 的种子内容，不是我们设计的页面',
};

/**
 * 被主文档样式表 `globals.css` `@import` 的样式表：它们不是独立文档，编译后并进 Next 的主文档，
 * 由 `base.css` 里的通用选择器守卫统一覆盖，不需要（也不应）各自再带一份。
 *
 * 为什么需要单独排除：这类文件同样是 `.css` 且可能带 `transition:`，只按「样式表 + 带动画」
 * 判定会把它们误报成漏守卫的独立文档。只登记带动画的分片（不带动画的不会被判定）；`globals.css`
 * 新增带动画的分片时在此补一行，漏登记会让门禁失败而不是静默放过。
 */
const MAIN_STYLESHEET_IMPORTERS = new Set([
  'myrm-agent-frontend/src/app/mermaid.css',
  'myrm-agent-frontend/src/app/focus-ring.css',
  'myrm-agent-frontend/src/app/tailwind-theme.css',
  'myrm-agent-frontend/src/app/animations.css',
  'myrm-agent-frontend/src/app/component-styles.css',
  'myrm-agent-frontend/src/app/companion.css',
  'myrm-agent-frontend/src/app/brand.css',
  'myrm-agent-frontend/src/app/markdown-table.css',
]);

function isImportedIntoMainDocument(path: string): boolean {
  return MAIN_STYLESHEET_IMPORTERS.has(path);
}

/**
 * 汇总一次扫描结果：`surfaces` 为需要守卫却缺失的文件，`allowlisted` 为命中白名单的文件，
 * `scanned` 为参与判定的候选文件数（用于反向自检，避免路径失效后静默通过）。
 */
interface ReducedMotionScanReport {
  violations: ReducedMotionSurface[];
  allowlisted: ReducedMotionSurface[];
  scanned: number;
}

export function scanReducedMotionSurfaces(files: Iterable<{ path: string; source: string }>): ReducedMotionScanReport {
  const violations: ReducedMotionSurface[] = [];
  const allowlisted: ReducedMotionSurface[] = [];
  let scanned = 0;
  for (const { path, source } of files) {
    scanned += 1;
    const surface = findUnguardedMotionSurface(path, source);
    if (surface === undefined) {
      continue;
    }
    if (Object.prototype.hasOwnProperty.call(ALLOWED_WITHOUT_GUARD, surface.path)) {
      allowlisted.push(surface);
    } else {
      violations.push(surface);
    }
  }
  return { violations, allowlisted, scanned };
}
