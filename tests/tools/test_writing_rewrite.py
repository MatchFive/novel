"""P51-1 write_plot rewrite 模式：已 done 章的正文返修通道（此前工具层零通道——
write_plot 只写非 done，edit_by_command 拒绝 chapters，返修环只能空转 finish）。

语义：args.rewrite=true → 章集 = 本情节 **status=done** 的章（seq_from/seq_to 夹取照旧）；
P50 线性锁豁免（重写不撕缺口——其余章正文都在）；卡闸/范围闸/超顶门照旧；
重写前原稿备份 .harness/rewrite_backup/；重写走完整 逐拍→审核→修正→去味→记忆提取 链，
情节全 done 时 digest 增量维护照常触发。
"""
from test_writing import (
    Collector,
    beats,
    chapter,
    default_router,
    run_tool,
    write_chapters,
)
from test_writing import make_llm as make_llm_fixture
from test_writing import store as store_fixture

make_llm = make_llm_fixture
store = store_fixture

OLD_BODY = "旧稿：核过，落印，照底稿誊。" * 30


def _done_chapter(seq, title, beat_events, body=OLD_BODY, plot_id="1-1"):
    """直接造一章 status=done 的既有成稿（不走写作链，省 LLM）。"""
    doc = chapter(seq, title, beats(*beat_events), plot_id=plot_id)
    doc.meta["status"] = "done"
    doc.body = body
    return doc


async def test_rewrite_regenerates_done_chapter(store, make_llm):
    """rewrite=true + seq 夹取 → 指定 done 章重新生成：正文换新、status 仍 done、
    邻章原样不动；头行报「重写完成」；原稿备份落 .harness/rewrite_backup/。"""
    write_chapters(store, [
        _done_chapter(1, "题一", ("一之起", "一之承")),
        _done_chapter(2, "题二", ("二之起", "二之承")),
    ])
    llm, _ = make_llm(default_router)
    result = await run_tool(store, llm, Collector(),
                            {"plot_id": "1-1", "seq_from": 1, "seq_to": 1, "rewrite": True})
    one, two = store.read_chapter(1), store.read_chapter(2)
    assert one.meta["status"] == "done"
    assert one.body.strip() and OLD_BODY not in one.body        # 正文已重新生成
    assert two.body == OLD_BODY                                  # 邻章原样
    assert "重写完成" in result.text.splitlines()[0]
    backups = list((store.root / ".harness" / "rewrite_backup").glob("ch0001-*.md"))
    assert len(backups) == 1 and OLD_BODY in backups[0].read_text(encoding="utf-8")


async def test_rewrite_ignores_pending_and_skips_linear_lock(store, make_llm):
    """rewrite 章集只含 done 章：未写章不动；P50 线性锁豁免——ch1 未写不妨碍重写 ch2
    （非 rewrite 模式下「先写第1章」的锁不得误伤返修）。"""
    write_chapters(store, [
        chapter(1, "题一", beats("一之起", "一之承")),          # planned
        _done_chapter(2, "题二", ("二之起", "二之承")),
    ])
    llm, _ = make_llm(default_router)
    result = await run_tool(store, llm, Collector(), {"plot_id": "1-1", "rewrite": True})
    assert not result.text.startswith("NOPROGRESS")
    one, two = store.read_chapter(1), store.read_chapter(2)
    assert one.meta["status"] == "planned" and one.body == ""   # 未写章不动
    assert two.meta["status"] == "done" and OLD_BODY not in two.body


async def test_rewrite_without_done_chapters_fails_loud(store, make_llm):
    """范围内无 done 章 → 失败（无产出）如实报「没有可重写的章节」，零 LLM。"""
    write_chapters(store, [chapter(1, "题一", beats("一之起", "一之承"))])
    llm, calls = make_llm(default_router)
    result = await run_tool(store, llm, Collector(), {"plot_id": "1-1", "rewrite": True})
    assert result.text.startswith("write_plot 失败（无产出）")
    assert "没有可重写的章节" in result.text
    assert not any(b.get("stream") for b in calls)


async def test_default_mode_still_refuses_done_chapters(store, make_llm):
    """不带 rewrite 的旧行为不变：全 done 情节 → 「没有待写章节」（幂等不重演）。"""
    write_chapters(store, [_done_chapter(1, "题一", ("一之起", "一之承"))])
    llm, _ = make_llm(default_router)
    result = await run_tool(store, llm, Collector(), {"plot_id": "1-1"})
    assert "没有待写章节" in result.text
    assert store.read_chapter(1).body == OLD_BODY
