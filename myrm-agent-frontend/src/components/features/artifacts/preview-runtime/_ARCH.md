# artifacts/preview-runtime/

React 工件离线预览支撑层：本地编译、白名单运行时加载与严格 CSP `srcdoc` 构造。

| 文件 | 职责 |
|------|------|
| `previewCompiler.ts` | 用固定版本 `sucrase` 在浏览器内编译 TSX/JSX，扫描编译后 `require()` 模块并对白名单之外的依赖 fail-closed |
| `previewRuntimeAssets.ts` | 从同源 `/preview-runtime/` 读取构建生成的运行时与 `@tailwindcss/browser` 源码，不访问外网；成功缓存、失败清缓存 |
| `previewDocuments.ts` | 生成 React 预览与 LivePrototype 的 sandbox `srcdoc`：`default-src 'none'` / `connect-src 'none'` / no-referrer / nonce 脚本 / 本地 Blob 执行用户代码（JSON 数据块转义） |
| `__tests__/` | 编译/白名单门禁、CSP/转义/本地 Tailwind 文档构造与资源加载缓存单测 |
