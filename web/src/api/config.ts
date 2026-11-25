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

/** GET /api/config 的响应（api_key 明文回显）。 */
export interface HarnessConfig {
  library_root: string;
  providers: Record<string, ProviderEntry>;
  tier_provider: Record<string, string>;
  default_provider: string;
  default_tier: string;
  web_verify: boolean;
  search_configured: boolean;
}

/** PUT /api/config 的请求体（library_root/[search] 后端写回时原样保留，不在 UI 范围）。 */
export interface ConfigBody {
  providers: Record<string, ProviderEntry>;
  default_provider: string;
  default_tier: string;
  web_verify: boolean;
  tier_provider: Record<string, string>;
}

export function fetchConfig(): Promise<HarnessConfig> {
  return apiGet<HarnessConfig>("/api/config");
}

export function saveConfig(body: ConfigBody): Promise<HarnessConfig> {
  return apiPut<HarnessConfig>("/api/config", body);
}
