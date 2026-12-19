# src/wiki/

MV3 extension wiki clip client — REST multipart upload + Settings deep links.

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
| --- | --- | --- | --- |
| `clip_client.js` | 核心 | Inject `clip_image_urls.js` + `clip.js` · POST multipart · poll the job; a clip the server rejected (`rejected_reason`) comes back as `{ ok: false, rejected_reason, error }` with localized copy；vitest 经 `myrm-agent-frontend/src/lib/extension/__tests__/clipClient.test.ts` 覆盖 | ✅ |
| `clip_notify.js` | 辅助 | `chrome.notifications` clip outcome · session 存深链 · click/closed 清理 | ✅ |
| `clip_notify_payload.js` | 辅助 | 纯函数 payload 解析 · `rejected_reason` → locale key；vitest 经 `myrm-agent-frontend/src/lib/extension/__tests__/clipNotifyPayload.test.ts` 覆盖 | ✅ |
| `deep_links.js` | 辅助 | Build Settings Wiki deep links (duplicate review · wikiignore) | ✅ |

## 契约

| 项 | 说明 |
| --- | --- |
| Clip POST | `/api/v1/wiki/clip?agent_id=` optional · `folder_path=""` · `queue_compile=false` |
| Config GET | `/api/v1/extension/clip-agent` — agent scope + `web_ui_origin` |
| Deep links | `{web_ui_origin}/settings?wikiTab=…` when origin seeded |
| Clip rejected | A failed job with `rejected_reason` (`empty_body`, `navigation_only`) shows `errClipEmptyBody` / `errClipNavigationOnly` (they point at the right-click "Clip selection to Wiki" item); an unknown reason shows the server's `error_message`; a server without the field behaves as before |
| Clip rejected, gated | The `Frontend build` workflow runs `clipClient.test.ts` and `clipNotifyPayload.test.ts` and triggers on `myrm-agent-extension/**`; a mapping that stopped working would show the person a generic failure and raise no other error |

## 依赖

- `src/content/clip_image_urls.js` — srcset / picture URL SSOT
- `src/content/clip.js` — dynamic inject page/selection HTML capture
- `src/i18n.js` — Chrome `_locales` error strings
- `src/background/clip.js` / `src/background/context_menu.js` — the context menu delegates the clip flow
