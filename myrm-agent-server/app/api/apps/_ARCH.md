# api/apps/

已安装应用的公开 PWA 身份路由。

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 包导出 | — |
| `manifest.py` | 模块 | 无状态 `GET /apps/{artifact_id}/manifest.webmanifest`：校验 1..64 位 id、清洗控制/格式字符并截断 45/12 字符名称，返回 `application/manifest+json`、`Cache-Control: public, max-age=3600`、`nosniff`；与前端 `buildAppManifest` 共用 `shared/config/app_manifest_vectors.json` | ✅ |
