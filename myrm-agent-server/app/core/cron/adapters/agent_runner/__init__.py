"""[INPUT]
- app.core.cron.adapters.agent_runner.runner::AgentJobRunner (POS: `agent_runner` 的执行核心：`AgentJobRunner` 编排一次 cron 任务的 Agent 执行；执行前检查、会话后置动作、事件流累积、profile 解析由同目录其余模块承担。)

[OUTPUT]
- AgentJobRunner

[POS]
`app.core.cron.adapters.agent_runner` 的唯一入口；实现按执行阶段分布在同一目录的模块中。
"""

from app.core.cron.adapters.agent_runner.runner import AgentJobRunner

__all__ = ["AgentJobRunner"]
