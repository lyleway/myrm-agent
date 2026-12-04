/**
 * [INPUT]
 * 由测试构造的“文件路径 + 文件内容”对。
 * [OUTPUT]
 * Vitest: 独立文档宿主的判定口径——什么算宿主、什么算已覆盖、什么必须报警。
 * [POS]
 * `verify:reduced-motion` 门禁的判定规则单测。它守的是一条按文档生效的无障碍契约：
 * 主文档的 `globals.css` 覆盖不到 AI 生成 widget、扩展 Side Panel、Tauri 自定义协议页这些独立文档。
 */
import { describe, expect, it } from 'vitest';

import {
  ALLOWED_WITHOUT_GUARD,
  findUnguardedMotionSurface,
  isTestSource,
  scanReducedMotionSurfaces,
} from '../reduced-motion-scan';

const GUARD =
  '@media (prefers-reduced-motion: reduce) { *, *::before, *::after { animation-duration: 0.01ms !important; } }';

describe('findUnguardedMotionSurface', () => {
  it('flags a stylesheet that animates without a universal guard', () => {
    const surface = findUnguardedMotionSurface('ext/sidepanel.css', '.a { animation: pulse 1s infinite; }');
    expect(surface?.evidence).toContain('animation');
  });

  it('accepts the same stylesheet once it carries the universal guard', () => {
    const source = `.a { animation: pulse 1s infinite; }\n${GUARD}`;
    expect(findUnguardedMotionSurface('ext/sidepanel.css', source)).toBeUndefined();
  });

  // 只关一两个具名动画不算兜住全部。
  it('rejects a narrow guard that only disables one named animation', () => {
    const source = `.a { animation: pulse 1s infinite; }
@media (prefers-reduced-motion: reduce) { .a { animation: none; } }`;
    expect(findUnguardedMotionSurface('ext/sidepanel.css', source)?.path).toBe('ext/sidepanel.css');
  });

  it('flags a source file that builds its own HTML document with motion', () => {
    const source = 'const html = `<html><style>@keyframes pulse {}</style></html>`;';
    expect(findUnguardedMotionSurface('app/page.py', source)?.path).toBe('app/page.py');
  });

  // Tailwind 工具类不写本地 @keyframes（关键帧由 CDN 提供），只看 @keyframes 会整批漏掉。
  it('treats an animate-* utility class as motion, even with no local keyframes', () => {
    const source = 'const html = `<html><div class="animate-pulse"></div></html>`;';
    expect(findUnguardedMotionSurface('svc/catalog.py', source)?.evidence).toBe('animate-pulse');
  });

  // React 组件的 <style jsx> 渲染进 Next 的主文档，由 globals.css 覆盖，不该被当成独立文档。
  it('ignores a .tsx component: its styled-jsx lands in the main document', () => {
    const source = 'export const A = () => <div><style jsx>{`@keyframes x {}`}</style></div>;';
    expect(findUnguardedMotionSurface('src/a.tsx', source)).toBeUndefined();
  });

  // 过渡同样连续重绘：`transition: all` 配一处 `:hover { transform: ... }` 就是真实位移动画
  // （`decryptor_shell.py` 的生成页就是这样）。只盯 animation / @keyframes 会整批漏掉。
  it('treats a transition as motion, so a transition-only document is covered too', () => {
    const source = 'const h = `<html><style>.a{transition: background .2s} .a:hover{background:red}</style></html>`;';
    expect(findUnguardedMotionSurface('svc/page.py', source)?.evidence).toContain('transition');
  });

  // `none` 是把动效关掉的声明：端到端测试往被测页面注入它来固定测量时刻，文件里一处动效也没有。
  it('does not count a declaration that switches motion off', () => {
    const source = `// the theme is switched by the class on <html>; transitions are switched off for the measurement
const OFF = '*, *::before, *::after { transition: none !important; animation:none; }';`;
    expect(findUnguardedMotionSurface('tests/support/frame.py', source)).toBeUndefined();
  });

  // 关掉一处不等于没有动效：同一份文档里另一处真实的过渡或动画照样要有守卫。
  it('still flags real motion that sits next to a declaration switching motion off', () => {
    const transition = '<html><style>.a { transition: none } .b { transition: opacity .2s }</style></html>';
    expect(findUnguardedMotionSurface('svc/page.py', transition)?.evidence).toMatch(/^transition: opacity/);
    const animation = '<html><style>.a { animation: none } .b { animation: spin 1s infinite }</style></html>';
    expect(findUnguardedMotionSurface('svc/page.py', animation)?.evidence).toMatch(/^animation: spin/);
  });

  // 被 globals.css @import 的样式表并进主文档，由主文档的守卫覆盖，不该被当成独立文档。
  it('ignores a stylesheet that globals.css imports into the main document', () => {
    const source = '.a { transition: all 0.2s; }';
    expect(findUnguardedMotionSurface('myrm-agent-frontend/src/app/mermaid.css', source)).toBeUndefined();
  });

  it('still flags an unrelated stylesheet with the same content', () => {
    const source = '.a { transition: all 0.2s; }';
    expect(findUnguardedMotionSurface('ext/somewhere.css', source)?.path).toBe('ext/somewhere.css');
  });

  it('ignores a file with no motion at all', () => {
    expect(findUnguardedMotionSurface('ext/static.css', '.a { color: red; }')).toBeUndefined();
  });

  // 实测出来的假阴性：Rust 宿主文件里的单测会断言守卫字符串存在，若不剥掉测试段，
  // 删掉真正的 CSS 守卫后扫描器仍能从断言里读到关键字，从而静默通过。
  it('does not count a guard that only appears inside the Rust test module', () => {
    const source = `fn page() -> String {
    format!(r#"<html><style>.dot {{ animation: pulse 2s infinite; }}</style></html>"#)
}

#[cfg(test)]
mod tests {
    #[test]
    fn carries_guard() {
        assert!(page().contains("@media (prefers-reduced-motion: reduce)"));
    }
}`;
    expect(findUnguardedMotionSurface('src/curtain.rs', source)?.path).toBe('src/curtain.rs');
  });

  it('accepts the same Rust file once the guard moves into the page markup', () => {
    const source = `fn page() -> String {
    format!(r#"<html><style>
      .dot {{ animation: pulse 2s infinite; }}
      @media (prefers-reduced-motion: reduce) {{ *, *::before, *::after {{ animation-duration: 0.01ms !important; }} }}
    </style></html>"#)
}

#[cfg(test)]
mod tests {
    #[test]
    fn carries_guard() {
        assert!(page().contains("@media (prefers-reduced-motion: reduce)"));
    }
}`;
    expect(findUnguardedMotionSurface('src/curtain.rs', source)).toBeUndefined();
  });
});

// 夹具里的 HTML 是被测输入，不会交付给用户；产品里的文档宿主一个都不能因此漏扫。
describe('isTestSource', () => {
  it.each([
    'myrm-agent-frontend/src/components/a/__tests__/Card.test.tsx',
    'myrm-agent-frontend/scripts/check.test.mjs',
    'myrm-agent-server/tests/assets/test_ui_design_checker.py',
    'myrm-agent-server/tests/support/frame.py',
  ])('treats %s as test source', (path) => {
    expect(isTestSource(path)).toBe(true);
  });

  it.each([
    'myrm-agent-server/app/api/webui/welcome_page.py',
    'myrm-agent-server/app/api/chats/test_fixtures/artifact_share.py',
    'myrm-agent-server/assets/prebuilt_skills/ui-design/scripts/check_ui_design.py',
    'myrm-agent-extension/src/sidepanel/sidepanel.html',
    'myrm-agent-desktop/src-tauri/src/commands/privacy_curtain_page.rs',
  ])('keeps %s in the scan', (path) => {
    expect(isTestSource(path)).toBe(false);
  });
});

describe('scanReducedMotionSurfaces', () => {
  it('separates violations from allowlisted surfaces and counts what it scanned', () => {
    const report = scanReducedMotionSurfaces([
      { path: 'ext/ok.css', source: `.a { animation: p 1s infinite; } ${GUARD}` },
      { path: 'ext/bad.css', source: '.a { animation: p 1s infinite; }' },
      { path: 'plain.css', source: '.a { color: red; }' },
    ]);

    expect(report.scanned).toBe(3);
    expect(report.violations.map((item) => item.path)).toEqual(['ext/bad.css']);
    expect(report.allowlisted).toEqual([]);
  });

  it('keeps the documented exceptions out of the violation list', () => {
    const [path, reason] = Object.entries(ALLOWED_WITHOUT_GUARD)[0];
    expect(reason.length).toBeGreaterThan(0);

    const report = scanReducedMotionSurfaces([
      { path, source: 'const html = `<html><div class="animate-pulse"></div></html>`;' },
    ]);

    expect(report.violations).toEqual([]);
    expect(report.allowlisted.map((item) => item.path)).toEqual([path]);
  });
});
