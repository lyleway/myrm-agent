# api/config/routes/

## 架构概述

配置 API 的域路由：每个文件负责一类配置端点，`router.py` 是唯一组合根；`support.py` 放跨域共享的锁、超时与写入前校验。上级：[../_ARCH.md](../_ARCH.md)。

## 文件清单

| 文件 | 地位 | 职责 | I/O/P |
|------|------|------|-------|
| `__init__.py` | 入口 | 子包标记 | — |
| `support.py` | 支撑 | 就绪超时、Second Brain 文件锁、`_VALID_CONFIG_KEYS`、写入校验（`OMNI_CONFIG_MODELS` 里有模型的键校验后存模型的 `model_dump(by_alias=True)`：键名与客户端读写的别名一致，模型没声明的字段不会存下来，所以前端为这些键声明的每个顶层键都要声明在服务端模型上，由 `tests/architecture/test_config_value_keys_parity.py` 把关；没有模型的键原样存）、浏览器/代理热重载、providers 的 x-live-search 自动启用（`_enable_x_live_search_for_providers`：有 xAI 供应商就启用 x-live-search 技能，失败只记日志；技能系统在启动种子写 providers 时尚未就绪，所以它留在路由层） | ✅ |
| `catalog.py` | 路由 | `GET /schema/{key}`、`GET /readiness` | ✅ |
| `onboarding.py` | 路由 | 引导完成、Second Brain 状态/应用、SearXNG 启停与探测 | ✅ |
| `media_health.py` | 路由 | `POST /vision-health`、`POST /video-health` | ✅ |
| `crud.py` | 路由 | `GET/PUT/DELETE /{config_key}`、历史、回滚、批量同步；渠道凭据（`*Credentials`）落库后即时换装运行中的渠道：`PUT` 把换装失败报给调用方，批量同步对整批已落库的凭据键逐个换装、失败只记日志（整批不因某个渠道失败，其余渠道照常换装）；`providers` 落库后：按旧供应商建成的平台去重 LLM 与记忆管理器由配置服务在保存时重建（`PUT`、回滚、批量同步、删除与内部写入方一致，失败只记日志），x-live-search 技能自动启用留在路由层（`PUT`、回滚、批量同步一致） | ✅ |
| `diagnostics.py` | 路由 | `POST /test-local-model`、`POST /test-proxy` | ✅ |

## 依赖关系

- `catalog.py` → `support.py`
- `crud.py` → `support.py`
- `onboarding.py` → `support.py`
