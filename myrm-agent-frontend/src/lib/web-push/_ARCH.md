# web-push/

## 架构概述

Pure functions for Web Push **click-through routing** in the Service Worker. No React, no fetch — shared SSOT for `src/app/sw.ts` (bundled into `public/sw.js` by `bun run build:sw`).

HTTP subscription client: `services/web-push.ts`. React lifecycle: `hooks/pwa/usePushSubscription.ts`.

## 文件清单

| 文件                              | 地位 | 职责                                                                                                                       | I/O/P |
| --------------------------------- | ---- | -------------------------------------------------------------------------------------------------------------------------- | ----- |
| `pushTargetUrl.ts`                | 核心 | Sanitize push payload URLs (settings, chat, `/mobile`, `/mobile/status/{chatId}`, and root `/?approval=<id>` only); resolve focus vs navigate on open clients | ✅    |
| `surfaceFlag.ts`                  | 核心 | Which surface subscribed on this device (`surface=mobile` in IndexedDB; the worker reads it to pick `mobile_url` over `url`; Cache Storage is wiped on activation so not used) | ✅    |
| `__tests__/pushTargetUrl.test.ts` | 测试 | Unit tests for routing helpers                                                                                             | —     |
| `__tests__/surfaceFlag.test.ts`   | 测试 | Unit tests for the surface flag                                                                                            | —     |
| `__tests__/serviceWorker.test.ts` | 测试 | `sw.ts` against a stubbed worker scope: install/activate takeover and cache purge, push display, click focus/navigate/open | —     |

## 模块依赖

- **被依赖**：`src/app/sw.ts` (bundled into `public/sw.js`)
- **对齐 server SSOT**：`myrm-agent-server/app/core/web_push/push_deep_links.py`
- **路由段同步**：`RESERVED_APP_SEGMENTS` ↔ `src/app/_ARCH.md` 路由表

## Chrome MCP E2E

Seed: `POST /api/v1/approvals/test/seed-mock` · File: `myrm-agent-server/tests/e2e/test_push_approval_deeplink_chrome_e2e.py`

| Test                                                                 | Scenario                                                          |
| -------------------------------------------------------------------- | ----------------------------------------------------------------- |
| `test_push_approval_deeplink_navigates_on_open_chat_tab`             | Chat tab open → navigate `?approval=` → drawer + query strip      |
| `test_push_approval_deeplink_cold_start_opens_drawer`                | Cold load deeplink URL → drawer + query strip                     |
| `test_push_approval_deeplink_from_different_open_chat_tab`           | Chat A open → navigate chat B deeplink → drawer on B              |
| `test_push_approval_deeplink_unknown_id_strips_query_without_drawer` | Resolved pending + bogus `?approval=` → no drawer, query stripped |
