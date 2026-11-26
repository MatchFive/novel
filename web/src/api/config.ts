/// 配置 API（2026-11-25 用户拍板「前端模型配置」）：GET 读全局配置、PUT 整表写回。
/// 形状契约以 src/harness/web/app.py 的 _config_view / ConfigBody 为准（唯一权威）。
/// api_key 明文往返——127.0.0.1 单用户本地应用，用户拍板。

import { apiGet, apiPut } from "./client";

export interface ProviderEntry {
  base_url: string;
  api_key: string;
  lite: string;
  standard: string;
  pro: string;
}

/** 一家 MCP 检索服务：HTTP（endpoint）或 stdio（command/args/env，Claude Code 式）
 * 二选一；api_key 缺省用 search.api_key 兜底。 */
export interface McpServerEntry {
  tool: string;
  endpoint: string;
  command: string;
  args: string[];
  env: Record<string, string>;
  api_key: string;
  arg: string;
}

/** ``[search]`` 联网检索段（api_key 明文往返同 providers；null = 未配置）。
 * provider="mcp" 走通用 MCP 搜索后端：mcp_servers 可配多家，按序尝试、首个出结果者赢。 */
export interface SearchEntry {
  provider: string;
  base_url: string;
  api_key: string;
  limit: number;
  timeout_seconds: number;
  followup_rounds: number;
  mcp_servers: McpServerEntry[];
}

/** GET /api/config 的响应（api_key 明文回显）。 */
export interface HarnessConfig {
  library_root: string;
  providers: Record<string, ProviderEntry>;
  tier_provider: Record<string, string>;
  default_provider: string;
  default_tier: string;
  web_verify: boolean;
  search_configured: boolean;
  search: SearchEntry | null;
}

/** PUT /api/config 的请求体（library_root 后端写回时原样保留，不在 UI 范围）。
 * search 三态：未提供=保留 / null=删段 / 对象=整段写入——前端总是显式发送。 */
export interface ConfigBody {
  providers: Record<string, ProviderEntry>;
  default_provider: string;
  default_tier: string;
  web_verify: boolean;
  tier_provider: Record<string, string>;
  search: SearchEntry | null;
}

export function fetchConfig(): Promise<HarnessConfig> {
  return apiGet<HarnessConfig>("/api/config");
}

export function saveConfig(body: ConfigBody): Promise<HarnessConfig> {
  return apiPut<HarnessConfig>("/api/config", body);
}
