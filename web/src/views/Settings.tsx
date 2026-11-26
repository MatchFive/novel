/// 设置视图（2026-11-25 用户拍板「前端应该有模型配置」）：
/// providers 编辑（base_url / api_key 明文 / lite·standard·pro 模型名）+ 三档映射 +
/// 默认档位；保存 = PUT /api/config 整表写回（未知顶键/段由后端原样保留）。
/// api_key 明文往返是拍板行为（127.0.0.1 单用户本地应用）。

import { useEffect, useMemo, useState } from "react";
import { fetchConfig, saveConfig } from "../api/config";
import type { ConfigBody, HarnessConfig, McpServerEntry, ProviderEntry, SearchEntry } from "../api/config";
import { ApiError } from "../api/client";

const TIERS = ["lite", "standard", "pro"] as const;
type Tier = (typeof TIERS)[number];

const TIER_LABEL: Record<Tier, string> = {
  lite: "lite（轻量档）",
  standard: "standard（标准档）",
  pro: "pro（专业档）",
};

const EMPTY_PROVIDER: ProviderEntry = {
  base_url: "",
  api_key: "",
  lite: "",
  standard: "",
  pro: "",
};

const EMPTY_SEARCH: SearchEntry = {
  provider: "kimi_api",
  base_url: "https://api.moonshot.cn/v1",
  api_key: "",
  limit: 5,
  timeout_seconds: 15,
  followup_rounds: 2,
  mcp_servers: [{ endpoint: "", tool: "search_web", api_key: "", arg: "query" }],
};

const EMPTY_MCP_SERVER: McpServerEntry = { endpoint: "", tool: "search_web", api_key: "", arg: "query" };

/** search provider 选项（与 websearch.py 分支口径一致：minimax_api ≡ minimax 别名）。 */
const SEARCH_PROVIDERS = ["kimi_api", "minimax", "mcp"] as const;

/** 编辑态：行顺序保留（TOML 写回顺序即展示顺序），key 独立字段允许改名。 */
interface ProviderRow {
  key: string;
  entry: ProviderEntry;
}

export function Settings() {
  const [config, setConfig] = useState<HarnessConfig | null>(null);
  const [rows, setRows] = useState<ProviderRow[]>([]);
  const [tierProvider, setTierProvider] = useState<Record<Tier, string>>({
    lite: "", standard: "", pro: "",
  });
  const [defaultTier, setDefaultTier] = useState<Tier>("standard");
  const [webVerify, setWebVerify] = useState(true);
  const [searchEnabled, setSearchEnabled] = useState(false);
  const [search, setSearch] = useState<SearchEntry>({ ...EMPTY_SEARCH });
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    void (async () => {
      try {
        const cfg = await fetchConfig();
        setConfig(cfg);
        setRows(
          Object.entries(cfg.providers).map(([key, entry]) => ({ key, entry: { ...entry } })),
        );
        setTierProvider({
          lite: cfg.tier_provider.lite ?? "",
          standard: cfg.tier_provider.standard ?? "",
          pro: cfg.tier_provider.pro ?? "",
        });
        setDefaultTier(
          (TIERS as readonly string[]).includes(cfg.default_tier)
            ? (cfg.default_tier as Tier)
            : "standard",
        );
        setWebVerify(cfg.web_verify);
        setSearchEnabled(cfg.search !== null);
        if (cfg.search) setSearch({ ...EMPTY_SEARCH, ...cfg.search });
      } catch (err) {
        setError(err instanceof Error ? err.message : String(err));
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  const providerNames = useMemo(() => rows.map((r) => r.key), [rows]);

  function patchRow(index: number, patch: Partial<ProviderEntry>) {
    setRows((prev) =>
      prev.map((r, i) => (i === index ? { ...r, entry: { ...r.entry, ...patch } } : r)),
    );
  }

  function buildBody(): ConfigBody | string {
    const providers: Record<string, ProviderEntry> = {};
    for (const row of rows) {
      const name = row.key.trim();
      if (!name) return "provider 名不能为空";
      if (name in providers) return `provider 名重复：${name}`;
      for (const f of ["base_url", "api_key", "lite", "standard", "pro"] as const) {
        if (!row.entry[f].trim()) return `provider ${name} 的 ${f} 不能为空`;
      }
      providers[name] = { ...row.entry };
    }
    const tier_provider: Record<string, string> = {};
    for (const tier of TIERS) {
      if (!tierProvider[tier]) return `档位 ${tier} 必须选择 provider（三档各自必填）`;
      tier_provider[tier] = tierProvider[tier];
    }
    if (searchEnabled) {
      if (!search.provider.trim()) return "search 的 provider 不能为空";
      if (search.provider !== "mcp" && !search.base_url.trim())
        return "search 的 base_url 不能为空";
      if (!search.api_key.trim()) return "search 的 api_key 不能为空（不配请关掉联网检索）";
      if (search.limit < 1) return "search 的 limit 必须 ≥ 1";
      if (search.provider === "mcp") {
        if (search.mcp_servers.length === 0)
          return 'provider 为 "mcp" 时至少配一家 MCP 服务器';
        for (let i = 0; i < search.mcp_servers.length; i++) {
          const srv = search.mcp_servers[i];
          if (!srv.endpoint.trim()) return `MCP 服务器 #${i + 1} 的端点不能为空`;
          if (!srv.tool.trim()) return `MCP 服务器 #${i + 1} 的工具名不能为空`;
        }
      }
    }
    return {
      providers,
      default_provider: tierProvider.standard,
      default_tier: defaultTier,
      web_verify: webVerify,
      tier_provider,
      search: searchEnabled ? { ...search } : null,
    };
  }

  async function save() {
    setNotice(null);
    setError(null);
    const body = buildBody();
    if (typeof body === "string") {
      setError(body);
      return;
    }
    setSaving(true);
    try {
      await saveConfig(body);
      setNotice("已保存并热重载（在飞的 run 用旧配置跑到结束）。");
    } catch (err) {
      setError(err instanceof ApiError ? `保存失败：${err.message}` : String(err));
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <div className="view"><p className="muted">加载中…</p></div>;
  if (error && !config) {
    return (
      <div className="view">
        <div className="view-error">
          <p className="error-text">配置加载失败：{error}</p>
        </div>
      </div>
    );
  }

  return (
    <div className="view">
      <div className="view-header"><h2>设置 · 模型配置</h2></div>
      {config && (
        <p className="muted settings-meta">
          书库：{config.library_root}
          {config.search_configured ? " · 联网检索已配置" : " · 未配置联网检索"}
        </p>
      )}

      <section className="settings-section">
        <h3>Providers（{rows.length}）</h3>
        {rows.length === 0 && (
          <p className="muted empty-hint">（还没有 provider——下方「添加 provider」开始）</p>
        )}
        {rows.map((row, i) => (
          <div className="provider-row" key={i}>
            <label className="provider-name">
              名称
              <input
                value={row.key}
                onChange={(e) =>
                  setRows((prev) => prev.map((r, j) => (j === i ? { ...r, key: e.target.value } : r)))
                }
              />
            </label>
            <label>
              base_url
              <input
                value={row.entry.base_url}
                onChange={(e) => patchRow(i, { base_url: e.target.value })}
                placeholder="https://api.example.com/v1"
              />
            </label>
            <label>
              api_key
              <input
                value={row.entry.api_key}
                onChange={(e) => patchRow(i, { api_key: e.target.value })}
              />
            </label>
            <label>
              lite 模型
              <input
                value={row.entry.lite}
                onChange={(e) => patchRow(i, { lite: e.target.value })}
              />
            </label>
            <label>
              standard 模型
              <input
                value={row.entry.standard}
                onChange={(e) => patchRow(i, { standard: e.target.value })}
              />
            </label>
            <label>
              pro 模型
              <input
                value={row.entry.pro}
                onChange={(e) => patchRow(i, { pro: e.target.value })}
              />
            </label>
            <button
              type="button"
              className="btn-ghost provider-remove"
              onClick={() => setRows((prev) => prev.filter((_, j) => j !== i))}
            >
              删除
            </button>
          </div>
        ))}
        <button
          type="button"
          className="btn-ghost"
          onClick={() => setRows((prev) => [...prev, { key: "", entry: { ...EMPTY_PROVIDER } }])}
        >
          ＋ 添加 provider
        </button>
      </section>

      <section className="settings-section">
        <h3>档位映射（三档各自必填 provider）</h3>
        {TIERS.map((tier) => (
          <label className="tier-row" key={tier}>
            {TIER_LABEL[tier]}
            <select
              value={tierProvider[tier]}
              onChange={(e) => setTierProvider((prev) => ({ ...prev, [tier]: e.target.value }))}
            >
              <option value="">（必选）</option>
              {providerNames.map((name) => (
                <option key={name} value={name}>{name}</option>
              ))}
            </select>
          </label>
        ))}
        <label className="tier-row">
          默认档位
          <select
            value={defaultTier}
            onChange={(e) => setDefaultTier(e.target.value as Tier)}
          >
            {TIERS.map((tier) => (
              <option key={tier} value={tier}>{TIER_LABEL[tier]}</option>
            ))}
          </select>
        </label>
        <label className="tier-row tier-verify">
          <input
            type="checkbox"
            checked={webVerify}
            onChange={(e) => setWebVerify(e.target.checked)}
          />
          允许联网检索（总开关：web_verify——关掉则 web_search 一律回绝，零 HTTP）
        </label>
      </section>

      <section className="settings-section">
        <h3>联网检索（web_search 联网核查）</h3>
        <label className="tier-row tier-verify">
          <input
            type="checkbox"
            checked={searchEnabled}
            onChange={(e) => setSearchEnabled(e.target.checked)}
          />
          启用联网检索（关掉则 web_search 明确回绝，不会凭记忆编造）
        </label>
        {searchEnabled && (
          <div className="search-grid">
            <label>
              provider
              <select
                value={search.provider}
                onChange={(e) => setSearch((s) => ({ ...s, provider: e.target.value }))}
              >
                {SEARCH_PROVIDERS.map((p) => (
                  <option key={p} value={p}>{p}</option>
                ))}
              </select>
            </label>
            <label>
              base_url（mcp 模式不用）
              <input
                value={search.base_url}
                onChange={(e) => setSearch((s) => ({ ...s, base_url: e.target.value }))}
              />
            </label>
            <label>
              api_key
              <input
                value={search.api_key}
                onChange={(e) => setSearch((s) => ({ ...s, api_key: e.target.value }))}
              />
            </label>
            {search.provider === "mcp" && (
              <div className="mcp-servers">
                <div className="mcp-servers-head">
                  <span>MCP 检索服务器（按顺序尝试，第一个出结果的赢）</span>
                  <button
                    type="button"
                    className="btn-ghost"
                    onClick={() =>
                      setSearch((s) => ({
                        ...s,
                        mcp_servers: [...s.mcp_servers, { ...EMPTY_MCP_SERVER }],
                      }))
                    }
                  >
                    ＋ 添加服务器
                  </button>
                </div>
                {search.mcp_servers.map((srv, i) => (
                  <div className="mcp-server-row" key={i}>
                    <label>
                      端点（streamable HTTP）
                      <input
                        value={srv.endpoint}
                        placeholder="https://api.minimax.cn/mcp"
                        onChange={(e) =>
                          setSearch((s) => ({
                            ...s,
                            mcp_servers: s.mcp_servers.map((x, j) =>
                              j === i ? { ...x, endpoint: e.target.value } : x),
                          }))
                        }
                      />
                    </label>
                    <label>
                      工具名
                      <input
                        value={srv.tool}
                        placeholder="search_web"
                        onChange={(e) =>
                          setSearch((s) => ({
                            ...s,
                            mcp_servers: s.mcp_servers.map((x, j) =>
                              j === i ? { ...x, tool: e.target.value } : x),
                          }))
                        }
                      />
                    </label>
                    <label>
                      查询参数名（默认 query）
                      <input
                        value={srv.arg}
                        onChange={(e) =>
                          setSearch((s) => ({
                            ...s,
                            mcp_servers: s.mcp_servers.map((x, j) =>
                              j === i ? { ...x, arg: e.target.value } : x),
                          }))
                        }
                      />
                    </label>
                    <label>
                      api_key（可空=用段级 key）
                      <input
                        value={srv.api_key}
                        onChange={(e) =>
                          setSearch((s) => ({
                            ...s,
                            mcp_servers: s.mcp_servers.map((x, j) =>
                              j === i ? { ...x, api_key: e.target.value } : x),
                          }))
                        }
                      />
                    </label>
                    <button
                      type="button"
                      className="btn-ghost provider-remove"
                      onClick={() =>
                        setSearch((s) => ({
                          ...s,
                          mcp_servers: s.mcp_servers.filter((_, j) => j !== i),
                        }))
                      }
                    >
                      删除
                    </button>
                  </div>
                ))}
              </div>
            )}
            <label>
              单问检索条数
              <input
                type="number"
                min={1}
                value={search.limit}
                onChange={(e) => setSearch((s) => ({ ...s, limit: Number(e.target.value) }))}
              />
            </label>
            <label>
              超时（秒）
              <input
                type="number"
                min={1}
                value={search.timeout_seconds}
                onChange={(e) =>
                  setSearch((s) => ({ ...s, timeout_seconds: Number(e.target.value) }))
                }
              />
            </label>
            <label>
              追问核实轮数
              <input
                type="number"
                min={0}
                value={search.followup_rounds}
                onChange={(e) =>
                  setSearch((s) => ({ ...s, followup_rounds: Number(e.target.value) }))
                }
              />
            </label>
          </div>
        )}
      </section>

      <div className="settings-actions">
        <button type="button" className="btn-primary" disabled={saving} onClick={() => void save()}>
          {saving ? "保存中…" : "保存配置"}
        </button>
      </div>
      {notice && <p className="settings-notice">{notice}</p>}
      {error && <p className="error-text">{error}</p>}
    </div>
  );
}
