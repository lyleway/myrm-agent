# services/kanban/task_runner/worktree/

KanbanTaskRunner 的 Git worktree 隔离子包——把任务代码与主仓库工作区隔离，任务完成后在任务工作树内沙箱 landing 回目标分支。由 `lifecycle.py` 编排分支唯一化与终态 landing（`land_branch` + `merge-base --is-ancestor` 核实）、`cleanup.py` 负责 worktree 目录清理（safe 删除防丢数据）、`landing_gate.py` 在父任务合并失败时拦住依赖任务的运行入口、`workdir_gate.py` 在已存的工作目录过宽时拦住运行入口。聚合出口见 `worktree/__init__.py`。

[INPUT]
- task 对象（`task_id`/`branch`/`workspace_path`/`extra_repos`）——分支唯一化、任务所在的仓库与 merge 目标来源
- `myrm_agent_harness.api.git_workspace`——harness 的 git 工具集（worktree add/remove、分支删除、auto-commit、merge、per-repository merge 锁、identity 兜底、分支名校验），每条命令经加固 git argv
- `app.services.kanban.worktree_landing`——进行中的父任务 merge 登记表（`resolve_workspace` 建工作区前、`landing_gate` 判定前等待）

[OUTPUT]
- `resolve_base_dir` / `resolve_repos` / `resolve_workspace` / `resolve_extra_workspaces`——定位任务的工作目录与全部仓库（`resolve_repos` 工作目录排第一，其余仓库在后，没有工作目录则为空）；先等父任务进行中的 merge 落地，再为每个仓库创建 worktree（任务有分支时）；`resolve_extra_workspaces` 给出其余各仓里的工作区，作为附加可写根交给 Agent
- `create_worktree`——为任务创建独立 worktree 分支 `{target_branch}-{task_id[:8]}`（`refs/heads/{target_branch}` 存在时从目标分支顶端切出，否则从 `HEAD` 切出）
- `merge_task_worktree`——任务 COMPLETED 时逐个仓库先经 `recover_interrupted_landing` 恢复自家中断落地态，再自动提交并委托 harness `land_branch` 沙箱落地回目标分支（不切换用户文件夹，每个仓库各持该仓库的 merge 锁）；目录缺失时仅在任务分支不存在或已被目标包含时返回成功；仅在 `merge-base --is-ancestor` 证实后才清理该仓库的目录与分支；某个仓库失败不牵连已合入的仓库，多仓任务的失败带仓库前缀
- `cleanup_worktree` / `cleanup_repo_worktree`——safe/force 两档清理；前者遍历任务的全部仓库（全部清掉才算成功），后者只清一个仓库（合并后的清理只清刚合并完的那个，不碰其余仓库尚未合并的 worktree）
- `hold_for_unlanded_parents`——`KanbanTaskRunner.run` 的入口闸门：先等父任务进行中的 merge 结束，再按父任务事件流判定「完成之后最近一次是合并失败」，是且用户尚未确认则返回 HUMAN 阻塞（原因 `PARENT_MERGE_FAILED_REASON`，前端按这句话译成界面语言，它与 `shared/config/kanban_blocked_reasons.json` 的一致性由 `test_blocked_reason_contract.py` 保证；确认记录在 `metadata[ACKNOWLEDGED_MERGE_FAILURE_KEY]`）；在构造任何上下文之前返回，不调用模型、不改变后续提示词
- `hold_for_unusable_workdir`——`KanbanTaskRunner.run` 的第一道入口闸门：任务（或 board `default_workdir`）的工作目录经 `is_workspace_root_grantable` 复判，过宽（家目录、盘符根、含受保护位置或应用状态目录的上级）则返回 HUMAN 阻塞（原因 `WORKDIR_TOO_BROAD_REASON`，同样由 `shared/config/kanban_blocked_reasons.json` 与 `test_blocked_reason_contract.py` 保证前后端句子一致）；写入口（任务 `workspace_path`、board `default_workdir`）已拒绝这类路径，这里兜住没经过写入口的值（导入实例带来的、直接写库的），用户改好文件夹后解除阻塞即继续；先于 `hold_for_unlanded_parents`，在构造任何上下文之前返回，不调用模型、不改变后续提示词
- `worktree_dir` / `_sanitize_git_branch` / `_worktree_branch_name`——分支名消毒与唯一化（测试直接引用）

[POS]
Kanban worktree 隔离域。子包聚合出口职责：分支名消毒（`_sanitize_git_branch` 统一替换 git 非法字符）、唯一工作分支（`_worktree_branch_name` 防并行任务共享分支时 `git worktree add -B` 强制 reset 丢数据）、依赖等待（`resolve_workspace` 先 `wait_parents_landed`，子任务的 worktree 因此从含父任务已合并产出的仓库切出）、合并失败不带病开工（`landing_gate` 只认同仓库、已完成且有分支的父任务；判定读 `worktree_ops.record_merge_failure` 写下的 `MERGE_CONFLICT` 事件，事件流里没有失败事件即视为已落地（已完成的任务不能再次完成，失败记录不会被覆盖）；用户把任务解除阻塞即是确认，只确认已见过的失败，之后更新的失败会再拦一次；完成与合并之间进程崩溃不留事件，维持原行为；已完成任务的事件 30 天后由 `services/kanban/gc.py` 清理，更早的失败不再拦截；等待在途合并最多 120 秒，超时的合并不再等待，按当时的事件流判定）、终态 merge 闭环（`merge_task_worktree` merge 后清理并删唯一分支，冲突时 `--abort` 恢复 repo 并保留 worktree 供人工处理）、merge 互斥（同仓库由 harness `merge_lock` 串行化，防 "Unable to write index"）、git identity 兜底（未配置时注入 `-c user.name=Myrm Agent`）、防丢数据（dirty worktree 自动提交被拒时保留不删）。上级 SSOT：`../_ARCH.md`。
