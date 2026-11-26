import pytest

from harness.projects import create_project
from harness.store.frontmatter import FileFormatError
from harness.store.project import ChapterDoc, ProjectStore


@pytest.fixture
def store(tmp_path):
    info = create_project(tmp_path, "测试书")
    return ProjectStore(info.path)


def test_chapter_round_trip(store):
    doc = ChapterDoc(seq=1, meta={"seq": 1, "title": "开篇", "status": "done",
                                  "beats": [{"pov": "甲", "location": "村口", "event": "出场"}]},
                     body="第一章正文。\n\n第二段。")
    p = store.write_chapter(doc)
    assert p.name == "0001-开篇.md"
    got = store.read_chapter(1)
    assert got.meta["title"] == "开篇" and got.body == doc.body


def test_chapter_title_rename_file(store):
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "旧名", "status": "planned"}, body="x"))
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "新名", "status": "planned"}, body="x"))
    assert [p.name for p in (store.root / "chapters").iterdir()] == ["0001-新名.md"]


def test_read_chapter_fills_path(store):
    """read_chapter 填 ``path``（与 list_chapters 一致）→ 拿它的结果去就地改写时
    不会再落到「按 seq 再 glob 一次」的回退分支（glob 按的是**文件名前缀**，
    与 front-matter 章号不一致时会落到别的章）。"""
    written = store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "开篇",
                                                          "status": "done"}, body="正文"))
    got = store.read_chapter(1)
    assert got.path is not None
    assert got.path == written
    assert got.path.name == "0001-开篇.md"


def test_world_upsert_merges_preserving_hand_edits(store):
    store.upsert_world_entries([{"title": "境界体系", "category": "修炼", "summary": "s", "content": "c", "importance": "高"}])
    world = store.root / "world.md"
    world.write_text(world.read_text(encoding="utf-8").replace("c", "用户手改"), encoding="utf-8")
    store.upsert_world_entries([{"title": "新增条目", "category": "地理", "summary": "s2", "content": "c2", "importance": "中"}])
    entries = store.read_world()
    hand = next(e for e in entries if e["title"] == "境界体系")
    assert "用户手改" in hand["content"]
    assert any(e["title"] == "新增条目" for e in entries)


def _three_world_entries(store):
    store.upsert_world_entries([
        {"title": "境界体系", "category": "修炼", "summary": "s1", "content": "c1", "importance": "高"},
        {"title": "青石宗", "category": "势力", "summary": "s2", "content": "c2", "importance": "中"},
        {"title": "南疆", "category": "地理", "summary": "s3", "content": "c3", "importance": "低"},
    ])


def test_delete_world_entry_removes_block_keeps_others_verbatim(store):
    """delete：整块移除、其余逐字保留；不存在 → False 且文件字节不动。"""
    _three_world_entries(store)
    world = store.root / "world.md"
    before = world.read_text(encoding="utf-8")

    assert store.delete_world_entry("青石宗") is True

    titles = [e["title"] for e in store.read_world()]
    assert titles == ["境界体系", "南疆"]
    after = world.read_text(encoding="utf-8")
    assert "青石宗" not in after

    def _block(text: str, start: str, end: str | None = None) -> str:
        i = text.index(start)
        j = text.index(end, i) if end else len(text)
        return text[i:j]

    # 未触碰两块**逐字**保留（区间机制）：修炼块（到势力标题前）与南疆块（到文件尾）
    assert _block(after, "### 境界体系", "## 势力") == _block(before, "### 境界体系", "## 势力")
    assert _block(after, "### 南疆") == _block(before, "### 南疆")

    snapshot = world.read_bytes()
    assert store.delete_world_entry("不存在") is False
    assert world.read_bytes() == snapshot


def test_replace_world_entry_moves_category(store):
    """replace：同一锁内删旧添新（可改题/改分类）；其余逐字；original 不存在 → False。"""
    _three_world_entries(store)
    world = store.root / "world.md"

    ok = store.replace_world_entry("青石宗", {
        "title": "青石剑宗", "category": "势力·正道",
        "summary": "s2x", "content": "c2x", "importance": "高"})
    assert ok is True

    entries = store.read_world()
    by_title = {e["title"]: e for e in entries}
    assert "青石宗" not in by_title
    moved = by_title["青石剑宗"]
    assert moved["category"] == "势力·正道"
    assert moved["content"] == "c2x" and moved["importance"] == "高"
    assert by_title["境界体系"]["content"] == "c1"  # 其余原样
    assert by_title["南疆"]["content"] == "c3"

    snapshot = world.read_bytes()
    assert store.replace_world_entry("不存在", {"title": "x", "category": "y"}) is False
    assert world.read_bytes() == snapshot


def test_character_file_per_name_and_rename(store):
    store.upsert_character({"name": "陆昭", "role_type": "protagonist", "aliases": ["昭哥"]})
    assert (store.root / "characters" / "陆昭.md").exists()
    store.rename_character("陆昭", "陆昭雪")
    assert not (store.root / "characters" / "陆昭.md").exists()
    assert store.read_character("陆昭雪")["role_type"] == "protagonist"


def test_plots_per_volume_file(store):
    store.upsert_plots(1, [{"seq": 1, "title": "夜袭", "status": "approved", "summary": "s"}])
    assert (store.root / "outline" / "plots" / "vol-01.md").exists()
    assert store.read_plots(1)[0]["title"] == "夜袭"
    assert store.read_plots() == store.read_plots(1)


def test_broken_frontmatter_raises_and_backs_up(store):
    (store.root / "chapters" / "0001-坏章.md").write_text("---\nseq: [坏\n---\n正文\n", encoding="utf-8")
    with pytest.raises(FileFormatError):
        store.read_chapter(1)
    assert (store.root / "chapters" / "0001-坏章.md.bak").exists()


def test_world_multiline_summary_round_trip(store):
    summary = "第一行摘要。\n第二行摘要。"
    store.upsert_world_entries(
        [{"title": "多行摘要", "category": "设定", "summary": summary,
          "content": "正文。", "importance": "低"}])
    got = next(e for e in store.read_world() if e["title"] == "多行摘要")
    assert got["summary"] == summary


def test_plot_multiline_kv_round_trip(store):
    """多行 KV 值（writer 渲染为续行）读回不再丢后续行。"""
    store.upsert_plots(1, [{"seq": 1, "title": "夜袭", "notes": "line1\nline2"}])
    got = store.read_plots(1)
    assert got[0]["notes"] == "line1\nline2"


def test_upsert_arcs_skips_non_dict_with_warning(store, caplog):
    """非 dict 条目跳过 + 警告，不再合并到 key None 互相覆盖。"""
    with caplog.at_level("WARNING", logger="store.project"):
        store.upsert_arcs([{"vol": 1, "title": "第一卷"}, "坏条目", 42,
                           {"vol": 2, "title": "第二卷"}])
    arcs = store.read_arcs()
    assert [a["vol"] for a in arcs] == [1, 2]
    assert "坏条目" in caplog.text


def test_upsert_arcs_merge_ignores_bool_vol(store):
    """手改 vol: true 与真 vol: 1 并存（True==1 索引碰撞会把真第 1 卷静默顶掉）：
    合并只认 int vol——vol 1 被新进条目原位替换，vol true 条目原样存活。"""
    store.upsert_arcs([{"vol": True, "title": "坏卷", "goal": "g"},
                       {"vol": 1, "title": "旧第一卷", "goal": "g"}])
    store.upsert_arcs([{"vol": 1, "title": "新第一卷", "goal": "g2"}])
    arcs = store.read_arcs()
    assert [a["vol"] for a in arcs] == [True, 1]      # 两条都在，坏卷未被吞
    assert arcs[1]["title"] == "新第一卷"               # 真第 1 卷原位更新
    assert arcs[0]["title"] == "坏卷"                   # vol true 条目原样保留


def test_list_characters_empty(store):
    assert store.list_characters() == []


def test_list_characters_two_cards_sorted_by_filename(store):
    store.upsert_character({"name": "陆昭", "role_type": "protagonist", "aliases": ["昭哥"]})
    store.upsert_character({"name": "沈青", "role_type": "supporting", "aliases": []})
    cards = store.list_characters()
    assert [c["name"] for c in cards] == ["沈青", "陆昭"]
    assert cards[0] == {"name": "沈青", "role_type": "supporting", "aliases": []}
    assert cards[1] == {"name": "陆昭", "role_type": "protagonist", "aliases": ["昭哥"]}


def test_list_characters_skips_corrupt_card(store, caplog):
    """坏卡（front-matter 解析失败）跳过 + 警告，其余卡照列。"""
    store.upsert_character({"name": "陆昭", "role_type": "protagonist", "aliases": ["昭哥"]})
    (store.root / "characters" / "坏卡.md").write_text("---\nname: [坏\n---\n", encoding="utf-8")
    with caplog.at_level("WARNING", logger="store.project"):
        cards = store.list_characters()
    assert [c["name"] for c in cards] == ["陆昭"]
    assert "坏卡" in caplog.text


def test_list_characters_aliases_scalar_not_split(store):
    """手改 front-matter 把 aliases 写成标量：整个字符串当一个别名，不拆字符。"""
    (store.root / "characters" / "手改.md").write_text(
        "---\nname: 陆昭\nrole_type: protagonist\naliases: 昭哥\n---\n\n# 陆昭\n", encoding="utf-8")
    cards = store.list_characters()
    assert cards == [{"name": "陆昭", "role_type": "protagonist", "aliases": ["昭哥"]}]


# ------------------------------------------------------------------ 2026-11-24 缺陷复审（D2-D5/D9/D10）

def test_world_entry_empty_summary_roundtrip(store):
    """D2：空摘要+有正文的世界条目往返后 summary/content 不得互换。"""
    store.upsert_world_entries([{"title": "剑宗", "category": "势力",
                                 "summary": "", "content": "天下第一剑宗"}])
    got = store.read_world()
    assert got[0]["summary"] == ""
    assert got[0]["content"] == "天下第一剑宗"


def test_plot_multiline_value_status_like_continuation(store):
    """D3：情节多行值的续行形似状态行（- 状态: done）→ 不得劫持 status、不得截断该值。"""
    store.upsert_plots(1, [{"seq": 1, "title": "夜袭", "status": "planned",
                            "note": "第一行\n- 状态: done"}])
    got = store.read_plots(1)
    assert got[0]["status"] == "planned"
    assert got[0]["note"] == "第一行\n- 状态: done"


def test_list_chapters_tolerates_non_numeric_meta_seq(store):
    """D4：front-matter seq 非数字（手写章 seq: 三）→ 回退文件名前缀章号，
    int() ValueError 不得穿出 on_error 容错。"""
    chapters = store.root / "chapters"
    chapters.mkdir(parents=True, exist_ok=True)
    (chapters / "0003-手写.md").write_text("---\nseq: 三\ntitle: 手写\n---\n正文",
                                           encoding="utf-8")
    docs = store.list_chapters(on_error=lambda p, e: None)
    assert [d.seq for d in docs] == [3]
    assert store.read_chapter(3).meta["title"] == "手写"


def test_write_chapter_crlf_body_no_phantom_blank_lines(store):
    """D5：正文含 \\r\\n 时写盘不得再做换行翻译（\\r\\n → \\r\\r\\n → 读回每个
    \\r\\n 多一个空行，段落被悄悄加分隔）。"""
    body = "第一段。\r\n\r\n第二段。"
    store.write_chapter(ChapterDoc(seq=1, meta={"seq": 1, "title": "题", "status": "done"},
                                   body=body))
    raw = (store.root / "chapters" / "0001-题.md").read_bytes()
    assert b"\r\r\n" not in raw
    # 读回按通用换行归一为 \n——关键是**不多出**幻影空行
    assert store.read_chapter(1).body == "第一段。\n\n第二段。"


def test_split_document_tolerates_utf8_bom(store):
    """D9：UTF-8 BOM 不得让 front-matter 静默失认（Windows 记事本存 md 默认带 BOM）。"""
    chapters = store.root / "chapters"
    chapters.mkdir(parents=True, exist_ok=True)
    (chapters / "0001-题.md").write_bytes(
        "﻿---\nseq: 1\ntitle: 题\n---\n正文".encode())
    got = store.read_chapter(1)
    assert got.meta["title"] == "题"
    assert got.body == "正文"


def test_world_midfile_h1_stays_in_place(store):
    """D10：world.md 中部的 `# ` 行在任何 upsert 后不得被搬到文件开头。"""
    store.upsert_world_entries([{"title": "地理", "category": "地理", "summary": "s"}])
    world = store.root / "world.md"
    text = world.read_text(encoding="utf-8")
    world.write_text(text + "\n# 手注：以下待整理\n", encoding="utf-8")
    store.upsert_world_entries([{"title": "势力", "category": "势力", "summary": "s"}])
    lines = world.read_text(encoding="utf-8").split("\n")
    h1 = next(i for i, ln in enumerate(lines) if ln.startswith("# 手注"))
    first_cat = next(i for i, ln in enumerate(lines) if ln.startswith("## "))
    assert h1 > first_cat          # 留在中部，未被搬到开头
