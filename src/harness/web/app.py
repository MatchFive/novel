"""FastAPI 应用骨架：书架 / state / events 只读 API + 起 run / 命令 API（Task 5）。

约束：

- **禁 asyncio.run()**——与 harness 核心共存同进程；路由全同步（读盘即文件 IO，ms 级）。
  **例外**：Task 5 起 run / commands 路由为 ``async def``——``AsyncRunner.launch``
  要用 ``asyncio.create_task`` 把 run 绑到**本就在跑的事件循环**上（禁另起 loop）。
- 只绑 127.0.0.1、不鉴权（本机单用户，cli ``harness web`` 层负责）。
- ``poll_interval`` / ``heartbeat`` 挂到 ``app.state``，由 SSE 流路由消费（Task 9）。
- ``app.state.runner`` = :class:`AsyncRunner`（Task 5 落地）；state API 的 ``running``
  按 ``runner.running`` 探测。起 run / 命令路由经 ``app.state.sessions`` 缓存的
  :class:`RunSession` 驱动（现建现缓存，单进程内复用 components 与 events 句柄）。
- counts 一律走容错口径：单项目坏文件不能让 state API 500。
"""
from __future__ import annotations

import asyncio
import logging
import tomllib
from pathlib import Path
from typing import Literal

import tomli_w
from fastapi import APIRouter, Depends, FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, field_validator

from harness.characters import carded_names, collect_candidates
from harness.config import TIERS, Settings, load_settings
from harness.memory.store import MemoryStore
from harness.projects import ProjectInfo, create_project, list_projects, rename_project
from harness.run.events import EventLog
from harness.run.issues import Issue, IssuesStore
from harness.run.state import RunState
from harness.session import Components, RunBusyError, RunSession, abort_run, pause_run, resume_run, start_run
from harness.store.frontmatter import FileFormatError
from harness.store.project import ProjectStore
from harness.text import count_words
from harness.web import approvals, readers
from harness.web.runner import AsyncRunner
from harness.web.stream import event_stream

log = logging.getLogger("harness.web")


def _web_dist() -> Path | None:
    """前端构建产物目录（web/dist）；不存在 → None（开发模式不挂静态文件）。

    优先取包相对路径（仓库内 src/harness/web/app.py → 仓库根/web/dist）；
    安装部署场景回退到进程 cwd 下的 web/dist（``harness web`` 从仓库根启动）。
    """
    candidates = [
        Path(__file__).resolve().parents[3] / "web" / "dist",
        Path.cwd() / "web" / "dist",
    ]
    for cand in candidates:
        if cand.is_dir():
            return cand
    return None

#: ``EventLog.tail(n)`` 取末尾 n 条；取全量流给一个大数（n 超过总数时即全量，
#: 语义见 tail 实现），避免 touch EventLog 私有成员。
_TAIL_ALL = 10 ** 9


class ProjectTitleBody(BaseModel):
    """PUT /api/projects/{id}：重命名（改 README 题头，目录 slug 不动）。"""

    title: str


class CreateProjectBody(BaseModel):
    title: str

    @field_validator("title", mode="before")
    @classmethod
    def _title_not_blank(cls, value: object) -> object:
        # strip 后非空才放行：空串 / 纯空白会让 slugify 落出 ""→"-2" 这类畸形 slug。
        if isinstance(value, str) and not value.strip():
            raise ValueError("title 不能为空或纯空白")
        return value


class TaskBody(BaseModel):
    """POST /task 的 body：brief 原文 + 交付物（web 显式给出 → user_specified）。"""

    raw: str
    deliverables: list[str] = ["outline"]

    @field_validator("raw", mode="before")
    @classmethod
    def _raw_not_blank(cls, value: object) -> object:
        # 与 CreateProjectBody._title_not_blank 同口径：空需求不起 run。
        if isinstance(value, str) and not value.strip():
            raise ValueError("raw 不能为空或纯空白")
        return value


class ChapterSaveBody(BaseModel):
    """PUT /chapters/{seq} 的 body：只改正文段（front-matter 不碰，§4.8）。"""

    body: str


class ResolveBody(BaseModel):
    """POST issues/{id}/resolve 的 body：人工终裁状态（resolved / ignored 二选一）。"""

    status: Literal["resolved", "ignored"]


class CharacterDraftBody(BaseModel):
    """POST /characters/draft 的 body：起草一张角色卡草稿（§4.6.2，Task 17）。"""

    name: str
    role_type: Literal["protagonist", "major", "supporting", "daily"]
    requirement: str = ""

    @field_validator("name", mode="before")
    @classmethod
    def _name_not_blank(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            raise ValueError("name 不能为空或纯空白")
        return value


# ------------------------------------------------------------------ 依赖

def _get_settings(request: Request) -> Settings:
    return request.app.state.settings


#: 模块级 Depends 单例（B008：参数默认值里不允许函数调用）。
_SETTINGS_DEP = Depends(_get_settings)


class SkillToggleBody(BaseModel):
    """skill 启停体（P43-T5）：disabled=true 写 .disabled 标记、false 删除。"""

    disabled: bool


def _rmtree_force_writable(func, path, _exc_info) -> None:
    """``shutil.rmtree`` 的 onexc 回调（2026-11-27 用户实测 WinError 5）：项目带
    .git（P35 快照），git objects 在 Windows 上是只读文件——去只读后重试该操作。"""
    import os
    import stat

    os.chmod(path, stat.S_IREAD | stat.S_IWRITE)
    func(path)


class StyleBody(BaseModel):
    """文风档案编辑体（P43-T4）：SKILL.md 整文写回（模块级定义，同 WorldEntryBody 注）。"""

    content: str


class WorldEntryBody(BaseModel):
    """世界观条目编辑体（P43-T3）：original_title 空=新增、非空=编辑（改题/改分类走删旧添新）。

    **模块级**定义——``from __future__ import annotations`` 下局部类解析不到，
    FastAPI 会把 body 参数当 query 参数（422）。
    """

    original_title: str = ""
    title: str
    category: str = ""
    summary: str = ""
    content: str = ""
    importance: str = ""


def _project_info(project_id: str, settings: Settings) -> ProjectInfo:
    """按 list_projects 匹配文件夹名；找不到 → 404。"""
    for info in list_projects(settings.library_root):
        if info.path.name == project_id:
            return info
    raise HTTPException(status_code=404, detail=f"未知项目: {project_id}")


def _store(project_id: str, request: Request, settings: Settings = _SETTINGS_DEP) -> ProjectStore:
    """按项目缓存的 ProjectStore（T5，2026-11-24 缺陷复审）。

    ProjectStore 的文件锁是**实例属性**——每请求新建实例等于零互斥：run 写第 N 章
    （删旧写新）时用户 PUT 同 seq → 旧文件复活、同 seq 两文件并存；两并发 PUT 交错
    read-modify-write 互相覆盖。按项目缓存同一实例，与 ``_session`` 共用。
    """
    stores: dict[str, ProjectStore] = request.app.state.stores
    store = stores.get(project_id)
    if store is None:
        store = stores.setdefault(project_id,
                                  ProjectStore(_project_info(project_id, settings).path))
    return store


_STORE_DEP = Depends(_store)


# ------------------------------------------------------------------ 配置 API（2026-11-25 用户拍板）

class ProviderBody(BaseModel):
    """一家 provider 的可编辑字段（api_key 明文往返——127.0.0.1 单用户本地应用）。"""

    base_url: str
    api_key: str
    lite: str
    standard: str
    pro: str


class McpServerBody(BaseModel):
    """一家 MCP 检索服务：HTTP（endpoint）或 stdio（command/args/env，Claude Code 式）
    二选一；api_key 缺省用 search.api_key 兜底。"""

    tool: str
    endpoint: str = ""
    command: str = ""
    args: list[str] = []
    env: dict[str, str] = {}
    api_key: str = ""
    arg: str = "query"


class SearchBody(BaseModel):
    """``[search]`` 联网检索段（设置视图 2026-11-26 补 UI；api_key 明文往返同 providers）。

    provider="mcp" 时走通用 MCP 搜索后端：mcp_servers 至少一家（校验在
    _validate_config_body），按序尝试、首个出结果者赢——可配多家（官方托管/
    自部署混排）。
    """

    provider: str
    base_url: str = ""
    api_key: str = ""
    limit: int = 5
    timeout_seconds: int = 15
    followup_rounds: int = 2
    mcp_servers: list[McpServerBody] = []


class ConfigBody(BaseModel):
    """PUT /api/config：providers 整表 + 档位映射。library_root 不在 UI 范围，
    写回时原样保留（见 _write_config）。

    ``search`` 三态（model_fields_set 区分，2026-11-26）：**未提供** = 磁盘原段
    保留；**显式 null** = 删 [search] 段；**对象** = 整段写入。
    """

    providers: dict[str, ProviderBody]
    default_provider: str = ""
    default_tier: str = "standard"
    web_verify: bool = True
    tier_provider: dict[str, str] = {}
    search: SearchBody | None = None


def _validate_config_body(body: ConfigBody) -> str | None:
    """配置校验，返回错误文案（None = 通过）。fail fast 在写盘前。"""
    for name, p in body.providers.items():
        if not name.strip():
            return "provider 名不能为空"
        for field_name, value in (("base_url", p.base_url), ("api_key", p.api_key),
                                  ("lite", p.lite), ("standard", p.standard), ("pro", p.pro)):
            if not isinstance(value, str) or not value.strip():
                return f"provider {name!r} 的 {field_name} 不能为空"
    if body.providers and body.default_provider not in body.providers:
        return f"default_provider {body.default_provider!r} 不在 providers 里"
    if body.default_tier not in TIERS:
        return f"default_tier 只许 {', '.join(TIERS)}"
    for tier, name in body.tier_provider.items():
        if tier not in TIERS:
            return f"tier_provider 含未知档位 {tier!r}（只许 {', '.join(TIERS)}）"
        if name not in body.providers:
            return f"tier_provider[{tier}] = {name!r} 不在 providers 里"
    if body.search is not None:
        for field_name in ("provider", "api_key"):
            if not getattr(body.search, field_name).strip():
                return f"search 的 {field_name} 不能为空"
        # mcp 模式不用 base_url（端点在 mcp_endpoint）——其余 provider 仍必填。
        if body.search.provider != "mcp" and not body.search.base_url.strip():
            return "search 的 base_url 不能为空"
        if body.search.limit < 1:
            return "search 的 limit 必须 ≥ 1"
        if body.search.provider == "mcp":
            if not body.search.mcp_servers:
                return 'provider 为 "mcp" 时 mcp_servers 至少配一家'
            for i, srv in enumerate(body.search.mcp_servers):
                if not srv.tool.strip():
                    return f"mcp_servers[{i}] 的 tool 不能为空"
                if bool(srv.endpoint.strip()) == bool(srv.command.strip()):
                    return (f"mcp_servers[{i}] 必须二选一：endpoint（HTTP）"
                            f"或 command（stdio 本地命令）")
    return None


def _write_config(path: Path, body: ConfigBody) -> None:
    """写回全局 config.toml：整表替换已知键，**未知顶键与段原样保留**（用户手改的
    library_root/自定义键不丢）。[search] 按三态处理：未提供保留 / 显式 null 删段 /
    对象整段写入（见 ConfigBody docstring）。"""
    try:
        with path.open("rb") as f:
            disk = tomllib.load(f)
    except FileNotFoundError:
        disk = {}
    disk["providers"] = {name: p.model_dump() for name, p in body.providers.items()}
    disk["tier_provider"] = dict(body.tier_provider)
    disk["default_provider"] = body.default_provider
    disk["default_tier"] = body.default_tier
    disk["web_verify"] = body.web_verify
    if "search" in body.model_fields_set:
        if body.search is None:
            disk.pop("search", None)
        else:
            disk["search"] = body.search.model_dump()
    with path.open("wb") as f:
        tomli_w.dump(disk, f)


def _config_view(settings: Settings) -> dict:
    """GET /api/config 的响应（api_key 明文——用户拍板：本地单用户应用）。"""
    return {
        "library_root": str(settings.library_root),
        "providers": {name: {"base_url": p.base_url, "api_key": p.api_key,
                             "lite": p.lite, "standard": p.standard, "pro": p.pro}
                      for name, p in settings.providers.items()},
        "tier_provider": dict(settings.tier_provider),
        "default_provider": settings.default_provider,
        "default_tier": settings.default_tier,
        "web_verify": settings.web_verify,
        "search_configured": settings.search is not None,
        "search": ({"provider": s.provider, "base_url": s.base_url, "api_key": s.api_key,
                    "limit": s.limit, "timeout_seconds": s.timeout_seconds,
                    "followup_rounds": s.followup_rounds,
                    "mcp_servers": [{"endpoint": m.endpoint, "tool": m.tool,
                                     "api_key": m.api_key, "arg": m.arg,
                                     "command": m.command, "args": list(m.args),
                                     "env": dict(m.env)}
                                    for m in s.mcp_servers]}
                   if (s := settings.search) else None),
    }


# ------------------------------------------------------------------ app

def create_app(settings: Settings, *, poll_interval: float = 0.5,
               heartbeat: float = 25.0, config_path: Path | None = None) -> FastAPI:
    """建 FastAPI 应用；settings / runner / 会话缓存挂到 app.state。

    ``config_path``（2026-11-25）：全局 config.toml 路径——配置 API（PUT）写回并
    热重载用；None（嵌入/测试）时 PUT 如实 409。
    """
    app = FastAPI(title="novel-harness", docs_url=None, redoc_url=None)
    app.state.settings = settings
    app.state.config_path = Path(config_path) if config_path is not None else None
    app.state.poll_interval = poll_interval
    app.state.heartbeat = heartbeat
    app.state.runner = AsyncRunner()
    app.state.sessions = {}  # {project_id: RunSession}——现建现缓存，复用 events/state 句柄
    app.state.stores = {}    # {project_id: ProjectStore}——T5：按项目共享实例（文件锁互斥）
    # 终审 Finding ②：fix 在飞的项目集合——fix_issue 与 run/二次 fix 的审批卡共用
    # comp.ui 的 pending.md 单槽，fix 在飞时必须把起 run / 续跑 / 二次 fix 一律挡成 409，
    # 否则两个 waiter 共享一份 pending.answer → 静默错答。finally 里丢弃。
    app.state.fix_projects: set[str] = set()

    def _session(project_id: str) -> RunSession:
        """项目 → RunSession（缓存）。项目存在性由路由的 store 依赖先行 404 保证。"""
        sess = app.state.sessions.get(project_id)
        if sess is None:
            info = _project_info(project_id, settings)
            # T5：与路由依赖共用同一份 ProjectStore（文件锁是实例属性，各建各的 = 零互斥）
            store = app.state.stores.get(project_id)
            if store is None:
                store = app.state.stores.setdefault(project_id, ProjectStore(info.path))
            # force_file_ui=True：web 会话的审批**强制文件协议**——服务端进程 stdin 是
            # TTY 时（Git Bash 终端直连 harness web）不走终端路径 EOF 秒取消，
            # pending.md 照常落地等 /approvals/answer（2026-11-18 验收 Critical ②）。
            sess = RunSession(info, store, settings, force_file_ui=True)
            app.state.sessions[project_id] = sess
        return sess

    def _current_status(sess: RunSession) -> str | None:
        st = sess.load_state()
        return st.status if st is not None else None

    api = APIRouter(prefix="/api")

    # ------------------------------------------------------------ 配置（2026-11-25 用户拍板）

    @api.get("/config")
    def get_config(request: Request) -> dict:
        return _config_view(request.app.state.settings)

    @api.put("/config")
    def put_config(body: ConfigBody, request: Request) -> dict:
        """整表写回全局 config.toml 并热重载：settings 换新 + 会话/项目缓存清空。

        在飞 run 用旧配置跑到结束（components 已构建）；新 run 与新请求按新配置走。
        未传 config_path（嵌入/测试）→ 409；校验失败 400 且不动文件。
        """
        path = request.app.state.config_path
        if path is None:
            return JSONResponse(status_code=409,
                                content={"error": "config_path 未配置（非 harness web 启动）"})
        if (err := _validate_config_body(body)) is not None:
            return JSONResponse(status_code=400, content={"error": err})
        try:
            _write_config(Path(path), body)
            settings = load_settings(global_path=Path(path))
        except (OSError, ValueError, tomllib.TOMLDecodeError) as exc:
            return JSONResponse(status_code=400, content={"error": f"配置写回失败：{exc}"})
        request.app.state.settings = settings
        # 缓存清账：旧 settings 句柄的会话/共享 store 一律作废，下次请求按新配置重建
        request.app.state.sessions.clear()
        request.app.state.stores.clear()
        request.app.state.fix_projects.clear()
        return {"ok": True}

    # ------------------------------------------------------------ 书架

    @api.get("/projects")
    def get_projects(request: Request) -> dict:
        root = request.app.state.settings.library_root
        return {"projects": [{"id": p.path.name, "title": p.title}
                             for p in list_projects(root)]}

    @api.post("/projects")
    def post_projects(body: CreateProjectBody, request: Request) -> dict:
        root = request.app.state.settings.library_root
        info = create_project(Path(root), body.title.strip())
        return {"id": info.path.name, "title": info.title}

    @api.put("/projects/{project_id}")
    def rename_project_endpoint(project_id: str, body: ProjectTitleBody,
                                request: Request) -> dict:
        """重命名项目（2026-11-25 用户反馈「书架编辑」）：改 README 题头，id 不动。

        与 run 不互斥——README 题头非 run 热区（run 写的是 chapters/memory/issues），
        单行原子写竞争代价可忽略。空标题 400；未知项目 404 先行（不动刀）。
        """
        info = _project_info(project_id, request.app.state.settings)  # 404 先行
        title = body.title.strip()
        if not title:
            return JSONResponse(status_code=400, content={"error": "title 不能为空"})
        try:
            rename_project(info.path, title)
        except OSError as exc:
            return JSONResponse(status_code=500, content={"error": f"重命名失败：{exc}"})
        return {"id": project_id, "title": title}

    @api.delete("/projects/{project_id}")
    def delete_project(project_id: str, request: Request) -> dict:
        """删除项目（2026-11-25 用户拍板）：整目录物理删除——**不可恢复**的 destructive
        操作由前端确认卡负责拦手滑；这里只守运行态：run 在飞 → 409 busy（正写着要被
        删的目录）。删后清 sessions/stores/fix_projects 缓存，下次请求不再撞旧句柄。"""
        settings = request.app.state.settings
        info = _project_info(project_id, settings)      # 404 先行（未知项目不动刀）
        if request.app.state.runner.alive():
            return JSONResponse(status_code=409, content={"error": "busy"})
        import shutil
        try:
            shutil.rmtree(info.path, onexc=_rmtree_force_writable)
        except OSError as exc:
            return JSONResponse(status_code=500, content={"error": f"删除失败：{exc}"})
        request.app.state.sessions.pop(project_id, None)
        request.app.state.stores.pop(project_id, None)
        request.app.state.fix_projects.discard(project_id)
        return {"ok": True}

    @api.post("/projects/{project_id}/open_folder")
    def open_project_folder(project_id: str, request: Request) -> dict:
        """打开项目文件夹（2026-11-25 用户拍板）：os.startfile 拉起系统文件管理器。

        路径来自项目注册表（_project_info 按名匹配）——**无任意路径打开面**。
        本机单用户应用（127.0.0.1 无鉴权）下这是刻意能力，不是疏漏。
        """
        import os
        import subprocess
        import sys

        info = _project_info(project_id, request.app.state.settings)   # 404 先行
        try:
            if sys.platform.startswith("win"):
                os.startfile(str(info.path))
            elif sys.platform == "darwin":
                subprocess.Popen(["open", str(info.path)])
            else:
                subprocess.Popen(["xdg-open", str(info.path)])
        except OSError as exc:
            return JSONResponse(status_code=500, content={"error": f"打开失败：{exc}"})
        return {"ok": True}

    # ------------------------------------------------------------ 项目 state

    @api.get("/project/{project_id}/state")
    def get_state(request: Request, store: ProjectStore = _STORE_DEP) -> dict:
        state = RunState.load(store.root)
        runner = getattr(request.app.state, "runner", None)
        return {
            "status": state.status if state else None,
            "brief": state.brief if state else None,
            "counts": _counts(store.root),
            "running": bool(runner is not None and getattr(runner, "running", False)),
        }

    # ------------------------------------------------------------ 事件流

    @api.get("/project/{project_id}/events")
    def get_events(store: ProjectStore = _STORE_DEP, after: int = 0) -> dict:
        events_log = EventLog(store.root)
        # tail(n) 内部已跳过坏行 / 非 dict 行；n 取全量 → events API 的完整流。
        all_events = events_log.tail(_TAIL_ALL)
        events = [e for e in all_events if _is_seq(e.get("seq")) and e["seq"] > after]
        return {"events": events, "last_seq": _last_seq(all_events)}

    # ------------------------------------------------------------ SSE 事件流（Task 9）

    @api.get("/project/{project_id}/stream")
    def get_stream(request: Request, store: ProjectStore = _STORE_DEP,
                   after: int = 0) -> StreamingResponse:
        """SSE：hello 首帧 + 增量事件 + 心跳；after 重连补发 seq>after 后进入稳态增量。"""
        return StreamingResponse(
            event_stream(store, after=after,
                         poll_interval=request.app.state.poll_interval,
                         heartbeat=request.app.state.heartbeat),
            media_type="text/event-stream",
        )

    # ------------------------------------------------------------ 七视图只读 API（Task 6）

    @api.get("/project/{project_id}/outline")
    def get_outline(store: ProjectStore = _STORE_DEP) -> dict:
        return readers.outline_view(store)

    @api.get("/project/{project_id}/chapters")
    def get_chapters(store: ProjectStore = _STORE_DEP) -> dict:
        return readers.chapters_view(store)

    @api.get("/project/{project_id}/chapters/{seq}")
    def get_chapter_detail(seq: int, store: ProjectStore = _STORE_DEP) -> dict:
        try:
            return readers.chapter_detail(store, seq)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"未知章节: {seq}") from None

    @api.put("/project/{project_id}/chapters/{seq}")
    def put_chapter(seq: int, body: ChapterSaveBody, request: Request,
                    store: ProjectStore = _STORE_DEP) -> dict:
        """正文编辑（Task 13）：只换正文段，写盘走 read 回来的 doc.path（§4.8 纪律）。

        T5：run 在跑 → 409——run 写章（删旧写新）与 PUT 交错会旧文件复活/同 seq 两文件
        并存（兄弟路由 task/fix/resume 都有 alive 守卫，本条此前没有）。
        """
        if request.app.state.runner.alive():
            return JSONResponse(status_code=409, content={"error": "busy"})
        try:
            doc = readers.save_chapter_body(store, seq, body.body)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"未知章节: {seq}") from None
        except FileFormatError as exc:
            raise HTTPException(status_code=409, detail=f"front-matter 损坏: {exc}") from exc
        return {"seq": doc.seq, "word_count": count_words(doc.body),
                "status": doc.meta.get("status")}

    @api.get("/project/{project_id}/characters")
    def get_characters(store: ProjectStore = _STORE_DEP) -> dict:
        return readers.characters_view(store)

    @api.post("/project/{project_id}/characters/draft")
    async def post_character_draft(body: CharacterDraftBody, request: Request,
                                   project_id: str, store: ProjectStore = _STORE_DEP):
        """角色卡起草（Task 17）：一次 LLM 调用——**直接 await** 返回 {"card": ...}。

        不起 asyncio task、不 202（前端确认卡拿 card 回填可改；落卡是 Task 18 的 PUT）。
        components 缺（未配置 provider）→ 409；LLM 侧失败 → 500 draft_failed（如实，不硬跑）。
        """
        from harness.characters import CharacterDraftError, draft_character_card
        from harness.prompts.loader import PromptLoader

        sess = _session(project_id)
        comp = sess.components()
        if comp is None:
            return JSONResponse(status_code=409, content={"error": "no_provider"})
        try:
            card = await draft_character_card(
                store=store, llm=comp.llm, prompts=PromptLoader(project_root=sess.store.root),
                settings=request.app.state.settings, name=body.name.strip(),
                role_type=body.role_type, requirement=body.requirement)
        except CharacterDraftError as exc:
            return JSONResponse(status_code=500,
                                content={"error": "draft_failed", "reason": exc.reason})
        return {"card": card}

    @api.put("/project/{project_id}/characters/{name}")
    async def put_character(name: str, body: dict, request: Request, project_id: str,
                            store: ProjectStore = _STORE_DEP):
        """落卡（Task 18）：body = 卡 dict（§4.6.2）→ save_character_card → 202。

        契约逐字：202 ``{"saved": true, "path": str, "reextract_started": [seq...]}``。
        卡一落名册即对已有章记忆逐章重提取（reextract_cast，幂等）——LLM 慢，
        ``asyncio.create_task`` 后台跑（同 loop，禁 asyncio.run），不阻塞应答；
        ``components()`` 缺（未配置 provider）→ 卡照落（落卡不依赖 LLM），
        ``reextract_started`` 如实回 []（绝不硬跑、不起幻影调用）。事件
        ``characters_built`` 由 save_character_card 内发出（§8.4：web 路由调此函数即自带事件）。
        """
        from harness.characters import save_character_card

        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"error": "bad_card"})
        card_name = str(body.get("name") or "").strip()
        if not card_name:
            return JSONResponse(status_code=400, content={"error": "bad_card"})
        if card_name != name:
            # Task 21 follow-up ④：路径名与卡内 name 不一致此前静默落 body name——
            # 两个名字都写进错误里，一致才落。
            return JSONResponse(status_code=400, content={
                "error": f"name 不一致：路径名为 {name!r}，卡内 name 为 {card_name!r}——请对齐后再落卡"})
        sess = _session(project_id)
        try:
            path = save_character_card(store, sess.events, body)
        except ValueError as exc:
            # T4：store 层 validate_character_name 拒收路径不安全名——映射 400 而非 500
            return JSONResponse(status_code=400, content={"error": str(exc)})
        started: list[int] = []
        comp = sess.components()
        if comp is not None:
            # 容错口径：单个坏章不拖垮落卡应答（它仍可重提取——reextract_cast 逐章同口径跳过）
            started = [doc.seq for doc in store.list_chapters(on_error=_warn_bad_chapter)]
            asyncio.create_task(_reextract_cast_task(sess, comp))
        return JSONResponse(status_code=202, content={"saved": True, "path": str(path),
                                                      "reextract_started": started})

    # ---------------------------------------------------------------- 世界观（P43-T3）

    @api.get("/project/{project_id}/world")
    def get_world(store: ProjectStore = _STORE_DEP) -> dict:
        return readers.world_view(store)

    @api.put("/project/{project_id}/world/entries")
    def put_world_entry(body: WorldEntryBody, store: ProjectStore = _STORE_DEP) -> dict:
        title = body.title.strip()
        if not title:
            raise HTTPException(status_code=400, detail="title 不能为空")
        entry = {"title": title,
                 "category": body.category.strip() or "未分类",
                 "summary": body.summary,
                 "content": body.content,
                 # 裁决 4：只校验非空（空白→「中」），存量任意旧值放行
                 "importance": body.importance.strip() or "中"}
        original = body.original_title.strip()
        existing = {e["title"]: e for e in store.read_world()}
        if not original:
            if title in existing:
                raise HTTPException(status_code=409, detail=f"条目已存在：{title}")
            store.upsert_world_entries([entry])
        else:
            if original not in existing:
                raise HTTPException(status_code=404, detail=f"未知条目：{original}")
            old = existing[original]
            if title != original and title in existing:
                # 改题撞到别的已有条目：upsert 按 title 合并会静默吞掉它——拒
                raise HTTPException(status_code=409, detail=f"条目已存在：{title}")
            if title == original and entry["category"] == old["category"]:
                store.upsert_world_entries([entry])  # 原地替换（保位置）
            elif not store.replace_world_entry(original, entry):
                # 终审 #1：read 与 replace 之间 original 消失（run 中 agent 改名/删，
                # 裁决 3 放行该竞态）——不得报假「saved」
                raise HTTPException(status_code=404, detail=f"未知条目：{original}")
        return {"saved": True, "entry": entry}

    @api.delete("/project/{project_id}/world/entries")
    def delete_world_entry(title: str, store: ProjectStore = _STORE_DEP) -> dict:
        """删除条目（query param 传 title——含 ``/`` 的标题不进 path segment）。"""
        if not store.delete_world_entry(title):
            raise HTTPException(status_code=404, detail=f"未知条目：{title}")
        return {"deleted": True}

    # ---------------------------------------------------------------- 文风（P43-T4）

    @api.get("/project/{project_id}/style")
    def get_style(store: ProjectStore = _STORE_DEP) -> dict:
        return readers.style_view(store)

    @api.put("/project/{project_id}/style")
    def put_style(body: StyleBody, store: ProjectStore = _STORE_DEP) -> dict:
        """整文写回文风档案。**无 run-active 守卫**（裁决 3：每拍重读，下一拍生效是特性）。"""
        if not body.content.strip():
            raise HTTPException(status_code=400, detail="content 不能为空")
        try:
            readers.save_style(store, body.content)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return {"saved": True}

    # ---------------------------------------------------------------- Skills（P43-T5）

    @api.get("/project/{project_id}/skills")
    def get_skills(store: ProjectStore = _STORE_DEP) -> dict:
        return readers.skills_view(store)

    @api.get("/project/{project_id}/skills/{dirname}")
    def get_skill_detail(dirname: str, store: ProjectStore = _STORE_DEP) -> dict:
        """skill 详情（含全文）——身份键 = 目录名（裁决 2）；禁用也可见。"""
        view = readers.skill_detail_view(store, dirname)
        if view is None:
            raise HTTPException(status_code=404, detail=f"未知 skill：{dirname}")
        return view

    @api.post("/project/{project_id}/skills/{dirname}/toggle")
    def post_skill_toggle(dirname: str, body: SkillToggleBody,
                          store: ProjectStore = _STORE_DEP) -> dict:
        """启停：禁用后注入全路径（文风钩子/定向注入/agent 加载）视其为不存在。"""
        from harness.skills import set_skill_disabled

        if not set_skill_disabled(store.root, dirname, body.disabled):
            raise HTTPException(status_code=404, detail=f"未知 skill：{dirname}")
        return {"dir": dirname, "disabled": body.disabled}

    @api.get("/project/{project_id}/memory")
    def get_memory(store: ProjectStore = _STORE_DEP) -> dict:
        return readers.memory_view(store)

    @api.get("/project/{project_id}/memory/{seq}")
    def get_chapter_memory(seq: int, store: ProjectStore = _STORE_DEP) -> dict:
        try:
            return readers.chapter_memory_view(store, seq)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail=f"未知章记忆: {seq}") from None

    @api.get("/project/{project_id}/issues")
    def get_issues(source: str | None = None, status: str | None = None,
                   store: ProjectStore = _STORE_DEP) -> list[dict]:
        return readers.issues_view(store, source=source, status=status)

    # ------------------------------------------------------------ 问题台账处置（Task 14）

    @api.post("/project/{project_id}/issues/{issue_id}/resolve")
    def post_issue_resolve(issue_id: str, body: ResolveBody,
                           store: ProjectStore = _STORE_DEP) -> dict:
        """人工终裁（已解决 / 忽略）：只翻台账状态，无需 provider；未知 id → 404。"""
        try:
            issue = IssuesStore(store.root).set_status(issue_id, body.status)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"未知 issue: {issue_id}") from None
        return {"id": issue.id, "status": issue.status}

    @api.post("/project/{project_id}/issues/{issue_id}/fix")
    async def post_issue_fix(request: Request, project_id: str, issue_id: str,
                             store: ProjectStore = _STORE_DEP):
        """「交给 AI 修」：components() 缺（未配置 provider）→ 409（不硬跑，保持 pending）；
        有 run 在跑（runner.alive()）→ 409 busy（不硬跑——fix_issue 与 run 的审批卡
        共用 comp.ui 的 pending.md 协议，并发会互相覆写 pending.answer → 静默错答）；
        本项目的 fix 已在飞（app.state.fix_projects，终审 Finding ②）→ 409 busy——
        pending.md 是单槽，fix 在飞时再起 run/二次 fix 会让两个 waiter 共享一份
        pending.answer：第二个 ask 覆写问题、用户答自己看到的、**两个** waiter 消费同一
        答案（fix 可能在用户从未见过确认卡的情况下应用 diff）；
        否则把项目加进 fix_projects 并 ``asyncio.create_task`` 后台跑 fix_issue → 202
        （进度经事件流可见，fix_issue 内部的 diff 确认卡由审批弹窗应答——同进程
        pending.md 文件协议；槽位在 ``_fix_issue_task`` 的 finally 里丢弃）。
        """
        sess = _session(project_id)
        if request.app.state.runner.alive():
            return JSONResponse(status_code=409, content={"error": "busy"})
        if project_id in request.app.state.fix_projects:
            return JSONResponse(status_code=409, content={"error": "busy"})
        comp = sess.components()
        if comp is None:
            return JSONResponse(status_code=409, content={"error": "no_provider"})
        issue = IssuesStore(store.root).one(issue_id)
        if issue is None:
            raise HTTPException(status_code=404, detail=f"未知 issue: {issue_id}")
        request.app.state.fix_projects.add(project_id)
        asyncio.create_task(_fix_issue_task(sess, comp, issue,
                                            fix_projects=request.app.state.fix_projects,
                                            project_id=project_id))
        return JSONResponse(status_code=202, content={"accepted": True})

    # ------------------------------------------------------------ 起 run / 命令

    @api.post("/project/{project_id}/task")
    async def post_task(body: TaskBody, request: Request, project_id: str,
                        store: ProjectStore = _STORE_DEP):
        """起一个新 run：落盘 state.json + run_started 事件，AsyncRunner 同 loop 驱动。

        async def：launch 的 ``asyncio.create_task`` 需要运行中的事件循环。
        契约：200 {"status": "planning"}；RunBusyError → 409 {"error": "busy"}；
        无 provider → 409（绝不先落幻影 run——守卫/检查都在 start_run 内）。
        """
        sess = _session(project_id)
        # 终审 Finding ②：本项目的 fix 在飞（pending.md 单槽被占）→ 409 busy，
        # 不起第二个 run 去抢槽（两个 waiter 共享一份 pending.answer → 静默错答）。
        if project_id in request.app.state.fix_projects:
            return JSONResponse(status_code=409, content={"error": "busy"})
        try:
            state = start_run(sess, request.app.state.runner, body.raw,
                              list(body.deliverables), user_specified=True)
        except RunBusyError:
            return JSONResponse(status_code=409, content={"error": "busy"})
        if state is None:
            return JSONResponse(status_code=409, content={"error": "no_provider"})
        return {"status": "planning"}

    @api.post("/project/{project_id}/commands/{name}")
    async def post_command(request: Request, project_id: str, name: str,
                           store: ProjectStore = _STORE_DEP):
        """pause / resume / abort：语义全在 session 层（pause_run/resume_run/abort_run）。

        无可作用的 run 时不报错——如实回当前状态（200）；未知命令名 → 404。
        """
        if name not in ("pause", "resume", "abort"):
            raise HTTPException(status_code=404, detail=f"未知命令: {name}")
        sess = _session(project_id)
        runner = request.app.state.runner
        if name == "pause":
            try:
                return {"status": pause_run(sess, "web pause").status}
            except ValueError:
                return {"status": _current_status(sess)}
        if name == "abort":
            try:
                return {"status": abort_run(sess).status}
            except ValueError:
                return {"status": _current_status(sess)}
        # 终审 Finding ②：fix 在飞占住 pending.md 单槽 → 续跑同样 409 busy
        # （resume 起来的 run 与 fix 的确认卡会共用一份 pending.answer）。
        if project_id in request.app.state.fix_projects:
            return JSONResponse(status_code=409, content={"error": "busy"})
        try:
            state = resume_run(sess, runner)
        except RunBusyError:
            return JSONResponse(status_code=409, content={"error": "busy"})
        return {"status": state.status if state is not None else _current_status(sess)}

    # ------------------------------------------------------------ 审批（Task 11）

    approvals.register(api, _STORE_DEP)

    app.include_router(api)

    # 前端托管（G5）：web/dist 存在才挂 StaticFiles（html=True → GET / 直接出单页应用）；
    # dist 不存在（开发模式 / 未构建）不得挂——避免把 404 语义变成挂载点的 500。
    # 挂在 include_router 之后：/api/* 路由优先匹配，静态文件只兜其余路径。
    dist = _web_dist()
    if dist is not None:
        app.mount("/", StaticFiles(directory=dist, html=True), name="web")
    return app


# ------------------------------------------------------------------ 落卡重提取 / 台账修复后台任务

def _warn_bad_chapter(path: Path, exc: FileFormatError) -> None:
    """落卡路由列章的容错回调：坏章记日志跳过（同 _counts 的 _warn 口径）。"""
    log.warning("落卡 reextract_started 跳过坏章: %s（%s）", path, exc)


async def _reextract_cast_task(sess: RunSession, comp: Components) -> None:
    """落卡后的记忆重提取协程体（被 ``asyncio.create_task`` 调起，同 loop，禁 asyncio.run）。

    名册由 ``reextract_cast`` 内部 ``cast_roster(store)`` 现取——刚落的卡即刻进
    各章 ``cast_cards`` 渲染（§8.4：卡一落名册即生效）；逐章幂等，失败的章跳过
    不阻断（P4 铁律）。结果记日志（进度经事件流可见；reextract_chapter 本轮不发事件）。
    """
    from harness.characters import reextract_cast
    from harness.prompts.loader import PromptLoader

    mem = MemoryStore(sess.store.root)
    prompts = PromptLoader(project_root=sess.store.root)
    try:
        seqs = await reextract_cast(store=sess.store, mem=mem, llm=comp.llm,
                                    prompts=prompts, settings=sess.settings)
    except Exception:
        # 对照 _fix_issue_task：一层兜底防「Task exception was never retrieved」
        log.exception("reextract_cast 后台任务失败（项目 %s）", sess.store.root.name)
        return
    log.info("reextract_cast 完成（项目 %s）：重提 %d 章 %s",
             sess.store.root.name, len(seqs), seqs)


async def _fix_issue_task(sess: RunSession, comp: Components, issue: Issue, *,
                          fix_projects: set[str], project_id: str) -> None:
    """「交给 AI 修」的协程体（被 ``asyncio.create_task`` 调起）：repl ``_fix_issue_by_ai``
    的 async 版——同一份 ``harness.audit.fix.fix_issue``，只是驱动方式从
    ``asyncio.run``（repl 的同步世界）换成同 loop 的 create_task（禁另起 loop）。

    确认卡零额外接线：``comp.ui`` 是 ``ApprovalUI(file_base=项目根/.harness)`` 的文件模式，
    fix_issue 的 ``ui.ask`` 写 ``pending.md`` 并轮询 ``pending.answer``——与审批 API
    （Task 11）和 SSE 的 approval_pending 播报（Task 12）读写的是**同一个目录**，
    前端审批弹窗天然能答。观测结果记日志（``emit`` 是 fix_issue 的预留口，本轮不消费）。

    终审 Finding ②：finally 里从 ``fix_projects`` 丢弃本项目槽位——fix 结束（含失败）
    后须立即放行起 run / 续跑 / 二次 fix，否则守卫把项目永久锁成 409 busy。
    """
    from harness.audit.fix import fix_issue
    from harness.prompts.loader import PromptLoader

    mem = MemoryStore(sess.store.root)
    prompts = PromptLoader(project_root=sess.store.root)
    try:
        try:
            text = await fix_issue(store=sess.store, mem=mem, llm=comp.llm, prompts=prompts,
                                   settings=sess.settings, issue=issue,
                                   emit=sess.events.append, ui=comp.ui)
        except Exception:
            # 对照 runner.py 的 _drive：一层兜底防「Task exception was never retrieved」。
            log.exception("fix_issue(%s) 后台任务失败", issue.id)
            return
        log.info("fix_issue(%s) 完成：%s", issue.id, text)
    finally:
        fix_projects.discard(project_id)


# ------------------------------------------------------------------ counts

def _is_seq(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _last_seq(events: list[dict]) -> int:
    """已解析事件流的最大 seq；空流 / 无合法 seq → 0（seq 从 1 起）。"""
    seqs = [e["seq"] for e in events if _is_seq(e.get("seq"))]
    return max(seqs) if seqs else 0


def _counts(root: Path) -> dict:
    """sidebar 计数。读盘一律容错口径：单项目坏文件按 0/跳过计，不让 state API 500。"""
    store = ProjectStore(root)

    def _warn(path: Path, exc: FileFormatError) -> None:
        log.warning("state counts 跳过坏文件: %s（%s）", path, exc)

    chapters = store.list_chapters(on_error=_warn)
    try:
        analysis = collect_candidates(store)
        characters_pending = len(analysis.uncarded_major(carded_names(store)))
    except FileFormatError as exc:
        # collect_candidates 内部 list_chapters 不容错：坏章降级为 0，不拖垮 state API
        log.warning("state counts 角色候选聚合失败（按 0 计）: %s", exc)
        characters_pending = 0
    return {
        "volumes": len(store.read_arcs(on_error=_warn)),
        "plots": len(store.read_plots()),
        "chapters": len(chapters),
        "prose": len([d for d in chapters if d.meta.get("status") == "done"]),
        "characters_pending": characters_pending,
        "memory": len(MemoryStore(root).list_chapter_memories()),
        "issues_pending": len(IssuesStore(root).list("pending")),
        "events_last_seq": _last_seq(EventLog(root).tail(_TAIL_ALL)),
    }
