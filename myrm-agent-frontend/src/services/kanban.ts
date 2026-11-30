/**
 * [INPUT]
 * - ./kanban/* (POS: 看板服务分片，按接口域划分)
 *
 * [OUTPUT]
 * - 全部分片导出，调用方只认 `@/services/kanban`
 *
 * [POS]
 * 看板服务门面：把 `kanban/` 下的分片合成一个入口。组件只从 `@/services/kanban` 导入，测试用 `vi.mock('@/services/kanban')`
 * 替换的也是这个模块，所以分片之间的类型引用走 `./types`，不经过门面。
 */

export * from './kanban/types';
export * from './kanban/boards';
export * from './kanban/tasks';
export * from './kanban/race';
export * from './kanban/activity';
export * from './kanban/graph';
export * from './kanban/triage';
export * from './kanban/pipelines';
