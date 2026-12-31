# artifacts/preview-runtime/

React 工件离线预览支撑层：本地编译、白名单运行时加载与严格 CSP `srcdoc` 构造。

| 文件 | 职责 |
|------|------|
| `previewCompiler.ts` | 用固定版本 `sucrase` 在浏览器内编译 TSX/JSX，并用零依赖词法扫描器跳过注释/字符串/模板/正则后提取真实 `require()` 模块，对白名单之外的依赖 fail-closed |
| `previewRuntimeAssets.ts` | 从同源 `/preview-runtime/` 读取构建生成的运行时与 `@tailwindcss/browser` 源码，不访问外网；按资产分别缓存（原型仅取 Tailwind）并以 `cache: 'no-cache'` 重新校验 ETag，失败清缓存 |
| `previewDocuments.ts` | 生成 React 预览与 LivePrototype 的 sandbox `srcdoc`：`default-src 'none'` / `connect-src 'none'` / no-referrer；React 预览用 nonce + 本地 Blob（JSON 数据块转义）并支持暗色主题，LivePrototype 用无 `unsafe-eval` 的内联脚本 CSP 且完整/碎片 HTML 都注入圈选高亮样式 |
| `__tests__/` | 编译/白名单与词法扫描门禁、CSP/暗色主题/转义/本地 Tailwind 文档构造、按资产缓存与资源加载单测 |
