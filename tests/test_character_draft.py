"""Task 17：draft_character_card + draft_character 工具 + 白名单/签名/注册 + web 起草路由。

口径钉死（brief Step 1 四测 + 1 条路由接线加固）：

- **规整逐字**：缺键补 ""、profile 强制 dict（防模型回字符串）、aliases 强制 list[str]、
  name/role_type 强制入参值——下游 _cast_text/cast_roster 硬依赖此形状（§4.6.2）；
- **路由钉死**：模板首行路由头 pro/0.5/8192（task.auto_character_create），
  调用按 llm.provider.pro + temperature=0.5 + max_tokens=8192 发出；
- **注册/白名单**：draft_character read_only=False，进 TOOLS_ALL 与 _WRITE_FLOW（不进只读集）；
- **web**：POST /characters/draft body {name, role_type, requirement?} → 直接 await 返回
  {"card": ...}（不起后台 task、不 202）；components 缺（未配置 provider）→ 409。
"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from harness.config import ProviderConfig, Settings
from harness.projects import create_project
from harness.prompts.loader import PromptLoader
from harness.store.project import ProjectStore

PROFILE_KEYS = ("gender", "age", "identity", "origin",
                "personality", "motivation", "background",
                "appearance", "speech_style", "ability")


class _Resp:
    def __init__(self, text, usage=None):
        self.text = text
        self.usage = usage


class FakeLLM:
    """complete 顺序脚本：_Resp 项为响应；Exception 项直接 raise。"""

    def __init__(self, script):
        self._script = list(script)
        self.calls: list[dict] = []
        self.provider = ProviderConfig(
            base_url="https://api.test", api_key="k",
            lite="m-lite", standard="m-std", pro="m-pro")

    async def complete(self, messages, *, model, temperature, max_tokens):
        self.calls.append({"model": model, "temperature": temperature,
                           "max_tokens": max_tokens,
                           "prompt": messages[-1]["content"]})
        item = self._script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def fake_llm():
    """工厂 fixture：fake_llm([_Resp(...)]) → FakeLLM。"""
    return FakeLLM


@pytest.fixture
def project(tmp_path):
    info = create_project(tmp_path, "起草书")
    store = ProjectStore(info.path)
    return info, store


def _prompts(info) -> PromptLoader:
    return PromptLoader(home_dir=info.path)


def _payload(**kw) -> str:
    return json.dumps(kw, ensure_ascii=False)


# ------------------------------------------------------------------ 规整 schema

async def test_draft_normalizes_schema(tmp_path, fake_llm, project):
    """假 llm 回缺键/字符串 profile/非标 aliases/stages → 规整成钉死 schema 的卡 dict。"""
    from harness.characters import draft_character_card

    info, store = project
    llm = fake_llm([_Resp(_payload(
        name="模型乱起的名",
        role_type="daily",                     # 与入参不符 → 强制入参值
        aliases="晚儿",                        # 字符串 → 强制 list[str]
        profile={"personality": "豪爽", "ability": None},   # 缺键补 ""、None 不当 "None"
        arc={"stages": "不是数组"},             # stages 非数组 → []
        extra_key="应被丢弃",                   # 钉死 schema 不留陌生键
    ))])
    card = await draft_character_card(store=store, llm=llm, prompts=_prompts(info),
                                      settings=None, name="苏晚", role_type="major")

    assert set(card.keys()) == {"name", "role_type", "aliases", "profile", "arc"}
    assert card["name"] == "苏晚"
    assert card["role_type"] == "major"
    assert card["aliases"] == ["晚儿"]
    assert set(card["profile"].keys()) == set(PROFILE_KEYS)
    # P57-14 维度扩键：gender/age/identity/origin 与六键同列（char-protagonist 五要素
    # 「姓名/性别/年龄/外貌/出身/身份」入 schema——姓名=name 已有，余四键补齐）。
    assert {"gender", "age", "identity", "origin"} <= set(PROFILE_KEYS)
    assert card["profile"]["personality"] == "豪爽"
    assert card["profile"]["ability"] == ""          # None → ""，绝不 "None"
    assert card["profile"]["background"] == ""       # 缺键补 ""
    assert card["profile"]["gender"] == ""           # 新维度键缺键同样补 ""
    assert card["arc"] == {"stages": []}
    # 路由头钉死：pro 档 / temperature=0.5；max_tokens 8192 是基线，按 prompt 长度走
    # resolve_max_tokens 兜底（P54：建卡模板本身 ~11K 字，思考型 provider 下 8192 必截断）
    from harness.llm.policy import resolve_max_tokens
    call = llm.calls[0]
    assert call["model"] == "m-pro"
    assert call["temperature"] == 0.5
    assert call["max_tokens"] == max(8192, resolve_max_tokens(len(call["prompt"])))


async def test_draft_forces_name_and_role(tmp_path, fake_llm, project):
    """模型回的名字/定位一律不采信：name/role_type 强制入参值；非法入参响亮失败。"""
    from harness.characters import ROLE_GUIDES, draft_character_card

    info, store = project
    llm = fake_llm([_Resp(_payload(
        name="别的名字", role_type="protagonist",
        aliases=["阿晚"],
        profile={k: f"{k} 内容" for k in PROFILE_KEYS},
        arc={"stages": [{"from_chapter": 1, "to_chapter": 18, "label": "起势",
                         "age": "20", "profile": {"ability": "只覆盖变化字段"}}]},
    ))])
    card = await draft_character_card(store=store, llm=llm, prompts=_prompts(info),
                                      settings=None, name="苏晚", role_type="major",
                                      requirement="需要一个豪爽的师姐")

    assert card["name"] == "苏晚"                 # 模型回「别的名字」→ 强制入参名
    assert card["role_type"] == "major"          # 模型回 protagonist → 强制入参定位
    assert card["aliases"] == ["阿晚"]
    assert card["profile"]["personality"] == "personality 内容"
    # arc.stages 是结构化 dict 列表时**原样保留**（前端逐条展示/可编辑）
    assert card["arc"]["stages"][0]["label"] == "起势"

    # 提示词按本地契约渲染：入参名与 role_label/role_guide 落入正文
    prompt = llm.calls[0]["prompt"]
    assert "苏晚" in prompt
    assert ROLE_GUIDES["major"][0] in prompt      # role_label（重要配角）
    assert ROLE_GUIDES["major"][1][:10] in prompt  # role_guide 注入
    assert "需要一个豪爽的师姐" in prompt

    # 非法入参响亮失败（不渲染、不调 LLM）
    with pytest.raises(ValueError):
        await draft_character_card(store=store, llm=llm, prompts=_prompts(info),
                                   settings=None, name="苏晚", role_type="bogus")
    with pytest.raises(ValueError):
        await draft_character_card(store=store, llm=llm, prompts=_prompts(info),
                                   settings=None, name="  ", role_type="major")
    assert len(llm.calls) == 1                    # 失败路径零 LLM 调用


def test_tool_registered_and_whitelisted(tmp_path):
    """draft_character：注册 read_only=False；TOOLS_ALL/_WRITE_FLOW 含之、只读集不含。"""
    from harness.run.whitelist import _READONLY, _WRITE_FLOW, TOOLS_ALL, allowed_for_run
    from harness.tools.characters import register_character_tools
    from harness.tools.registry import ToolRegistry

    info = create_project(tmp_path, "注册书")
    store = ProjectStore(info.path)
    reg = ToolRegistry(store)
    register_character_tools(reg, store=store, llm=None, prompts=_prompts(info), settings=None)

    assert "draft_character" in reg.names
    assert reg.is_read_only("draft_character") is False

    assert "draft_character" in TOOLS_ALL
    assert "draft_character" in _WRITE_FLOW
    assert "draft_character" not in _READONLY
    assert "draft_character" in allowed_for_run(["draft"])
    assert "draft_character" in allowed_for_run(["outline"])
    assert "draft_character" not in allowed_for_run(["discuss"])   # 写流程集不进只读集

    # 兜底签名（agent loop【可用工具】渲染用）
    from harness.agent.loop import _FALLBACK_SIG
    assert "draft_character(args: {name, role_type:" in _FALLBACK_SIG["draft_character"]
    assert "protagonist/major/supporting/daily" in _FALLBACK_SIG["draft_character"]
    assert "落卡" in _FALLBACK_SIG["draft_character"]


def _approve_ui():
    """P57-16：永远批准第一项（落卡）的假 UI。"""
    from harness.run.approval import ApprovalUI, Choice

    return ApprovalUI(ask=lambda q, o, m=False, note=None: Choice(indices=[0]))


def _cancel_ui():
    """P57-16：永远选第二项（取消）的假 UI。"""
    from harness.run.approval import ApprovalUI, Choice

    return ApprovalUI(ask=lambda q, o, m=False, note=None: Choice(indices=[1]))


async def test_draft_tool_end_to_end(tmp_path, fake_llm, project):
    """工具层：合法 args → 确认门批准 → 落盘 + 观测已落卡；坏 args → 参数失败（零调用）。"""
    from harness.tools.characters import draft_character

    info, store = project
    llm = fake_llm([_Resp(_payload(
        name="x", role_type="x",
        profile={k: "" for k in PROFILE_KEYS}, arc={"stages": []}))])
    result = await draft_character(store, llm, _prompts(info), None,
                                   {"name": "苏晚", "role_type": "supporting"},
                                   ui=_approve_ui())
    assert result.text.splitlines()[0].startswith("draft_character 完成")
    assert "已落卡" in result.text.splitlines()[0]
    assert store.read_character("苏晚")["role_type"] == "supporting"   # 确认门批准 → 真落盘

    # 非法 role_type → 参数失败观测，不烧 LLM（确认门都到不了）
    bad = await draft_character(store, llm, _prompts(info), None,
                                {"name": "苏晚", "role_type": "bogus"})
    assert bad.text.startswith("draft_character 失败（参数）")
    assert len(llm.calls) == 1


async def test_draft_tool_gate_approve_lands_protagonist(tmp_path, fake_llm, project):
    """P57-16：主角卡过确认门 → 落盘 + protagonists.txt 维护 + characters_built 事件。"""
    from harness.run.events import EventLog
    from harness.tools.characters import draft_character

    info, store = project
    llm = fake_llm([_Resp(_payload(
        name="x", role_type="x",
        profile={k: "" for k in PROFILE_KEYS}, arc={"stages": []}))])
    result = await draft_character(store, llm, _prompts(info), None,
                                   {"name": "苏晚", "role_type": "protagonist"},
                                   ui=_approve_ui())
    assert "已落卡" in result.text.splitlines()[0]
    meta = store.read_character("苏晚")
    assert meta["role_type"] == "protagonist"
    assert "苏晚" in (store.root / ".harness" / "protagonists.txt").read_text(encoding="utf-8")
    built = [e for e in EventLog(store.root).tail(20)
             if e["kind"] == "characters_built"]
    assert built and built[-1]["payload"]["names"] == ["苏晚"]


async def test_draft_tool_gate_cancel_skips_card(tmp_path, fake_llm, project):
    """P57-16：取消（选取消项或抛 ApprovalCancelled）→ 零落卡，草稿 JSON 原样附观测。"""
    import pytest as _pytest

    from harness.run.approval import ApprovalCancelled, ApprovalUI
    from harness.tools.characters import draft_character

    info, store = project

    async def _run(ui):
        llm = fake_llm([_Resp(_payload(
            name="x", role_type="x",
            profile={k: "" for k in PROFILE_KEYS}, arc={"stages": []}))])
        return await draft_character(store, llm, _prompts(info), None,
                                     {"name": "苏晚", "role_type": "supporting"}, ui=ui)

    # 选「取消（不落卡）」项
    result = await _run(_cancel_ui())
    assert "未落卡" in result.text.splitlines()[0]
    payload = json.loads("\n".join(result.text.splitlines()[1:]))   # 草稿一张不丢
    assert payload["name"] == "苏晚"
    with _pytest.raises(FileNotFoundError):
        store.read_character("苏晚")

    # UI 抛 ApprovalCancelled（文件协议 c/取消 路径）同口径
    exc_ui = ApprovalUI(ask=lambda q, o, m=False, note=None: (_ for _ in ()).throw(
        ApprovalCancelled()))
    result2 = await _run(exc_ui)
    assert "未落卡" in result2.text.splitlines()[0]
    with _pytest.raises(FileNotFoundError):
        store.read_character("苏晚")


async def test_draft_tool_cancel_note_and_gate_summary(tmp_path, fake_llm, project):
    """P59-M2：确认门附身份/动机摘要；取消备注回传观测首行，后续行仍为纯 JSON。"""
    from harness.run.approval import ApprovalUI, Choice
    from harness.tools.characters import draft_character

    info, store = project
    prof = {k: "" for k in PROFILE_KEYS}
    prof["identity"] = "灰杉领男爵（冒名）"
    prof["motivation"] = "查清林知夏为何像精灵刺客"
    llm = fake_llm([_Resp(_payload(name="瑟洛薇", role_type="protagonist",
                                   profile=prof, arc={"stages": []}))])
    seen: list[str] = []

    def ask(q, o, m=False, note=None):
        seen.append(q)
        return Choice(indices=[1], note="蓝星名统一为林知夏")

    result = await draft_character(store, llm, _prompts(info), None,
                                   {"name": "瑟洛薇", "role_type": "protagonist"},
                                   ui=ApprovalUI(ask=ask))
    assert "灰杉领男爵" in seen[0] and "林知夏" in seen[0]
    assert "蓝星名统一为林知夏" in result.text.splitlines()[0]
    payload = json.loads("\n".join(result.text.splitlines()[1:]))
    assert payload["name"] == "瑟洛薇"


# ------------------------------------------------------------------ web 路由

@pytest.fixture
def settings(tmp_path):
    return Settings(
        library_root=tmp_path / "novels",
        providers={},
        default_provider="",
        default_tier="standard",
        web_verify=True,
    )


@pytest.fixture
def client(settings):
    from harness.web.app import create_app

    return TestClient(create_app(settings))


@pytest.fixture
def fx(client):
    resp = client.post("/api/projects", json={"title": "起草路由书"})
    assert resp.status_code == 200
    return resp.json()["id"]


def test_draft_endpoint_409_without_provider(client, fx):
    """components 缺（未配置 provider）→ 409（绝不硬跑、不起幻影调用）。"""
    resp = client.post(f"/api/project/{fx}/characters/draft",
                       json={"name": "苏晚", "role_type": "major"})
    assert resp.status_code == 409
    assert "error" in resp.json()


def test_draft_endpoint_returns_card(client, fx, monkeypatch):
    """接线：body 逐字透传 draft_character_card，直接 await 返回 {"card": ...}（非 202）。"""

    s = client.app.state.settings
    s.providers["dummy"] = ProviderConfig(
        base_url="http://127.0.0.1:9/v1", api_key="x", lite="m", standard="m", pro="m")
    s.default_provider = "dummy"

    seen: dict = {}

    async def fake_draft(*, store, llm, prompts, settings, name, role_type, requirement=""):
        seen.update({"name": name, "role_type": role_type, "requirement": requirement})
        return {"name": name, "role_type": role_type, "aliases": [],
                "profile": {k: "" for k in PROFILE_KEYS}, "arc": {"stages": []}}

    monkeypatch.setattr("harness.characters.draft_character_card", fake_draft)

    resp = client.post(f"/api/project/{fx}/characters/draft",
                       json={"name": "苏晚", "role_type": "major", "requirement": "师姐"})
    assert resp.status_code == 200
    payload = resp.json()
    assert payload["card"]["name"] == "苏晚"
    assert seen == {"name": "苏晚", "role_type": "major", "requirement": "师姐"}


# ------------------------------------------------------------------ P53-T4 建卡方法论注入

def _write_skill_md(base, slug, body):
    d = base / slug
    d.mkdir(parents=True, exist_ok=True)
    (d / "SKILL.md").write_text(
        f"---\nname: {slug}\ndescription: t\n---\n\n{body}\n", encoding="utf-8")


async def test_draft_injects_character_skill(tmp_path, fake_llm, project, monkeypatch):
    """R1 接线：prompt 尾注入角色方法论（role_type 直查）；无 skill → 零变化。"""
    from harness import skills as skills_mod
    from harness.characters import draft_character_card

    info, store = project
    empty = tmp_path / "uskills"
    empty.mkdir()
    monkeypatch.setattr(skills_mod, "user_skills_dir", lambda: empty)
    llm = fake_llm([_Resp(_payload(name="甲", role_type="protagonist")),
                    _Resp(_payload(name="甲", role_type="protagonist"))])
    await draft_character_card(store=store, llm=llm, prompts=_prompts(info),
                               settings=None, name="甲", role_type="protagonist")
    assert "【技能：" not in llm.calls[0]["prompt"]   # 零变化

    _write_skill_md(empty, "char-protagonist", "主角方法论正文。")
    llm.calls.clear()
    await draft_character_card(store=store, llm=llm, prompts=_prompts(info),
                               settings=None, name="甲", role_type="protagonist",
                               requirement="师兄型")
    assert "主角方法论正文。" in llm.calls[0]["prompt"]


async def test_draft_injects_keyword_route_before_fallback(tmp_path, fake_llm, project,
                                                           monkeypatch):
    """R1 关键词通道：daily + 需求含「反派」→ char-villain（不落到 char-craft）。"""
    from harness import skills as skills_mod
    from harness.characters import draft_character_card

    info, store = project
    user_dir = tmp_path / "uskills"
    _write_skill_md(user_dir, "char-villain", "反派塑造法。")
    _write_skill_md(user_dir, "char-craft", "人物塑造总纲。")
    monkeypatch.setattr(skills_mod, "user_skills_dir", lambda: user_dir)
    llm = fake_llm([_Resp(_payload(name="魔尊", role_type="daily"))])
    await draft_character_card(store=store, llm=llm, prompts=_prompts(info),
                               settings=None, name="魔尊", role_type="daily",
                               requirement="幕后大反派")
    prompt = llm.calls[0]["prompt"]
    assert "反派塑造法。" in prompt
    assert "人物塑造总纲。" not in prompt


async def test_draft_max_tokens_grows_with_long_requirement(tmp_path, fake_llm, project):
    """P54：思考型 provider 与正文同吃预算——需求长时 max_tokens 必须脱离 8192 钉死，
    走 resolve_max_tokens 兜底（world/规划链 P46 同款），否则输出截断建卡必败。"""
    from harness.characters import draft_character_card
    from harness.llm.policy import resolve_max_tokens

    info, store = project
    long_req = "精通预算与谈判，有隐性的过度承担倾向。" * 120   # ~2400 字需求
    llm = fake_llm([_Resp(_payload(name="甲", role_type="protagonist"))])
    await draft_character_card(store=store, llm=llm, prompts=_prompts(info),
                               settings=None, name="甲", role_type="protagonist",
                               requirement=long_req)
    prompt = llm.calls[0]["prompt"]
    assert llm.calls[0]["max_tokens"] == max(8192, resolve_max_tokens(len(prompt)))
    assert llm.calls[0]["max_tokens"] > 8192        # 长 prompt 不再被 8192 饿死