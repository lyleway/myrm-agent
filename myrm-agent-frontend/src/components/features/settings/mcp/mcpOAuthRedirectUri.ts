import { getBackendOrigin } from '@/lib/api';

/** 后端接收 MCP OAuth 授权回跳的路由（`myrm-agent-server/app/api/integrations/oauth/mcp.py` 的 `GET /callback`）。 */
const MCP_OAUTH_CALLBACK_PATH = '/api/v1/integrations/mcp/oauth/callback';

/**
 * MCP OAuth 的回调地址：授权请求发出的 `redirect_uri` 与表单里让用户去服务商处登记的地址都取自这里，
 * 两者逐字相同，服务商拿到的恒为绝对地址。
 */
export const getMcpOAuthRedirectUri = (): string => `${getBackendOrigin()}${MCP_OAUTH_CALLBACK_PATH}`;
