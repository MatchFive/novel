"""项目级质量面板 /quality：聚合既有落库数据（review 快照/issues 台账/chapter_done
事件/章状态）给生成质量度量——零 LLM、纯读、永不崩。

口径钉：通过率分母=有快照的章（定稿无快照单列）；意见密度只计 pending+resolved；
字数口径 = chapter_done 载荷求和，事件缺失回落 front-matter word_count。
"""
import json
from types import SimpleNamespace

from harness.projects import create_project
from harness.run.events import EventLog
from harness.run.issues import IssuesStore
from harness.store.project import ChapterDoc, ProjectStore


def _project(tmp_path):
    info = create_project(tmp_path, "质量书")
    return ProjectStore(info.path)


def _write_snapshot(store, seq, **kw):
    d = store.root / ".harness" / "review"
    d.mkdir(parents=True, exist_ok=True)
    base = {"pass_review": True, "issues": [], "revise_count": 0, "deaified": False,
            "flavor_score": 0.0, "at": "t"}
    base.update(kw)
    (d / f"{seq}.json").write_text(json.dumps(base, ensure_ascii=False),
                                   encoding="utf-8")


def test_collect_aggregates_all_sources(tmp_path):
    store = _project(tmp_path)
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "甲", "status": "done",
                                                "word_count": 3000}, body="x"))
    store.write_chapter(ChapterDoc(seq=2, meta={"seq": 2, "title": "乙", "status": "done",
                                                "word_count": 2000}, body="y"))
    store.write_chapter(ChapterDoc(seq=3, meta={"seq": 3, "title": "丙", "status": "writing",
                                                "word_count": 500}, body="z"))
    _write_snapshot(store, 1, revise_count=0, flavor_score=1.5)
    _write_snapshot(store, 2, pass_review=False, revise_count=2, deaified=True,
                    flavor_score=4.0)
    # 第 3 章（writing 半成品）无快照——不应进通过率分母，也不进「定稿无快照」
    log = EventLog(store.root)
    log.append("chapter_done", {"seq": 1, "title": "甲", "words": 3000,
                                "pass_review": True, "flavor_score": 1.5,
                                "memory_status": "extracted"})
    log.append("chapter_done", {"seq": 2, "title": "乙", "words": 2000,
                                "pass_review": False, "flavor_score": 4.0,
                                "memory_status": "failed"})
    issues = IssuesStore(store.root)
    issues.add(source="audit", title="a", detail="d")
    issues.add(source="check", title="b", detail="d")
    second = issues.add(source="check", title="c", detail="d")
    issues.set_status(second.id, "resolved")
    ignored = issues.add(source="audit", title="e", detail="d")
    issues.set_status(ignored.id, "ignored")

    from harness.quality import collect_quality

    r = collect_quality(store)
    assert r.chapters_done == 2 and r.chapters_writing == 1
    assert r.chapters_no_snapshot == 0
    assert r.snap_total == 2 and r.pass_count == 1
    assert r.revise_counts == [0, 2]
    assert r.deaified_count == 1
    assert r.flavor_scores == [1.5, 4.0]
    assert r.total_words == 5000                # chapter_done 载荷求和
    assert r.events_seen == 2
    assert r.memory_ok == 1 and r.memory_failed == 1
    assert r.issues_by_status == {"pending": 2, "resolved": 1, "ignored": 1}


def test_words_fallback_when_events_rotated(tmp_path):
    """chapter_done 事件被轮转走后：字数回落 front-matter word_count 合计，不崩。"""
    store = _project(tmp_path)
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "甲", "status": "done",
                                                "word_count": 3000}, body="x"))
    from harness.quality import collect_quality

    r = collect_quality(store)
    assert r.events_seen == 0 and r.total_words == 3000
    assert r.memory_ok == 0 and r.memory_failed == 0


def test_done_chapter_without_snapshot_counted_separately(tmp_path):
    """定稿但无快照的章单列「无快照」，不偷偷塞进通过率分母。"""
    store = _project(tmp_path)
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "甲", "status": "done",
                                                "word_count": 100}, body="x"))
    from harness.quality import collect_quality

    r = collect_quality(store)
    assert r.chapters_done == 1 and r.chapters_no_snapshot == 1
    assert r.snap_total == 0 and r.pass_count == 0


def test_bad_snapshot_skipped_not_crash(tmp_path):
    store = _project(tmp_path)
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "甲", "status": "done",
                                                "word_count": 100}, body="x"))
    d = store.root / ".harness" / "review"
    d.mkdir(parents=True, exist_ok=True)
    (d / "1.json").write_text("{{{ 坏档", encoding="utf-8")
    from harness.quality import collect_quality

    r = collect_quality(store)
    assert r.snap_total == 0 and r.chapters_no_snapshot == 1   # 坏档不算快照


def test_empty_project_renders_without_data(tmp_path):
    """全新项目（一章未写）：如实说「无数据」，不编造、不崩。"""
    store = _project(tmp_path)
    from harness.quality import collect_quality, render_quality

    lines = render_quality(collect_quality(store))
    text = "\n".join(lines)
    assert "定稿 0 章" in text
    assert "无快照" in text
    assert "意见台账：空" in text


def test_render_lines_quality_phrases(tmp_path):
    store = _project(tmp_path)
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "甲", "status": "done",
                                                "word_count": 10000}, body="x"))
    _write_snapshot(store, 1, revise_count=0, flavor_score=2.0)
    EventLog(store.root).append("chapter_done",
                                {"seq": 1, "title": "甲", "words": 10000,
                                 "pass_review": True, "flavor_score": 2.0,
                                 "memory_status": "extracted"})
    IssuesStore(store.root).add(source="audit", title="a", detail="d")
    from harness.quality import collect_quality, render_quality

    lines = render_quality(collect_quality(store))
    text = "\n".join(lines)
    assert "审核通过率：1/1（100%）" in text
    assert "0 轮占比 100%" in text
    assert "AI 味 flavor_score：均 2.0 / 最高 2.0" in text
    assert "记忆提取：成功 1 / 失败 0（0% 失败" in text
    assert "pending 1" in text and "每万字 1.0 条" in text


def test_repl_quality_command_prints_panel(tmp_path, capsys):
    """接线：/quality 命令打印聚合面板（零 LLM——无需 provider/components）。"""
    from harness import repl

    store = _project(tmp_path)
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "甲", "status": "done",
                                                "word_count": 100}, body="x"))
    sess = SimpleNamespace(store=store)
    repl._cmd_quality(sess)
    out = capsys.readouterr().out
    assert "质量面板" in out and "定稿 1 章" in out


def test_quality_help_and_dispatch_registered():
    """接线钉：/help 文案与命令分发都注册了 /quality。"""
    import inspect

    from harness import repl

    assert "/quality" in repl._HELP
    src = inspect.getsource(repl)
    assert '"/quality"' in src
