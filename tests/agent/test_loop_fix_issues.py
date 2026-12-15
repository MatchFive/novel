"""AgentLoop 接 fix_issues（B19）：异步分发 + 同 run 二次整章重写熔断。

钉死：
- fix_issues 走 _async_tool（await 模块级协程，emit 绑 loop.events.append）；
- 同一 run 已执行过 1 次 write_plot(rewrite=true) 且台账仍有 pending 意见时，
  再次 write_plot(rewrite=true) 直接 noop 拒判、不进 LLM 写作，指路 fix_issues。
"""
import asyncio
import json
from pathlib import Path

import pytest

from harness.agent.loop import AgentLoop
from harness.config import ProviderConfig, Settings
from harness.projects import create_project
from harness.prompts.loader import PromptLoader
from harness.run.approval import ApprovalUI, Choice
from harness.run.constants import WORK_MEMORY_REPLAY
from harness.run.events import EventLog
from harness.run.issues import IssuesStore
from harness.run.memory import WorkMemory
from harness.run.state import RunState
from harness.store.project import ChapterDoc, ProjectStore
from harness.tools import (
    readonly_registry,
    register_modify_tools,
    register_outline_tools,
    register_writing_tools,
)

SELECT_OK = json.dumps({"world_titles": [], "character_names": [],
                        "keywords": [], "need_web": []}, ensure_ascii=False)
REVIEW_PASS = {"chunks": [json.dumps({"pass": True, "issues": []}, ensure_ascii=False)]}
FLAVOR_SCAN_OK = json.dumps({"issues": []}, ensure_ascii=False)
EXTRACT_OK = json.dumps({"events": [], "character_events": [], "info_updates": [],
                         "promise_updates": [],
                         "state_updates": {"characters": [], "world": []}}, ensure_ascii=False)
FIX_OK = json.dumps({"replacement": "晨风掠过山寨"}, ensure_ascii=False)
BODY = "甲拔刀，乙点火。夜风吹过山寨。"


class _FakeCompletion:
    def __init__(self, text, usage=None, tool_calls=None):
        self.text = text
        self.usage = usage
        self.tool_calls = tool_calls


class FakeLLM:
    def __init__(self, script):
        self._script = list(script)
        self.calls = []
        self.stream_calls = []
        self.provider = ProviderConfig(base_url="https://api.test", api_key="k",
                                       lite="m", standard="standard-model", pro="pro-model")

    async def complete(self, messages, *, model, temperature=0.7, max_tokens=8192, thinking=False):
        self.calls.append({"model": model, "prompt": messages[-1]["content"]})
        item = self._script.pop(0)
        if isinstance(item, Exception):
            raise item
        assert not (isinstance(item, dict) and "chunks" in item), "流式载荷被 complete 消费"
        return _FakeCompletion(text=item)

    async def _stream_pieces(self, messages, *, model, temperature, max_tokens,
                             thinking, include_usage, state):
        self.stream_calls.append({"model": model})
        item = self._script.pop(0)
        assert isinstance(item, dict) and "chunks" in item, f"非流式项被 stream 消费: {item!r}"
        for piece in item["chunks"]:
            yield piece

    async def aclose(self):
        return None


def make_settings():
    return Settings(
        library_root=Path("x"),
        providers={"test": ProviderConfig(base_url="https://api.test", api_key="k",
                                          lite="m", standard="standard-model", pro="pro-model")},
        default_provider="test",
        default_tier="standard",
        web_verify=True,
    )


def draft_chunks(n_chars=1200):
    chunks, total, k = [], 0, 1
    while total < n_chars:
        c = f"第{k}段他沿着山道继续往前走，天色一点点暗下来，远处有鸟叫。"
        chunks.append(c)
        total += len(c)
        k += 1
    return {"chunks": chunks}


@pytest.fixture
def store(tmp_path):
    info = create_project(tmp_path, "返修书")
    s = ProjectStore(info.path)
    s.upsert_arcs([{"vol": 1, "title": "卷甲", "goal": "g", "summary": "s",
                    "conflict": "c", "resolution": "r"}])
    s.upsert_plots(1, [{"seq": 1, "title": "开端", "summary": "概要", "conflict": "冲突",
                        "resolution": "收束", "status": "planned"}])
    return s


def make_loop(store, script):
    llm = FakeLLM(script)
    settings = make_settings()
    prompts = PromptLoader(home_dir=store.root)
    ui = ApprovalUI(ask=lambda q, o, m=False, note=None: Choice(indices=[0]))
    registry = readonly_registry(store)
    register_outline_tools(registry, store=store, llm=llm, prompts=prompts, settings=settings)
    register_modify_tools(registry, store=store, llm=llm, prompts=prompts, ui=ui)
    register_writing_tools(registry, store=store, llm=llm, prompts=prompts, settings=settings)
    events = EventLog(store.root)
    state = RunState.new("测试 brief：返修", ["draft"])
    memory = WorkMemory.rebuild(events.tail(WORK_MEMORY_REPLAY * 2))
    loop = AgentLoop(store=store, state=state, events=events, memory=memory,
                     registry=registry, ui=ui, llm=llm, prompts=prompts,
                     deliverables=["draft"], settings=settings)
    return loop, llm, events


def _call(action, args):
    return json.dumps({"thought": "t", "action": action, "args": args}, ensure_ascii=False)


def _obs(events, tool):
    return [e["payload"]["observation"] for e in events.tail(100)
            if e["kind"] == "tool_result" and e["payload"]["tool"] == tool]


def test_loop_dispatches_fix_issues(store):
    doc = ChapterDoc(seq=1, meta={"seq": 1, "title": "题一", "status": "done",
                                  "plot_id": "1-1", "beats": []}, body=BODY)
    store.write_chapter(doc)
    issues = IssuesStore(store.root)
    issue = issues.add("check", "时间错位", "夜里写成风", "夜风吹过山寨", chapter=1)
    finish = json.dumps({"thought": "done", "action": "finish", "args": {"summary": "ok"}})
    loop, llm, events = make_loop(store, [
        _call("fix_issues", {}), FIX_OK, EXTRACT_OK, finish,
    ])
    result = asyncio.run(loop.run())
    assert result.status == "done"
    assert not llm.stream_calls
    assert "晨风掠过山寨" in store.read_chapter(1).body
    assert issues.list("pending") == []
    assert issues.list("resolved")[0].id == issue.id
    assert any("resolved 1" in o for o in _obs(events, "fix_issues"))


def test_third_global_check_same_scope_blocked(store):
    """B24：同一 chapter_ids 范围成功验收 2 次后，第 3 次直接 noop 熔断（零 LLM）。

    不同范围（如 [2]）不受影响；否则 fix_issues → global_check 可无限空转，
    每轮重新抽样/重提记忆，把随机误报越修越多。
    """
    for seq in (1, 2):
        store.write_chapter(ChapterDoc(
            seq=seq, meta={"seq": seq, "title": f"题{seq}", "status": "done"},
            body=f"第{seq}章正文。"))
    check_resp = json.dumps({"verdict": "pass", "issues": []}, ensure_ascii=False)
    finish = json.dumps({"thought": "done", "action": "finish", "args": {"summary": "ok"}})
    loop, llm, events = make_loop(store, [
        _call("global_check", {"chapter_ids": [1]}), check_resp,
        _call("global_check", {"chapter_ids": [1]}), check_resp,
        _call("global_check", {"chapter_ids": [1]}),          # 第 3 次同 scope：熔断
        _call("global_check", {"chapter_ids": [2]}), check_resp,
        finish,
    ])
    result = asyncio.run(loop.run())
    assert result.status == "done"
    obs = _obs(events, "global_check")
    assert len(obs) == 4
    assert "验收完成" in obs[0] and "验收完成" in obs[1]
    assert "NOPROGRESS" in obs[2] and "global_check" in obs[2]
    assert "验收完成" in obs[3]
    # 仅前两次 [1] 与一次 [2] 真正调了验收 LLM（其余为 agent 步决策调用）
    check_calls = [c for c in llm.calls if "【已完成章节（含每章审核快照）】" in c["prompt"]]
    assert len(check_calls) == 3


def test_second_full_rewrite_blocked_while_issues_pending(store):
    beats = [{"pov": "甲", "location": "山道", "event": "一之起", "weight": 1}]
    doc = ChapterDoc(seq=1, meta={"seq": 1, "title": "题一", "status": "done",
                                  "plot_id": "1-1", "beats": beats}, body=BODY)
    store.write_chapter(doc)
    issues = IssuesStore(store.root)
    issues.add("check", "时间错位", "夜里写成风", "夜风吹过山寨", chapter=1)
    rewrite_call = _call("write_plot", {"plot_id": "1-1", "rewrite": True})
    finish = json.dumps({"thought": "done", "action": "finish", "args": {"summary": "ok"}})
    loop, llm, events = make_loop(store, [
        rewrite_call, SELECT_OK, draft_chunks(), REVIEW_PASS, FLAVOR_SCAN_OK, EXTRACT_OK,
        rewrite_call,                      # 第二次整章重写：应被熔断，零写作 LLM
        _call("fix_issues", {}), FIX_OK, EXTRACT_OK,
        finish,
    ])
    result = asyncio.run(loop.run())
    assert result.status == "done"
    obs = _obs(events, "write_plot")
    assert len(obs) == 2
    assert "重写完成" in obs[0]
    assert "fix_issues" in obs[1] and "pending" in obs[1]
    assert "重写完成" not in obs[1]
    # 只跑了第一轮重写的 1 拍流式 + 1 次审核流式
    assert len(llm.stream_calls) == 2
    # 第一轮重写已换掉原句 → 旧引文定位不到时 fix_issues 如实保持 pending，不硬改
    fix_obs = _obs(events, "fix_issues")[0]
    assert "保持 pending 1" in fix_obs and "quote 已不可定位" in fix_obs
    assert store.read_chapter(1).body != BODY
