"""fix_issues 工具（B19）：把台账 pending 意见走 audit.fix 定点修复管线，暴露给 agent。

契约钉死：
- 读 IssuesStore("pending")，逐条调 fix_issue(confirm=False)——agent 写作 run 已获正文
  写作授权，**不弹逐条人工确认卡**，也不调用任何 ui.ask；
- 只改 quote 定位到的那一段 → 就地写盘 → 记忆重提取 → issue 置 resolved；
- 无 quote 的全局意见 / quote 定位不到的，如实保持 pending，不硬改；
- args.chapter_id 可选过滤；args.limit 可选限制单次处理条数（缺省 10）；
- 进 _WRITE_FLOW 与 draft 白名单（draft = TOOLS_ALL - 三规划工具）。
"""
from __future__ import annotations

import json
from pathlib import Path

from harness.config import ProviderConfig, Settings
from harness.projects import create_project
from harness.prompts.loader import PromptLoader
from harness.run.issues import IssuesStore
from harness.run.whitelist import allowed_for_run
from harness.store.project import ChapterDoc, ProjectStore
from harness.tools.check import fix_issues

BODY = "甲拔刀，乙点火。夜风吹过山寨。"
QUOTE = "夜风吹过山寨"
NEW_TEXT = "晨风掠过山寨"


class _Resp:
    def __init__(self, text, usage=None):
        self.text = text
        self.usage = usage


class FakeLLM:
    def __init__(self, script):
        self._script = list(script)
        self.calls: list[dict] = []
        self.provider = ProviderConfig(
            base_url="https://api.test", api_key="k",
            lite="m-lite", standard="m-std", pro="m-pro")

    async def complete(self, messages, *, model, temperature=0.7, max_tokens=8192):
        self.calls.append({"model": model, "temperature": temperature,
                           "max_tokens": max_tokens,
                           "prompt": messages[-1]["content"]})
        item = self._script.pop(0)
        if isinstance(item, Exception):
            raise item
        return _Resp(item)


def make_settings():
    return Settings(
        library_root=Path("x"),
        providers={"test": ProviderConfig(base_url="https://api.test", api_key="k",
                                          lite="m-lite", standard="m-std", pro="m-pro")},
        default_provider="test",
        default_tier="standard",
        web_verify=True,
    )


def extract_payload() -> str:
    return json.dumps({
        "events": [{"title": "夜探山寨", "summary": "甲潜入山寨", "location": "山寨",
                    "time_marker": "深夜", "characters": ["甲"],
                    "new_info": ["布防图"], "foreshadow": "后山密道"}],
        "character_events": [], "info_updates": [], "promise_updates": [],
        "state_updates": {"characters": [], "world": []},
    }, ensure_ascii=False)


def fix_payload(replacement: str = NEW_TEXT) -> str:
    return json.dumps({"replacement": replacement}, ensure_ascii=False)


def _project(tmp_path):
    info = create_project(tmp_path, "定点修章书")
    store = ProjectStore(info.path)
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "第1章", "status": "done"},
                                   body=BODY))
    return info, store, IssuesStore(info.path)


async def test_fix_issues_resolves_pending_without_interactive_confirm(tmp_path):
    info, store, issues = _project(tmp_path)
    quote_issue = issues.add("check", "时间锚点错位", "夜里写成黎明", QUOTE, chapter=1)
    global_issue = issues.add("check", "跨章结构问题", "全局无片段", "", chapter=None)
    llm = FakeLLM([fix_payload(), extract_payload()])
    prompts = PromptLoader(project_root=store.root, home_dir=store.root)

    result = await fix_issues(store, llm, prompts, make_settings(), {})

    assert NEW_TEXT in store.read_chapter(1).body
    assert QUOTE not in store.read_chapter(1).body
    assert issues.list("resolved")[0].id == quote_issue.id
    assert [i.id for i in issues.list("pending")] == [global_issue.id]
    assert "resolved 1" in result.text and "pending 1" in result.text
    assert (info.path / "memory" / "0001.md").exists()
    assert len(llm.calls) == 2  # 修复 + 记忆提取；无多余轮次


async def test_fix_issues_empty_and_chapter_filter(tmp_path):
    _info, store, issues = _project(tmp_path)
    store.write_chapter(ChapterDoc(seq=2, meta={"seq": 2, "title": "第2章", "status": "done"},
                                   body="第二夜，老者把剑递了过去。"))
    llm = FakeLLM([])
    prompts = PromptLoader(project_root=store.root, home_dir=store.root)

    empty = await fix_issues(store, llm, prompts, make_settings(), {})
    assert "无待处理意见" in empty.text
    assert llm.calls == []

    issues.add("check", "第1章时间", "细节", QUOTE, chapter=1)
    issues.add("check", "第2章动作", "细节", "老者把剑递了过去", chapter=2)
    llm2 = FakeLLM([fix_payload("老者缓缓收回了剑"), extract_payload()])
    filtered = await fix_issues(store, llm2, prompts, make_settings(), {"chapter_id": 2})
    assert "resolved 1" in filtered.text
    assert "老者缓缓收回了剑" in store.read_chapter(2).body
    assert store.read_chapter(1).body == BODY
    assert len(issues.list("pending")) == 1


def test_fix_issues_in_draft_whitelist():
    assert "fix_issues" in allowed_for_run(["draft"])
