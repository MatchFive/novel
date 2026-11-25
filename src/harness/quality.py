"""项目级质量面板（/quality，2026-11-25）：聚合**既有落库数据**度量生成质量——零 LLM 调用。

数据源（全部只读，单一源不重复记账）：

- ``.harness/review/<seq>.json``：每章审核快照（pass_review / revise_count / deaified /
  flavor_score）——审核侧唯一源（与 P5 消费方同源，不另起数据面）；
- ``events.log`` 的 ``chapter_done`` 载荷：``words`` / ``memory_status``——字数与
  记忆提取状态唯一源（快照里没有 memory_status）；
- ``.harness/issues/*.json``：审计（/audit）/验收（/check）意见台账；
- 章节 front-matter ``status``：done 与 writing（半成品/重做中）计数。

口径如实、不粉饰：

- 通过率分母 = 有审核快照的章；定稿但无快照的章单列「无快照」计数，不偷偷塞进分母。
- 意见密度 = (pending+resolved) / (总字数/10000)——ignored 不算「问题」。
- chapter_done 只在活动 events.log 里（轮转归档后老章丢失）——报告中如实注记；
  无 chapter_done 事件时字数回落到定稿章 front-matter 的 word_count 合计。
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path

from harness.run.events import EventLog
from harness.run.issues import IssuesStore
from harness.store.project import ProjectStore

__all__ = ["QualityReport", "collect_quality", "render_quality"]

log = logging.getLogger("quality")

REVIEW_DIR = Path(".harness") / "review"


@dataclass
class QualityReport:
    """聚合结果（render_quality 的唯一输入；字段缺省值即「无数据」口径）。"""

    chapters_done: int = 0
    chapters_writing: int = 0
    chapters_no_snapshot: int = 0          # 定稿但无审核快照（未入通过率分母）
    snap_total: int = 0                    # 有快照的章数（通过率分母）
    pass_count: int = 0
    revise_counts: list[int] = field(default_factory=list)
    deaified_count: int = 0
    flavor_scores: list[float] = field(default_factory=list)
    total_words: int = 0
    memory_ok: int = 0                     # chapter_done 且 memory_status != failed
    memory_failed: int = 0
    events_seen: int = 0                   # 活动 events.log 里的 chapter_done 条数（轮转丢失注记用）
    issues_by_status: dict[str, int] = field(default_factory=dict)


def _load_snapshots(root: Path) -> list[dict]:
    """读 .harness/review/*.json；坏档跳过（与 issues 台账同容错口径，不崩）。"""
    d = root / REVIEW_DIR
    if not d.is_dir():
        return []
    out = []
    for p in sorted(d.glob("*.json")):
        try:
            obj = json.loads(p.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, UnicodeDecodeError, OSError) as exc:
            log.warning("质量面板跳过坏档快照 %s：%s", p, exc)
            continue
        if isinstance(obj, dict):
            out.append(obj)
    return out


def _chapter_done_events(root: Path) -> list[dict]:
    events, _offset = EventLog(root).read_new(0)
    return [e for e in events if isinstance(e, dict) and e.get("kind") == "chapter_done"]


def collect_quality(store: ProjectStore) -> QualityReport:
    """聚合项目质量指标。纯读，永不 raise（任何数据源坏了都降级为计数 0 + 日志）。"""
    root = Path(store.root)
    r = QualityReport()

    # 章状态（done / writing 半成品）
    try:
        docs = store.list_chapters()
    except OSError:
        docs = []
    r.chapters_done = sum(1 for d in docs if d.meta.get("status") == "done")
    r.chapters_writing = sum(1 for d in docs if d.meta.get("status") == "writing")

    # 审核快照（审核侧唯一源）
    snaps = _load_snapshots(root)
    r.snap_total = len(snaps)
    r.pass_count = sum(1 for s in snaps if s.get("pass_review") is True)
    r.revise_counts = [int(s.get("revise_count") or 0) for s in snaps]
    r.deaified_count = sum(1 for s in snaps if s.get("deaified") is True)
    r.flavor_scores = [float(s["flavor_score"]) for s in snaps
                       if isinstance(s.get("flavor_score"), (int, float))]
    snapped = set()
    for p in (root / REVIEW_DIR).glob("*.json"):
        if not p.stem.isdigit():
            continue
        try:
            if isinstance(json.loads(p.read_text(encoding="utf-8")), dict):
                snapped.add(int(p.stem))
        except (json.JSONDecodeError, UnicodeDecodeError, OSError):
            continue                                # 坏档不算快照（也不进「无快照」计数）
    r.chapters_no_snapshot = sum(
        1 for d in docs
        if d.meta.get("status") == "done" and d.seq not in snapped)

    # chapter_done 事件（字数 + 记忆提取状态唯一源）
    try:
        dones = _chapter_done_events(root)
    except OSError:
        dones = []
    r.events_seen = len(dones)
    r.memory_ok = sum(1 for e in dones
                      if (e.get("payload") or {}).get("memory_status") != "failed")
    r.memory_failed = r.events_seen - r.memory_ok
    words = [int((e.get("payload") or {}).get("words") or 0) for e in dones]
    if any(words):
        r.total_words = sum(words)
    else:  # 事件已轮转丢失 → 回落 front-matter word_count 合计
        r.total_words = sum(int(d.meta.get("word_count") or 0) for d in docs)

    # 意见台账
    try:
        issues = IssuesStore(root).list(None)
    except OSError:
        issues = []
    for i in issues:
        r.issues_by_status[i.status] = r.issues_by_status.get(i.status, 0) + 1
    return r


def _pct(part: int, total: int) -> str:
    return f"{(part / total):.0%}" if total else "—"


def render_quality(r: QualityReport) -> list[str]:
    """→ 逐行文本（REPL 直接逐行 print；测试钉文案）。无数据也如实说，不编造。"""
    lines = ["质量面板（纯读现有落库数据，零 LLM）："]
    lines.append(f"章节：定稿 {r.chapters_done} 章 / 半成品 {r.chapters_writing} 章"
                 f" / 定稿无快照 {r.chapters_no_snapshot} 章")
    if r.snap_total:
        zero = sum(1 for c in r.revise_counts if c == 0)
        lines.append(f"审核通过率：{r.pass_count}/{r.snap_total}"
                     f"（{_pct(r.pass_count, r.snap_total)}）"
                     f"；平均修正 {sum(r.revise_counts) / len(r.revise_counts):.1f} 轮"
                     f"（最多 {max(r.revise_counts)} 轮；0 轮占比 "
                     f"{_pct(zero, len(r.revise_counts))}）")
        lines.append(f"去味：{r.deaified_count}/{r.snap_total} 章经过去味")
        if r.flavor_scores:
            lines.append(f"AI 味 flavor_score：均 {sum(r.flavor_scores) / len(r.flavor_scores):.1f}"
                         f" / 最高 {max(r.flavor_scores):.1f}（{len(r.flavor_scores)} 章有值）")
        else:
            lines.append("AI 味 flavor_score：无（快照缺字段）")
    else:
        lines.append("审核：无快照（先跑几章写作再来）")
    if r.events_seen:
        lines.append(f"记忆提取：成功 {r.memory_ok} / 失败 {r.memory_failed}"
                     f"（{_pct(r.memory_failed, r.events_seen)} 失败；口径 = 活动 events.log"
                     " 的 chapter_done，轮转归档的老章不在内）")
    else:
        lines.append("记忆提取：无 chapter_done 事件（活动 events.log 为空或已轮转）")
    active = r.issues_by_status.get("pending", 0) + r.issues_by_status.get("resolved", 0)
    if r.issues_by_status:
        counts = " / ".join(f"{s} {n}" for s, n in sorted(r.issues_by_status.items()))
        density = f"{active / (r.total_words / 10000):.1f}" if r.total_words else "—"
        lines.append(f"意见台账：{counts}（每万字 {density} 条，密度只计 pending+resolved）")
    else:
        lines.append("意见台账：空")
    if r.total_words:
        lines.append(f"总字数：约 {r.total_words}（chapter_done 载荷求和；事件缺失时回落"
                     " front-matter word_count）")
    return lines
