"""P50 线性写作锁（用户定死：章节创作必须按全书顺序，跳章/回补在工具层不可能）。

背景缺陷（ch22-50 马拉松实测）：write_plot(2-1) 只写了 ch31-33，agent 误调
write_plot(2-2) 无界写 ch37+ 跳过 ch34-36——工具层无任何拦截，回补撕断连续性、
记忆系统（prev_tail 衔接 / digest）跟着错位。本文件钉死四道口子：

A. 入口全局线性锁——待写集首章必须是全书最小未 done 章，否则 NOPROGRESS 报「先写第N章」；
B. 角色卡拦章截断停批——拦点之后一章都不写（覆盖 P3「部分被拦跳章续写」语义）；
D. 汇总头如实报「本情节尚余 X 章未写（第…章）」。
（C 超顶门停批 / E 无细纲停批 在 test_writing.py 原有用例上改钉。）
"""
from test_writing import (
    PLOT,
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

PLOT2 = dict(PLOT, seq=2, title="发展")


def _unit(n, characters):
    """一个剧情单元（与 test_writing_gate 同款形状）。"""
    return {"seq": n, "time": "清晨", "location": "山脚", "characters": characters,
            "event": f"事件{n}", "covers": f"覆盖{n}"}


def _gate_chapter(seq, title, beat_events, units):
    doc = chapter(seq, title, beats(*beat_events))
    doc.meta["units"] = units
    return doc


def _n_stream(calls):
    return sum(1 for b in calls if b.get("stream"))


# ---------------------------------------------------------------- A. 入口全局线性锁

async def test_out_of_order_plot_refused(store, make_llm):
    """写 1-2 而 1-1 的第1章还未写 → NOPROGRESS 报「先写第1章」，零 LLM、零写盘。"""
    store.upsert_plots(1, [dict(PLOT), PLOT2])
    write_chapters(store, [
        chapter(1, "题一", beats("一之起", "一之承"), plot_id="1-1"),
        chapter(2, "题二", beats("二之起", "二之承"), plot_id="1-2"),
    ])
    llm, calls = make_llm(default_router)
    result = await run_tool(store, llm, Collector(), {"plot_id": "1-2"})
    assert result.text.startswith("NOPROGRESS: write_plot 未执行")
    assert "顺序" in result.text
    assert "第1章" in result.text and "第2章" in result.text
    two = store.read_chapter(2)
    assert two.meta["status"] == "planned" and two.body == ""
    assert _n_stream(calls) == 0                              # 零 LLM 消耗


async def test_seq_from_cannot_skip_ahead(store, make_llm):
    """同情节内 seq_from 越过未写首章 → 同样被线性锁拦下（马拉松跳章正是这条路径）。"""
    write_chapters(store, [
        chapter(1, "题一", beats("一之起", "一之承")),
        chapter(2, "题二", beats("二之起", "二之承")),
    ])
    llm, calls = make_llm(default_router)
    result = await run_tool(store, llm, Collector(), {"plot_id": "1-1", "seq_from": 2})
    assert result.text.startswith("NOPROGRESS: write_plot 未执行")
    assert "第1章" in result.text
    assert store.read_chapter(2).meta["status"] == "planned"
    assert _n_stream(calls) == 0


async def test_done_predecessors_do_not_trip_lock(store, make_llm):
    """已 done 的前章不构成拦阻：ch1 done 后写 ch2 照常放行。"""
    write_chapters(store, [
        chapter(1, "题一", beats("一之起", "一之承")),
        chapter(2, "题二", beats("二之起", "二之承")),
    ])
    llm, _ = make_llm(default_router)
    r1 = await run_tool(store, llm, Collector(), {"plot_id": "1-1", "seq_to": 1})
    assert store.read_chapter(1).meta["status"] == "done"
    r2 = await run_tool(store, llm, Collector(), {"plot_id": "1-1"})
    assert not r2.text.startswith("NOPROGRESS")
    assert store.read_chapter(2).meta["status"] == "done"


# ---------------------------------------------------------------- B. 角色卡拦章截断停批

async def test_gate_block_at_batch_head_writes_nothing(store, make_llm):
    """批首章被拦（苏晚无卡）→ 整批停写：后续干净章也不写（旧语义会跳过去写它）。"""
    ch1_units = [_unit(i, ["苏晚"] if i <= 3 else []) for i in range(1, 21)]
    ch2_units = [_unit(20 + i, []) for i in range(1, 31)]
    write_chapters(store, [
        _gate_chapter(1, "山门", ("一之起", "一之承"), ch1_units),
        _gate_chapter(2, "雪落", ("二之起", "二之承"), ch2_units),
    ])
    llm, calls = make_llm(default_router)
    result = await run_tool(store, llm, Collector(), {"plot_id": "1-1"})
    assert result.text.startswith("NOPROGRESS: write_plot 未执行")
    assert "待卡" in result.text
    for seq in (1, 2):
        doc = store.read_chapter(seq)
        assert doc.meta["status"] == "planned" and doc.body == ""
    assert _n_stream(calls) == 0


async def test_gate_block_mid_batch_truncates_tail(store, make_llm):
    """批中拦（第2章苏晚无卡）→ 只写拦点前的第1章；第3章（干净）也不写——线性停批。"""
    ch1_units = [_unit(i, []) for i in range(1, 11)]
    ch2_units = [_unit(10 + i, ["苏晚"] if i <= 3 else []) for i in range(1, 31)]
    ch3_units = [_unit(40 + i, []) for i in range(1, 11)]
    write_chapters(store, [
        _gate_chapter(1, "山门", ("一之起", "一之承"), ch1_units),
        _gate_chapter(2, "雪落", ("二之起", "二之承"), ch2_units),
        _gate_chapter(3, "夜话", ("三之起", "三之承"), ch3_units),
    ])
    llm, _ = make_llm(default_router)
    result = await run_tool(store, llm, Collector(), {"plot_id": "1-1"})
    assert store.read_chapter(1).meta["status"] == "done"
    two, three = store.read_chapter(2), store.read_chapter(3)
    assert two.meta["status"] == "planned" and two.body == ""
    assert three.meta["status"] == "planned" and three.body == ""   # 旧语义会写它
    assert "待卡" in result.text


# ---------------------------------------------------------------- D. 汇总头如实报剩余

async def test_head_reports_remaining_chapters(store, make_llm):
    """部分写（seq_to 夹取）→ 汇总头如实报「本情节尚余 X 章未写」；写尽则无此尾注。"""
    write_chapters(store, [
        chapter(1, "题一", beats("一之起", "一之承")),
        chapter(2, "题二", beats("二之起", "二之承")),
    ])
    llm, _ = make_llm(default_router)
    result = await run_tool(store, llm, Collector(), {"plot_id": "1-1", "seq_to": 1})
    assert store.read_chapter(1).meta["status"] == "done"
    assert store.read_chapter(2).meta["status"] == "planned"
    head = result.text.splitlines()[0]
    assert "尚余 1 章未写" in head and "第2章" in head
    r2 = await run_tool(store, llm, Collector(), {"plot_id": "1-1"})
    assert store.read_chapter(2).meta["status"] == "done"
    assert "尚余" not in r2.text.splitlines()[0]
