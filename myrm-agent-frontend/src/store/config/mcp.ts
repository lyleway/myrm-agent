import { MCPServiceConfig } from './types';
import { normalizeMCPServiceConfig, normalizeMCPServiceConfigs } from '@/lib/utils/mcp-config';

/**
 * MCP 配置管理模块
 *
 * 注意：不再手动管理 localStorage
 * 所有持久化由 useConfigStore 的 persist 中间件自动处理
 */

// 设置所有MCP配置
export const setMCPConfigs = (configs: MCPServiceConfig[]) => {
  return normalizeMCPServiceConfigs(configs);
};

// 添加MCP配置
export const addMCPConfig = (currentConfigs: MCPServiceConfig[], config: MCPServiceConfig): MCPServiceConfig[] => {
  return [...normalizeMCPServiceConfigs(currentConfigs), normalizeMCPServiceConfig(config)];
};

// 更新MCP配置
export const updateMCPConfig = (
  currentConfigs: MCPServiceConfig[],
  index: number,
  config: MCPServiceConfig,
): MCPServiceConfig[] => {
  const newConfigs = [...normalizeMCPServiceConfigs(currentConfigs)];
  newConfigs[index] = normalizeMCPServiceConfig(config);
  return newConfigs;
};

// 删除MCP配置
export const removeMCPConfig = (currentConfigs: MCPServiceConfig[], index: number): MCPServiceConfig[] => {
  return currentConfigs.filter((_, i) => i !== index);
};
