# Permission Control Subpackage Architecture

## 模块定位
本子包负责智能体三档权限模式（Strict / Semi-Auto / Full-Auto）即时切换与高危 Shell 命令阻断检查。

## 文件拓扑与职责

| 文件 | 地位 | 职责 | I/O/P |
|---|---|---|---|
| `thinkingPermissionTypes.ts` | 核心契约 | 定义 3 档权限模式（`PermissionTier` / `PERMISSION_TIER_CONFIGS`）与高危 Shell 命令正则检查规则（`HIGH_RISK_SHELL_PATTERNS` / `isHighRiskCommand` / `PermissionCheckResult`）；档位名称与说明以 `thinkingPermission` 命名空间的 message key 表达 | 纯契约导出与工具函数 |
| `usePermissionTierStore.ts` | 门禁状态机 | 管理三档权限模式切换、只读探测放行、常规文件编辑放行与高危 Shell 阻断判定 | 结合 `shouldAutoApprove` 的安全状态机 |
| `usePermissionAutoApprove.ts` | 桥接 Hook | 将三档权限模式无缝桥接至工具审批流程，实现安全编辑放行与高危命令拦截；调用只能由人答复（`held`，取自审批卡上的 `heldForPerson`）时，哪一档都不自动批准，卡片留给本人 | 审批流专用集成 Hook |
| `PermissionModeTierSwitcher.tsx` | UI 组件 | 三档权限胶囊切换器与规则说明菜单（`DropdownMenu` 门户渲染，不受输入框内裁切容器影响；切换器在输入框主行，不在可收起的选项区），提供少打扰与高安全的可选平衡；三档为 `menuitemradio`，可用方向键与 Esc 操作 | React 可交互组件 |
| `index.ts` | 导出出口 | 子包干净聚合出口 | 模块门面 |
