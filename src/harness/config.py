"""两级 TOML 配置加载：全局 ``~/.harness/config.toml`` + 项目级 ``.harness/config.toml``。

按 key 浅合并，项目级赢。文件不存在 → 全默认值。
REPL（Task 9）与 LLM 客户端（Task 7）消费本模块的产物。
"""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

_DEFAULT_TIER = "standard"
_DEFAULT_WEB_VERIFY = True

_PROVIDER_FIELDS = ("base_url", "api_key", "lite", "standard", "pro")

#: 模型档位（2026-11-25 用户拍板：三档可各自配 provider）。tier_provider 表的合法键。
TIERS = ("lite", "standard", "pro")

# [search] 段的字段（联网核查，P5 Task 9）。字段裁剪自 seed 的 web 配置：
# include_content/max_queries/near_dup_* 不搬（本地不做嵌入近义合并，见 P4 裁定 3）。
# mcp_servers（2026-11-26 用户拍板「通用 MCP 模式」）：provider="mcp" 时的检索后端
# 列表——按配置顺序逐个尝试，第一个出结果的赢（联网失败一律降级的同口径）。
_SEARCH_FIELDS = ("provider", "base_url", "api_key", "limit", "timeout_seconds",
                  "followup_rounds", "mcp_servers")


@dataclass
class ProviderConfig:
    base_url: str
    api_key: str
    lite: str
    standard: str
    pro: str


@dataclass
class McpServerConfig:
    """一家 MCP 检索服务（web_search 的后端之一，两种接入二选一）：

    - **HTTP**：``endpoint`` = streamable-HTTP 端点（``api_key`` 缺省用
      ``[search].api_key`` 兜底）；
    - **stdio**（Claude Code 式，2026-11-26 用户拍板）：``command``/``args``/``env``
      ——直接起本地子进程（如 ``uvx minimax-coding-plan-mcp``），一次调用一个进程。

    ``arg`` 是查询参数名（不同 MCP 搜索工具的参数名不一，缺省 "query"）。
    """

    tool: str
    endpoint: str = ""
    api_key: str = ""
    arg: str = "query"
    command: str = ""
    args: list[str] = field(default_factory=list)
    env: dict[str, str] = field(default_factory=dict)


@dataclass
class SearchSettings:
    """联网核查配置（``[search]`` 段，缺省段 → ``Settings.search is None`` → web 工具回绝）。

    段缺省时**不建**配置对象（None）——「未配置」与「配了但错」是两种状态，前者零 HTTP
    零 LLM 直接回绝。
    """

    provider: str = "kimi_api"
    base_url: str = "https://api.moonshot.cn/v1"
    api_key: str = ""
    limit: int = 5
    timeout_seconds: int = 15
    followup_rounds: int = 2
    #: provider="mcp" 专用：检索后端列表（按序尝试，首个出结果者赢）。
    mcp_servers: list[McpServerConfig] = field(default_factory=list)


@dataclass
class Settings:
    library_root: Path
    providers: dict[str, ProviderConfig]
    default_provider: str
    default_tier: str
    web_verify: bool
    # 联网核查配置（可选，**放最后带默认值**——既有手工构造 Settings 的调用点不破）
    search: SearchSettings | None = None
    # 档位 → provider 名映射（2026-11-25 用户拍板）：三档可各自配 provider；
    # 缺档由 resolve_tier_providers 回落 default_provider。
    tier_provider: dict[str, str] = field(default_factory=dict)
    # P57：写作类任务（draft_*/check_fix_chapter）专用 provider 名；"" = 全走门面（现状）。
    # 解析点 resolve_task_model：写了但 providers 无此键 → ValueError 点名（fail loud）。
    writing_provider: str = ""


def _read_toml(path: Path) -> dict:
    """读 TOML；文件不存在返回空 dict，其余解析错误照常抛出。"""
    if path is None or not path.exists():
        return {}
    with path.open("rb") as f:
        return tomllib.load(f)


def load_settings(
    global_path: Path | None = None,
    project_path: Path | None = None,
) -> Settings:
    """加载配置。global_path 缺省为 ``~/.harness/config.toml``（调用期求值）。

    两级数据按 key 浅合并，项目级赢。
    """
    if global_path is None:
        global_path = Path.home() / ".harness" / "config.toml"
    g = _read_toml(global_path)
    p = _read_toml(project_path)
    merged = {**g, **p}

    providers: dict[str, ProviderConfig] = {}
    for name, table in merged.get("providers", {}).items():
        missing = [k for k in _PROVIDER_FIELDS if k not in table]
        if missing:
            raise ValueError(
                f"provider {name!r} 缺字段: {', '.join(missing)}"
            )
        providers[name] = ProviderConfig(**{k: table[k] for k in _PROVIDER_FIELDS})

    search = None
    raw_search = merged.get("search")
    if isinstance(raw_search, dict):
        unknown = [k for k in raw_search if k not in _SEARCH_FIELDS]
        if unknown:
            raise ValueError(f"[search] 段含未知字段: {', '.join(sorted(unknown))}")
        kwargs = {k: v for k, v in raw_search.items() if k != "mcp_servers"}
        search = SearchSettings(**kwargs, mcp_servers=_load_mcp_servers(raw_search))

    # 缺省 library_root **调用期**求值 Path.home()（模块级常量会在 import 时钉死
    # 真实 home——测试隔离 patch Path.home 后默认值仍是旧 home，P26）。
    return Settings(
        library_root=Path(merged.get("library_root") or (Path.home() / "novels")),
        providers=providers,
        default_provider=merged.get("default_provider", ""),
        default_tier=merged.get("default_tier", _DEFAULT_TIER),
        web_verify=merged.get("web_verify", _DEFAULT_WEB_VERIFY),
        search=search,
        tier_provider=_load_tier_provider(merged),
        writing_provider=_load_writing_provider(merged),
    )


def _load_writing_provider(merged: dict) -> str:
    """P57：writing_provider 校验：顶层字符串键，缺省 ""。"""
    raw = merged.get("writing_provider", "")
    if not isinstance(raw, str):
        raise TypeError("writing_provider 必须是 provider 名字符串")
    return raw


def _load_mcp_servers(raw_search: dict) -> list[McpServerConfig]:
    """``[search] mcp_servers``（TOML ``[[search.mcp_servers]]`` 表数组）→ 强类型列表。

    每项必须含 endpoint/tool 非空字符串；api_key/arg 缺省。形态非法一律 ValueError
    响亮失败（防拼写错静默丢后端）。
    """
    raw = raw_search.get("mcp_servers")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise TypeError("[search] mcp_servers 必须是表数组（[[search.mcp_servers]]）")
    out: list[McpServerConfig] = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict):
            raise TypeError(f"[search] mcp_servers[{i}] 必须是表")
        unknown = [k for k in item if k not in ("endpoint", "tool", "api_key", "arg",
                                                "command", "args", "env")]
        if unknown:
            raise ValueError(
                f"[search] mcp_servers[{i}] 含未知字段: {', '.join(sorted(unknown))}")
        endpoint = str(item.get("endpoint") or "").strip()
        command = str(item.get("command") or "").strip()
        tool = str(item.get("tool") or "").strip()
        if not tool:
            raise ValueError(f"[search] mcp_servers[{i}] 的 tool 不能为空")
        if bool(endpoint) == bool(command):
            raise ValueError(
                f"[search] mcp_servers[{i}] 必须二选一：endpoint（HTTP）或 command（stdio）")
        args = item.get("args") or []
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            raise ValueError(f"[search] mcp_servers[{i}] 的 args 必须是字符串数组")
        env = item.get("env") or {}
        if not isinstance(env, dict) or not all(
                isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
            raise ValueError(f"[search] mcp_servers[{i}] 的 env 必须是字符串表")
        out.append(McpServerConfig(
            tool=tool, endpoint=endpoint,
            api_key=str(item.get("api_key") or ""), arg=str(item.get("arg") or "query"),
            command=command, args=list(args), env=dict(env)))
    return out


def _load_tier_provider(merged: dict) -> dict[str, str]:
    """tier_provider 表校验：键 ⊆ 档位、值必须是 provider 名字符串。"""
    raw = merged.get("tier_provider", {})
    if not isinstance(raw, dict):
        raise TypeError("tier_provider 必须是 {lite|standard|pro = provider名} 的表")
    bad_keys = [k for k in raw if k not in TIERS]
    if bad_keys:
        raise ValueError(f"tier_provider 含未知档位: {', '.join(sorted(map(str, bad_keys)))}"
                         f"（只许: {', '.join(TIERS)}）")
    bad_vals = [k for k, v in raw.items() if not isinstance(v, str)]
    if bad_vals:
        raise ValueError(f"tier_provider 的值必须是 provider 名字符串: {', '.join(bad_vals)}")
    return dict(raw)


def resolve_tier_providers(settings: Settings) -> dict[str, ProviderConfig]:
    """三档 → ProviderConfig 解析：tier_provider 写了的档位用映射，没写的回落
    default_provider。任一档位解析不出来 → ValueError 点名缺失（fail loud——
    配置写错就该带着定位信息崩出来，而不是静默降级成 stub）。"""
    out: dict[str, ProviderConfig] = {}
    missing = []
    for tier in TIERS:
        name = settings.tier_provider.get(tier) or settings.default_provider
        cfg = settings.providers.get(name)
        if cfg is None:
            missing.append(f"{tier}→{name or '（未配置 default_provider）'}")
        else:
            out[tier] = cfg
    if missing:
        raise ValueError(
            "档位 provider 未配置: " + "、".join(missing)
            + "（~/.harness/config.toml 的 tier_provider / default_provider）")
    return out
