# assets 目录架构

MyrmAgent 产品资产（非框架代码）。官方预置技能种子，启动时由 `app/core/skills/prebuilt_sync.py` 同步到 workspace storage（本地安装的种子自上次完整同步后没变且留存副本齐全时，启动沿用上次结果，首屏之后再对账）。

## 子目录

| 目录 | 职责 |
|------|------|
| `prebuilt_skills/` | 官方 SKILL.md 种子（deep-research、github-workflow、evidence-discipline、workspace-auto-organizer、**wechat-article-formatter** 等，按目录自动发现并同步）。凡引用 `bash_code_execute_tool` 的 skill 含 **Bash execution contract**（必填清晰意图 `reason` + `command`）。**wechat-article-formatter** 依赖 optional extra `wechat-formatter`（`markdown`+`pygments`；`uv sync --extra wechat-formatter`，`--all-extras` 已含）。厂商 OAuth skill 在 frontmatter 声明 `oauth_issuer`（如 `google_workspace`），需配套 `app/api/integrations/` OAuth 流程；harness 按 skill 路径 scoped 注入 token。支持 `references/` 子目录存放辅助文档（如 recipes、pitfalls），由 `prebuilt_bundle_sync.sync_skill_bundle_files()` 自动同步。**ui-design** 是 UI 设计专家的设计流程（用户简报、品牌与既有设计系统优先于自选审美方向；可见的键盘焦点与减少动效两条底线），并附带确定性检查脚本 `scripts/check_ui_design.py`（导入同目录的 `design_rules.py`，两份须一起同步），由 UI 设计专家模板绑定 |
| `prebuilt_agents/` | 预配置 Agent 模板 YAML。支持 individual（单体）和 team（多 Agent 协作团队）两种类型。team 模板定义 members + leader + use_cases，由 `app/api/agents/templates.py` 解析并原子实例化。 |

## 清单文件

| 文件 | 职责 |
|------|------|
| `recommended_skills.yaml` | 技能发现页的第三方推荐清单：每项给出仓库、技能目录、固定到的完整提交、许可证、作者、中英文一句话简介，必要时列出不随安装下发的路径（`exclude`）。由 `app/core/skills/marketplace/recommended.py` 校验加载，安装经市场管线（预览、安全扫描、隔离安装）；移动固定提交前须先让 `tests/integration/skills/test_recommended_skills_pinned_install.py` 在新提交上通过；CI `recommended-skills-pins.yml` 每周把每一项按固定提交装一遍，发现仓库被删、提交取不到或扫描不再通过。 |
