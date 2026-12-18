"""P62-P0 去 AI 味链路工程化改造测试（Spot-Fix 2.0 + 确定性护栏 + 跨模型双盲裁判）。"""
import pytest

from harness.prompts.loader import PromptLoader
from harness.writing.context import build_deaify_edits_vars
from harness.writing.pure import WRITING_PROVIDER_TASKS, WRITING_ROUTING


@pytest.fixture()
def loader(tmp_path):
    home = tmp_path / "home"
    (home / ".harness" / "prompts").mkdir(parents=True)
    return PromptLoader(home_dir=home)


def test_prompts_emotion_debias_and_structure_audit(loader):
    """D3/D1：味检允许直接命名情绪、区分表层/结构问题并输出好句白名单；编辑模板升级区间协议。"""
    scan = loader.get("task.draft_flavor_scan")
    assert "允许直接命名情绪" in scan
    assert "连续两个" in scan
    assert "preserve_quotes" in scan
    assert "kind" in scan
    assert "⑦" in scan
    assert "你是 AI 腔侦察员" in scan

    dea = loader.get("task.draft_deaify")
    assert "身体反应" not in dea.split("③")[1].split("④")[0] or "允许直接命名情绪" in dea

    edits = loader.get("task.draft_deaify_edits")
    for kw in ("<<<EDIT_1>>>", "<<<END_1>>>", "{{marked_text}}", "{{instruction}}",
               "-12%", "+8%", "允许直接命名情绪"):
        assert kw in edits, f"draft_deaify_edits 缺少 {kw}"


def test_deslop_judge_routed_off_writing_provider():
    """D2：裁判有独立路由，但绝不走 writing_provider（避免写作模型自评）。"""
    assert WRITING_ROUTING.get("task.deslop_judge") == ("standard", 0.1, 4096)
    assert "task.deslop_judge" not in WRITING_PROVIDER_TASKS


def test_build_deaify_edits_vars_defaults():
    """旧两参调用兼容；显式传入 marked_text / instruction 时原样透传。"""
    legacy = build_deaify_edits_vars("brief")
    assert legacy["targets"] == "brief"
    assert legacy["marked_text"] == ""
    assert legacy["instruction"].strip()  # 空指令回退为默认表层定点指令
    explicit = build_deaify_edits_vars(
        "brief", marked_text="前<<<EDIT_1>>>后<<<END_1>>>", instruction="只改结构")
    assert explicit["marked_text"] == "前<<<EDIT_1>>>后<<<END_1>>>"
    assert explicit["instruction"] == "只改结构"


# ------------------------------------------------------------------ Task 2: 确定性护栏原语

from harness.projects import create_project
from harness.store.project import ProjectStore
from harness.writing import deslop


def test_expand_and_merge_spans():
    text = "他停下脚步。风从北边吹来，吹动了衣角。他没有回头，继续往前走。"
    start = text.index("风从北边")
    s, e = deslop.expand_to_sentences(text, start, start + 4)
    assert text[s:e] == "风从北边吹来，吹动了衣角。"
    merged = deslop.merge_spans([(0, 6), (7, 12), (30, 40)], gap=10)
    assert merged == [(0, 12), (30, 40)]
    assert deslop.merge_spans([(0, 5), (10, 15), (30, 35)], gap=40, max_spans=1) == [(0, 35)]


def test_render_marked_text():
    out = deslop.render_marked_text("aaa\nbbb\nccc", [(4, 7)])
    assert out == "aaa\n<<<EDIT_1>>>\nbbb\n<<<END_1>>>\nccc"


def test_splice_marked_edits_delete_and_seam():
    text = "第一句留着。第二句全是废话。第三句留在原地不动。"
    a, b = text.index("第二句"), text.index("第三句")
    new_text, reason = deslop.splice_marked_edits(text, [(a, b)], {1: ""})
    assert reason is None
    assert new_text == "第一句留着。第三句留在原地不动。"
    # 接缝复读：replacement 尾部与区间外下一句重复 ≥8 字 → 拒收
    bad, reason = deslop.splice_marked_edits(
        text, [(a, b)], {1: "第二句改写了。第三句留在原地不动。"})
    assert bad is None and reason


def test_splice_marked_edits_rejects_quote_defect():
    text = "他说：“你来了。”然后坐下。"
    a, b = text.index("“你来了。"), text.index("然后")
    bad, reason = deslop.splice_marked_edits(text, [(a, b)], {1: "“你来了。"})
    assert bad is None and reason
    doubled, reason = deslop.splice_marked_edits(
        "他说：“你来了。”", [(3, 8)], {1: "““你来了。”"})
    assert doubled is None and reason


def test_splice_marked_edits_shared_budget():
    orig = ("他慢慢地走进了那间昏暗的屋子里面，看着桌上那盏还在微微摇晃的煤油灯，"
            "以及桌角摊开的那本厚厚旧账簿，心里默默盘算着这个月的开销、欠下的外债与来年的收成，"
            "指尖在粗糙的纸页上停了很久。")
    text = f"前奏。{orig}尾声。"
    a = text.index(orig)
    spans = [(a, a + len(orig))]
    too_long, reason = deslop.splice_marked_edits(text, spans, {1: orig + "他又站了一会儿。"})
    assert too_long is None and reason
    ok, reason = deslop.splice_marked_edits(text, spans, {1: orig[:80]})
    assert reason is None and ok == f"前奏。{orig[:80]}尾声。"


def test_splice_marked_edits_small_span_absolute_budget():
    text = "他抿了抿唇。然后走了。"
    new_text, reason = deslop.splice_marked_edits(
        text, [(0, 6)], {1: "他站在那里，半天没说出话来。"})
    assert reason is None and new_text.startswith("他站在那里")


VARIED = (
    "他推开门。屋里很暗，只有窗台上那盏煤油灯还亮着，火苗被门缝里钻进来的风吹得东倒西歪。"
    "桌上摊着一本账，墨迹未干。他伸手想合上，指尖刚碰到纸边，里屋忽然传来一声极轻极轻的响动。"
)
FLAT = (
    "他推开门进屋。屋里光线很暗。窗台亮着煤油灯。火苗被风吹歪了。"
    "桌上摊着旧账。墨迹还没干透。他伸手去合账。里屋传来轻响。"
)


def test_sentence_length_cv_and_flattening():
    cv = deslop.sentence_length_cv(VARIED)
    assert cv is not None and cv >= 0.35
    assert deslop.is_flattened(VARIED, FLAT) is True
    assert deslop.is_flattened(FLAT, FLAT[:20]) is False


def test_is_flattened_short_sample_ignored():
    assert deslop.sentence_length_cv("只有两句。第二句也短。") is None
    assert deslop.is_flattened("只有两句。第二句也短。", "变成一句。") is False


def test_lost_anchors_chinese_and_arabic_numbers():
    orig = "他欠了东家三万两银子，第七年才凑齐，外加十二石糙米。"
    new = "他欠了东家银子，后来才凑齐，外加些糙米。"
    lost = deslop.lost_anchors(orig, new)
    assert "30000两" in lost and "7年" in lost and "12石" in lost
    assert deslop.lost_anchors("他三天后回来", "他3天后回来") == set()


def test_extract_fact_anchors_includes_cast_aliases(tmp_path):
    info = create_project(tmp_path, "锚点书")
    store = ProjectStore(info.path)
    store.upsert_character({"name": "陆沉舟", "role_type": "protagonist",
                            "aliases": ["陆郎", "沉舟兄"]})
    orig = "陆郎站在门口，沉舟兄没有回头。"
    anchors = deslop.extract_fact_anchors(orig, store)
    assert {"陆郎", "沉舟兄"} <= anchors
    assert "陆沉舟" not in anchors  # 未在正文出现的角色名不计入本章锚点
    assert "陆郎" in deslop.lost_anchors(orig, "他站在门口，沉舟兄没有回头。", store)


def test_check_length_band():
    assert deslop.check_length_band(1000, 879) is False
    assert deslop.check_length_band(1000, 880) is True
    assert deslop.check_length_band(1000, 1150) is True
    assert deslop.check_length_band(1000, 1151) is False
    assert deslop.check_length_band(1000, 1150, max_words=1100) is False


# ------------------------------------------------------------------ Task 3: 跨模型双盲裁判

import json
import re
from pathlib import Path
from unittest.mock import AsyncMock

import httpx

from harness.config import ProviderConfig, Settings
from harness.llm.client import OpenAICompatClient
from harness.world_variation import pick_judge_config
from harness.writing.context import build_deslop_judge_vars


def _judge_settings(*, with_second: bool = True) -> Settings:
    providers = {"deepseek": ProviderConfig(
        base_url="https://api.deepseek.test", api_key="k",
        lite="ds-lite", standard="ds-flash", pro="ds-pro")}
    if with_second:
        providers["minimax"] = ProviderConfig(
            base_url="https://api.minimax.test", api_key="k",
            lite="mm-lite", standard="mm-std", pro="mm-pro")
    return Settings(
        library_root=Path("x"), providers=providers,
        default_provider="minimax" if with_second else "deepseek",
        writing_provider="deepseek", default_tier="standard", web_verify=True,
    )


def _fake_judge_client(calls: list, decide):
    """构造走 MockTransport 的裁判 client；decide(seg1, seg2, call_no) -> dict。"""
    def handler(req):
        body = json.loads(req.content)
        calls.append(body)
        prompt = body["messages"][-1]["content"]
        m = re.search(r"【片段一】\s*(.*?)\s*【片段二】\s*(.*?)\s*【评判三问", prompt, re.DOTALL)
        assert m is not None, prompt
        verdict = decide(m.group(1), m.group(2), len(calls))
        return httpx.Response(200, json={
            "choices": [{"message": {"content": json.dumps(verdict, ensure_ascii=False)},
                         "finish_reason": "stop"}],
        })
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler),
                             base_url="https://api.minimax.test")
    return OpenAICompatClient(
        ProviderConfig(base_url="https://api.minimax.test", api_key="k",
                       lite="mm-lite", standard="mm-std", pro="mm-pro"),
        http_client=http)


def test_pick_judge_config_excludes_writing_provider():
    settings = _judge_settings()
    cfg = pick_judge_config(settings, exclude=settings.writing_provider)
    assert cfg is not None and cfg.standard == "mm-std"
    # 默认不传 exclude 保持原行为：排除 default_provider（minimax）→ 选中 deepseek
    assert pick_judge_config(settings).standard == "ds-flash"
    assert pick_judge_config(_judge_settings(with_second=False), exclude="deepseek") is None


def test_build_deslop_judge_vars():
    out = build_deslop_judge_vars(text_a="甲", text_b="乙", cast_cards="卡")
    assert out == {"cast_cards": "卡", "text_a": "甲", "text_b": "乙"}


async def test_judge_deslop_candidate_no_other_provider(tmp_path):
    home = tmp_path / "home"
    (home / ".harness" / "prompts").mkdir(parents=True)
    ok = await deslop.judge_deslop_candidate(
        settings=_judge_settings(with_second=False), prompts=PromptLoader(home_dir=home),
        orig_text="他推开门。", cand_text="他伸手推开了门。")
    assert ok is False


async def test_judge_deslop_candidate_accepts_and_swaps_on_large(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".harness" / "prompts").mkdir(parents=True)
    calls = []
    orig, cand = "他推开门，看见桌上放着一封信。", "他推开门，桌上躺着一封信。"
    monkeypatch.setattr(deslop, "OpenAICompatClient",
                        lambda cfg, **kw: _fake_judge_client(
                            calls, lambda a, b, n: {"winner": "A" if a == cand else "B",
                                                    "fact_drift": [], "reason": "ok"}))
    ok = await deslop.judge_deslop_candidate(
        settings=_judge_settings(), prompts=PromptLoader(home_dir=home),
        orig_text=orig, cand_text=cand, large_edit=True)
    assert ok is True
    assert len(calls) == 2
    models = {c["model"] for c in calls}
    assert models == {"mm-pro"}  # 用评审 provider 的 pro 档，绝不用写作模型自评
    # 两次调用候选分别处于片段一与片段二
    seg1s = [re.search(r"【片段一】\s*(.*?)\s*【片段二】", c["messages"][-1]["content"], re.DOTALL).group(1)
             for c in calls]
    assert set(seg1s) == {orig, cand}


async def test_judge_deslop_candidate_tie_and_flip_rejected(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".harness" / "prompts").mkdir(parents=True)
    orig, cand = "他推开门，看见桌上放着一封信。", "他推开门，桌上躺着一封信。"
    for verdict in ({"winner": "tie", "fact_drift": [], "reason": "tie"},
                    {"winner": "A", "fact_drift": ["新增了银子"], "reason": "drift"}):
        monkeypatch.setattr(deslop, "OpenAICompatClient",
                            lambda cfg, _v=verdict, **kw: _fake_judge_client([], lambda a, b, n: _v))
        assert await deslop.judge_deslop_candidate(
            settings=_judge_settings(), prompts=PromptLoader(home_dir=home),
            orig_text=orig, cand_text=cand) is False

    # 大段改写：第一轮选改稿、交换后第二轮翻转 → 拒收
    def flip(a, b, n):
        return {"winner": "A" if (a == cand) == (n == 1) else "B", "fact_drift": []}
    monkeypatch.setattr(deslop, "OpenAICompatClient",
                        lambda cfg, **kw: _fake_judge_client([], flip))
    assert await deslop.judge_deslop_candidate(
        settings=_judge_settings(), prompts=PromptLoader(home_dir=home),
        orig_text=orig, cand_text=cand, large_edit=True) is False


# ------------------------------------------------------------------ Task 4: 主流程重构与接线

from tools.test_base import _sse_body

from harness.store.project import ChapterDoc
from harness.writing import revise as revise_mod
from harness.writing.flavor import FlavorHit, detect


def _chapter_doc(body: str) -> ChapterDoc:
    return ChapterDoc(seq=1, meta={"seq": 1, "title": "题", "status": "done"}, body=body)


async def test_deaify_spotfix_rejects_lost_anchor_and_flattening(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".harness" / "prompts").mkdir(parents=True)
    info = create_project(tmp_path, "去味书")
    store = ProjectStore(info.path)
    body = ("他欠了东家三万两银子，第七年才凑齐。"
            "他慢慢地推开那扇沉重的木门，屋子里弥漫着一股陈年旧纸和潮湿泥土混合的气味。"
            "桌上那盏煤油灯的火苗被门缝里钻进来的风吹得东倒西歪，墙上的影子也跟着晃动起来。"
            "他伸手护住火苗，指尖冰凉。")
    rep = detect(body)
    assert not rep.serious

    # 候选 1：删掉「三万两」「第七年」→ 事实锚点丢失，拒收
    async def run_once(repl: str):
        def handler(req):
            payload = {"choices": [{"message": {"content": json.dumps(
                {"edits": [{"index": 1, "replacement": repl}]}, ensure_ascii=False)},
                "finish_reason": "stop"}]}
            return httpx.Response(200, json=payload)
        client = OpenAICompatClient(
            ProviderConfig(base_url="https://api.test", api_key="k", lite="m", standard="m", pro="m"),
            http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        doc = _chapter_doc(body)
        changed = await revise_mod.deaify_if_needed(
            store=store, llm=client, prompts=PromptLoader(home_dir=home),
            emit=lambda k, p: None, doc=doc, report=rep,
            flavor_quotes=["他欠了东家三万两银子，第七年才凑齐。"])
        await client.aclose()
        return changed, doc.body

    changed, out = await run_once("他欠了东家一笔钱，后来才凑齐。")
    assert changed is False and out == body

    # 候选 2：保留事实锚点但整段磨成均匀短句 → CV 扁平化拒收
    flat_repl = ("他欠东家三万两。第七年才凑齐。他推开木门。屋里气味很杂。有旧纸味。也有泥土味。"
                 "桌上煤油灯亮着。火苗被风吹歪。墙上影子晃动。他伸手护住火。指尖有点凉。")
    changed, out = await run_once(flat_repl)
    assert changed is False and out == body


async def test_deaify_structural_quote_uses_paragraph_span_and_judge(tmp_path, monkeypatch):
    home = tmp_path / "home"
    (home / ".harness" / "prompts").mkdir(parents=True)
    info = create_project(tmp_path, "结构书")
    store = ProjectStore(info.path)
    p1 = "他沿着山道走了半个时辰，鞋底磨得发疼，也没看见村口的灯笼。"
    p2 = "他终于明白，人这一生总要为自己活一次。"
    body = f"{p1}\n\n{p2}"
    calls = []

    def handler(req):
        body_json = json.loads(req.content)
        prompt = body_json["messages"][-1]["content"]
        calls.append(prompt)
        assert "<<<EDIT_1>>>" in prompt
        marked = prompt.split("<<<EDIT_1>>>")[1].split("<<<END_1>>>")[0]
        assert "他终于明白" in marked and "他沿着山道" not in marked
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(
            {"edits": [{"index": 1, "replacement": "他抬头看了一眼天色，把领口紧了紧，继续往前走。"}]},
            ensure_ascii=False)}, "finish_reason": "stop"}]})

    judge = AsyncMock(return_value=True)
    monkeypatch.setattr(revise_mod, "judge_deslop_candidate", judge)
    client = OpenAICompatClient(
        ProviderConfig(base_url="https://api.test", api_key="k", lite="m", standard="m", pro="m"),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    doc = _chapter_doc(body)
    changed = await revise_mod.deaify_if_needed(
        store=store, llm=client, prompts=PromptLoader(home_dir=home),
        emit=lambda k, p: None, doc=doc, report=detect(body),
        structural_quotes=[p2], settings=_judge_settings())
    await client.aclose()
    assert changed is True and p2 not in doc.body and p1 in doc.body
    judge.assert_awaited_once()
    assert judge.await_args.kwargs["large_edit"] is True


async def test_deaify_skips_judge_when_no_changes_or_clean(tmp_path, monkeypatch):
    info = create_project(tmp_path, "干净书")
    store = ProjectStore(info.path)
    body = "他推开门，屋里亮着灯。"
    judge = AsyncMock(return_value=True)
    monkeypatch.setattr(revise_mod, "judge_deslop_candidate", judge)

    def boom(req):  # pragma: no cover
        raise AssertionError("干净正文不应发起 LLM 调用")
    client = OpenAICompatClient(
        ProviderConfig(base_url="https://api.test", api_key="k", lite="m", standard="m", pro="m"),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(boom)))
    changed = await revise_mod.deaify_if_needed(
        store=store, llm=client, prompts=PromptLoader(home_dir=store.root),
        emit=lambda k, p: None, doc=_chapter_doc(body), report=detect(body),
        settings=_judge_settings())
    await client.aclose()
    assert changed is False
    judge.assert_not_called()


async def test_write_plot_routes_structure_kind_to_structural_quotes(tmp_path, monkeypatch):
    """⑥ 前置味检返回 kind='structure' 时，write_plot 分流到 structural_quotes 并透传 settings。"""
    from harness.tools.writing import write_plot

    info = create_project(tmp_path, "分流书")
    store = ProjectStore(info.path)
    store.upsert_arcs([{"vol": 1, "title": "卷甲", "goal": "g", "summary": "s",
                        "conflict": "c", "resolution": "r"}])
    store.upsert_plots(1, [{"seq": 1, "title": "开端", "summary": "概要一", "conflict": "冲突一",
                            "resolution": "收束一", "status": "planned"}])
    beats = [{"pov": "甲", "location": "山道", "event": "夜行", "weight": 1}]
    store.write_chapter(ChapterDoc(seq=1, meta={
        "seq": 1, "title": "题一", "objective": "目标", "status": "planned",
        "beats": beats, "covers": "覆盖", "time_span": "夜",
        "start_at": "山道｜夜", "end_at": "山道｜夜", "plot_id": "1-1",
        "target_words": 3000}, body=""))
    struct_quote = "第2段他终于明白，人这一生总要为自己活一次。"
    clean_body = ("第1段他沿着山道继续往前走，天色一点点暗下来，远处有鸟叫。"
                  "第2段他终于明白，人这一生总要为自己活一次。")

    def handler(req):
        b = json.loads(req.content)
        prompt = b["messages"][-1]["content"]
        if b.get("stream"):
            return httpx.Response(200, content=_sse_body(clean_body),
                                  headers={"Content-Type": "text/event-stream"})
        if "【资源目录（可挑选的内容）】" in prompt:
            out = {"world_titles": [], "character_names": [], "keywords": [], "need_web": []}
        elif "【待审正文】" in prompt:
            out = {"pass": True, "issues": []}
        elif "你是 AI 腔侦察员" in prompt:
            out = {"issues": [{"quote": struct_quote, "reason": "章末顿悟", "kind": "structure"}],
                   "preserve_quotes": ["第1段他沿着山道继续往前走，天色一点点暗下来，远处有鸟叫。"]}
        elif "你是小说记忆整理员" in prompt:
            out = {"chapter_summary": "", "state_updates": [], "new_promises": [],
                   "resolved_promises": [], "knowledge_updates": [], "character_deltas": []}
        else:  # pragma: no cover
            raise AssertionError(f"路由不到：{prompt[:80]}")
        return httpx.Response(200, json={"choices": [{"message": {
            "content": json.dumps(out, ensure_ascii=False)}, "finish_reason": "stop"}]})

    client = OpenAICompatClient(
        ProviderConfig(base_url="https://api.test", api_key="k", lite="m", standard="m", pro="m"),
        http_client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    captured = {}

    async def fake_deaify(**kwargs):
        captured.update(kwargs)
        return False
    monkeypatch.setattr(revise_mod, "deaify_if_needed", fake_deaify)
    events = []
    settings = _judge_settings()
    await write_plot(store, client, PromptLoader(home_dir=store.root), settings,
                     lambda k, p: events.append((k, p)), {"plot_id": "1-1"})
    await client.aclose()
    assert captured["structural_quotes"] == [struct_quote]
    assert struct_quote not in captured["flavor_quotes"]
    assert captured["preserve_quotes"] == ["第1段他沿着山道继续往前走，天色一点点暗下来，远处有鸟叫。"]
    assert captured["settings"].writing_provider == "deepseek"


def test_extract_fact_anchors_splits_scalar_aliases(tmp_path):
    """复审 Important #2：角色卡 aliases 写成标量「陆郎、沉舟兄」时也按分隔符拆开计入锚点。"""
    info = create_project(tmp_path, "别名书")
    store = ProjectStore(info.path)
    store.upsert_character({"name": "陆沉舟", "role_type": "protagonist",
                            "aliases": "陆郎、沉舟兄"})
    orig = "陆郎站在门口，沉舟兄没有回头。"
    anchors = deslop.extract_fact_anchors(orig, store)
    assert {"陆郎", "沉舟兄"} <= anchors
    assert "陆郎、沉舟兄" not in anchors


def test_surface_brief_numbers_match_edit_spans():
    """复审 Important #3：多个命中合并进同一 EDIT 区间时，清单编号仍与 EDIT_i 一一对应。"""
    text = ("他推开门，看见桌上放着一封信，心里先咯噔了一下。"
            + "窗外的雨声绵绵不绝，像是在替他叹气。" * 4
            + "他抿了抿唇，深吸一口气，缓缓走上前。")
    t1 = deslop.expand_to_sentences(text, 0, 5)
    t2 = deslop.expand_to_sentences(text, 8, 13)
    t3 = deslop.expand_to_sentences(text, len(text) - 18, len(text) - 5)
    spans = deslop.merge_spans([t1, t2, t3], gap=40, max_spans=8)
    assert len(spans) == 2  # 前两条命中合并为一个区间
    targets = [
        FlavorHit(rule="陈词", weight=1.0, quote=text[t1[0]:t1[1]], analysis="套路",
                  fix="换具体动作", score_only=False, start=t1[0], end=t1[1]),
        FlavorHit(rule="拟人", weight=1.0, quote=text[t2[0]:t2[1]], analysis="套路",
                  fix="删", score_only=False, start=t2[0], end=t2[1]),
        FlavorHit(rule="微表情", weight=1.0, quote=text[t3[0]:t3[1]], analysis="套路",
                  fix="换", score_only=False, start=t3[0], end=t3[1]),
    ]
    brief = revise_mod._span_brief(text, spans, targets)
    heads = [line for line in brief.splitlines() if line[:3] in ("1. ", "2. ", "3. ")]
    assert len(heads) == 2
    assert heads[0].startswith("1. ")
    lines = brief.splitlines()
    assert "陈词" in heads[0] and "拟人" in lines[lines.index(heads[0]) + 1]
    assert heads[1].startswith("2. ") and "微表情" in heads[1]


async def test_judge_client_registers_provider_routes(tmp_path, monkeypatch):
    """实测 Important #4：judge 自建 OpenAICompatClient 必须把评审 provider 模型注册进路由表，
    否则生产环境（无共享 http_client）_client_for 会因空路由表抛 LLMError。"""
    home = tmp_path / "home"
    (home / ".harness" / "prompts").mkdir(parents=True)
    captured = {}
    real_cls = OpenAICompatClient

    def spy_client(cfg, **kw):
        client = real_cls(cfg, **kw)
        captured["routes"] = set(client._routes)
        return client

    monkeypatch.setattr(deslop, "OpenAICompatClient", spy_client)
    await deslop.judge_deslop_candidate(
        settings=_judge_settings(), prompts=PromptLoader(home_dir=home),
        orig_text="他推开门，看见桌上放着一封信。", cand_text="他推开门，桌上躺着一封信。")
    assert {"mm-lite", "mm-std", "mm-pro"} <= captured["routes"]
