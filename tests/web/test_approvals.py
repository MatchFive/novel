"""Task 11：审批 API（GET pending 现值 / POST answer）+ SSE approval_pending/approval_cleared。

- 应答 API 与 repl /answer **同一 write_answer**：校验失败 400、pending 已被答/不存在 409。
- SSE：pending.md 出现且未播报 → ``approval_pending``（data {question,options,count,multi}）；
  已被答（pending.md 消失）→ ``approval_cleared``。

帧收集沿用 test_stream 的驱动方式（TestClient 缓冲无限流，见该模块 docstring）。
"""
from __future__ import annotations

import asyncio
import contextlib
import json

import pytest
from fastapi.testclient import TestClient

from harness.config import Settings
from harness.run.approval import _render_pending
from harness.store.project import ProjectStore

PENDING = _render_pending("改吗？", ["改", "不改"], multi=False)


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

    return TestClient(create_app(settings, poll_interval=0.01, heartbeat=0.01))


@pytest.fixture
def fx(client, settings):
    """建项目「批书」，返回 ProjectStore（.harness 目录已就绪）。"""
    resp = client.post("/api/projects", json={"title": "批书"})
    assert resp.status_code == 200
    store = ProjectStore(settings.library_root / "批书")
    (store.root / ".harness").mkdir(parents=True, exist_ok=True)
    return store


def _url(store: ProjectStore, tail: str) -> str:
    return f"/api/project/{store.root.name}/approvals/{tail}"


def _collect(store, *, until, limit=100, timeout=5.0):
    """驱动 event_stream 收帧，直到 until(frames) 为真（同 test_stream._collect）。"""
    from harness.web.stream import event_stream

    async def run():
        frames = []
        gen = event_stream(store, after=0, poll_interval=0.01, heartbeat=0.01)
        try:
            async for chunk in gen:
                frames.append(chunk)
                if until(frames) or len(frames) >= limit:
                    break
        finally:
            with contextlib.suppress(BaseException):
                await gen.aclose()
        return frames

    return asyncio.run(asyncio.wait_for(run(), timeout=timeout))


def _parse(chunk):
    """'event: X\\ndata: {...}\\n\\n' → (name, data dict)；': ping\\n\\n' → (None, None)。"""
    name, data = None, None
    for line in chunk.splitlines():
        if line.startswith("event: "):
            name = line[len("event: "):]
        elif line.startswith("data: "):
            data = json.loads(line[len("data: "):])
    return name, data


# ------------------------------------------------------------------ 应答 API


def test_answer_endpoint_400_on_invalid(client, fx):
    """越界选项号 → 400 {"error": ...}，且**绝不写** pending.answer（Review Focus #2）。"""
    (fx.root / ".harness" / "pending.md").write_text(PENDING, encoding="utf-8")
    resp = client.post(_url(fx, "answer"), json={"indices": [9], "note": ""})
    assert resp.status_code == 400
    assert "error" in resp.json()
    assert not (fx.root / ".harness" / "pending.answer").exists()


def test_answer_endpoint_ok_then_pending_missing_409(client, fx):
    """合法应答 → 200 {"ok": true} 且写盘格式与 repl 一致；答完再问 → 409。"""
    pending_path = fx.root / ".harness" / "pending.md"
    pending_path.write_text(PENDING, encoding="utf-8")
    resp = client.post(_url(fx, "answer"), json={"indices": [1], "note": "同意"})
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}
    lines = (fx.root / ".harness" / "pending.answer").read_text(encoding="utf-8").splitlines()
    assert lines[0] == "1" and lines[1] == "备注:同意"
    # run 侧消费答案后清掉两个文件 → 再答 = pending 已被答/不存在 → 409
    pending_path.unlink()
    resp = client.post(_url(fx, "answer"), json={"indices": [1], "note": ""})
    assert resp.status_code == 409


def test_pending_endpoint_reports_current_value(client, fx):
    """GET pending：有 → pending:true + 解析字段；无 → {"pending": false}。"""
    resp = client.get(_url(fx, "pending"))
    assert resp.status_code == 200
    assert resp.json() == {"pending": False}
    (fx.root / ".harness" / "pending.md").write_text(PENDING, encoding="utf-8")
    body = client.get(_url(fx, "pending")).json()
    assert body["pending"] is True
    assert body["question"] == "改吗？"
    assert body["options"] == ["改", "不改"]
    assert body["count"] == 2 and body["multi"] is False


# ------------------------------------------------------------------ SSE pending 状态机


def test_sse_emits_approval_pending(client, fx):
    """流已起来之后 pending.md 才出现 → 主循环轮询发现 → 播报 approval_pending。"""
    pending_path = fx.root / ".harness" / "pending.md"
    state = {"written": False}

    def until(frames):
        # hello 已出（流进入稳态）后再落 pending.md：播报只能靠轮询，不能靠启动快照。
        if not state["written"] and any(_parse(f)[0] == "hello" for f in frames):
            pending_path.write_text(PENDING, encoding="utf-8")
            state["written"] = True
        return any(_parse(f)[0] == "approval_pending" for f in frames)

    frames = _collect(fx, until=until)
    _name, data = next(_parse(f) for f in frames if _parse(f)[0] == "approval_pending")
    # PENDING 无机器头轮次 → round=None（终审 #1：round 随 pending 一起暴露）
    assert data == {"question": "改吗？", "options": ["改", "不改"], "count": 2,
                    "multi": False, "round": None}


def test_sse_emits_approval_cleared(client, fx):
    """已播报的 pending 被答掉（pending.md 消失）→ 播报警 approval_cleared 复位状态机。"""
    pending_path = fx.root / ".harness" / "pending.md"
    pending_path.write_text(PENDING, encoding="utf-8")
    state = {"announced": False}

    def until(frames):
        if not state["announced"] and any(_parse(f)[0] == "approval_pending" for f in frames):
            state["announced"] = True
            pending_path.unlink()  # run 侧消费答案后清掉两个文件
        return state["announced"] and any(_parse(f)[0] == "approval_cleared" for f in frames)

    frames = _collect(fx, until=until)
    _name, data = next(_parse(f) for f in frames if _parse(f)[0] == "approval_cleared")
    assert data == {}


# ------------------------------------------------------------------ T6（2026-11-24 缺陷复审）

def test_answer_stale_round_409(client, fx):
    """T6：客户端回传**所见轮次**，与当前 pending.md 轮次不符（双击/两标签页跨轮）→
    409——不得被服务端盖上**当前**轮次按新选项数校验通过（用户没见过的问题被静默作答）。"""
    pending_path = fx.root / ".harness" / "pending.md"
    pending_path.write_text(
        _render_pending("改吗？", ["改", "不改"], multi=False, round="b" * 16),
        encoding="utf-8")
    resp = client.post(_url(fx, "answer"),
                       json={"indices": [1], "note": "", "round": "a" * 16})
    assert resp.status_code == 409
    assert not (fx.root / ".harness" / "pending.answer").exists()   # 绝不写字


def test_answer_matching_round_ok(client, fx):
    """回传轮次与当前一致 → 200，答案首行盖该轮次（协议 v2 不变）。"""
    tok = "c" * 16
    (fx.root / ".harness" / "pending.md").write_text(
        _render_pending("改吗？", ["改", "不改"], multi=False, round=tok), encoding="utf-8")
    resp = client.post(_url(fx, "answer"), json={"indices": [2], "note": "", "round": tok})
    assert resp.status_code == 200
    lines = (fx.root / ".harness" / "pending.answer").read_text(encoding="utf-8").splitlines()
    assert lines[0] == f"round:{tok}" and lines[1] == "2"


def test_cancel_stale_round_409(client, fx):
    """T6 同根因：取消路径同样不得跨轮——回传轮次不符 → 409，不写 'c'。"""
    (fx.root / ".harness" / "pending.md").write_text(
        _render_pending("改吗？", ["改", "不改"], multi=False, round="b" * 16),
        encoding="utf-8")
    resp = client.post(_url(fx, "answer"),
                       json={"indices": [], "note": "取消", "round": "a" * 16})
    assert resp.status_code == 409
    assert not (fx.root / ".harness" / "pending.answer").exists()


# ------------------------------------------------------------------ 终审补强（2026-11-24 批次 Final review）

def test_pending_endpoint_exposes_round(client, fx):
    """终审 #1：T6 的 round 校验必须有客户端可回传的来源——GET pending 必须暴露
    机器头轮次（旧实现只返回 question/options/count/multi，前端无从回传 →
    expected_round 恒 None，服务端保护在生产上是死代码）。"""
    tok = "d" * 16
    (fx.root / ".harness" / "pending.md").write_text(
        _render_pending("改吗？", ["改", "不改"], multi=False, round=tok), encoding="utf-8")
    resp = client.get(_url(fx, "pending"))
    assert resp.status_code == 200
    assert resp.json()["round"] == tok


def test_answer_round_source_assertion():
    """终审 #1 接线钉：前端 postAnswer 必须持有并回传所见轮次（409 时已由
    ApprovalDialog 的 onConflict 刷新审批卡，链路闭环）。"""
    from pathlib import Path as _P

    src = (_P(__file__).parents[2] / "web" / "src" / "api" / "approvals.ts") \
        .read_text(encoding="utf-8")
    assert "round" in src.split("postAnswer", 1)[1]
    dialog = (_P(__file__).parents[2] / "web" / "src" / "components" / "ApprovalDialog.tsx") \
        .read_text(encoding="utf-8")
    assert "pending.round" in dialog
