# hooks/session-worktrees/

会话独立副本的数据与动作。REST 在 `@/services/sessionWorktrees`，屏幕在 [`components/features/session-worktrees/`](../../components/features/session-worktrees/_ARCH.md)。

## 设计要点

- **读取**：`useSessionWorktrees` 读一场对话的全部副本（每个副本取磁盘上此刻的状态），并给出 `reload`。重读是静默的：旧列表留在屏幕上直到新的到达，重读失败也保留旧列表，因为副本还在；对话切换后迟到的应答不会显示在新对话上；他处（如 `/sandbox` 命令）通过浏览器事件宣布这场对话的副本变了，同样触发重读。
- **忙碌与失败**：`useWorktreeAction` 给任何对副本的动作加上忙碌状态与「用用户语言说的失败」；hook 本身不拦截并发，使用方在 `busy` 时禁用按钮并在处理函数里忽略重复触发；失败本身也经 `onError` 交给调用方，需要读更多信息的对话框（被拒绝的删除要读出会丢多少文件）自己处理。
- **失败用语**：`useWorktreeFailureText` 把失败原因翻成用户语言，一个原因一句话，全部用字面量键（便于 i18n 引用校验）；服务端的英文原文从不展示，未知原因落到通用提示。

## 文件

| 文件 | 职责 |
| ---- | ---- |
| `useSessionWorktrees.ts` | 一场对话的副本：加载中 / 就绪 / 失败，静默 `reload`，监听他处宣布的变化；就绪时同时带「此连接能否交付」 |
| `useWorktreeAction.ts` | 对副本的动作：`busy`、`error`（用户语言）、`run`（成功返回结果；失败返回 `undefined`、记下失败并交给 `onError`）、`clearError` |
| `useWorktreeFailureText.ts` | 失败原因到用户语言句子 |
| `__tests__/` | 单元测试（服务层以模块替身隔离） |

## 依赖

- `@/services/sessionWorktrees`（读取、失败分类、变化事件）
- `@/services/sessionWorktreeTypes`（数据形状、失败原因）
