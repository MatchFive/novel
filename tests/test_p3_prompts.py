"""P3 写作链七个提示词种子契约测试。

1. PromptLoader 七 key 可取（builtin 兜底，home 指向空目录防真实用户目录覆盖）。
2. 七模板 {{var}} 集合与组装契约逐一相等（Task 5 渲染层消费，防拼写漂移；
   注释头里也只许出现契约变量）。
3. WRITING_ROUTING 七键值逐一钉死（路由表为共享生长表，P4 新增键由
   test_p4_prompts.py 钉值；不做全集相等）。
4. 路由注释头逐字（文件第一行，附录 B.4/B.7 惯例同 P2）。
"""
import re

import pytest

from harness.prompts.loader import PromptLoader
from harness.writing.pure import WRITING_ROUTING

PROMPT_KEYS = (
    "task.context_select",
    "task.draft_continue",
    "task.draft_review",
    "task.draft_revise",
    "task.draft_rewrite_beat",
    "task.draft_deaify",
    "task.draft_deaify_edits",
    "task.deslop_judge",
)

# Task 5 组装契约（brief「变量契约」节，与 prompts.json 实际 {{}} 集合逐一相等）
VAR_CONTRACT = {
    "task.context_select": {"objective", "beats", "target_beat", "catalog"},
    "task.draft_continue": {
        "style_guide", "generation_profile", "arc_outline", "chapter_objective",
        "pov_character", "remaining_beats", "retrieved_entries", "cast_cards",
        "pov_memories", "knowledge_state", "related_events", "open_promises",
        "rolling_summary", "recent_draft", "target_beat", "chapter_seq",
    },
    "task.draft_review": {
        "chapter_seq", "world_entries", "pov_memories", "knowledge_state",
        "cast_cards", "outline", "draft", "intent",
    },
    "task.draft_revise": {
        "issues", "flavor_hits", "outline", "world_entries", "cast_cards",
        "pov_memories", "knowledge_state", "draft",
    },
    "task.draft_rewrite_beat": {"outline", "prev_text", "beat_text", "next_text", "issues"},
    "task.draft_deaify": {"style_guide", "style_sample", "flavor_hits", "draft"},
    "task.draft_deaify_edits": {"style_guide", "style_sample", "targets", "marked_text", "instruction"},
    "task.deslop_judge": {"cast_cards", "text_a", "text_b"},
}

# 路由表钉死（brief 表；key → (tier 属性名, temperature, max_tokens)）
EXPECTED_ROUTING = {
    "task.context_select": ("lite", 0.2, 8192),
    "task.draft_continue": ("standard", 0.9, 8192),
    "task.draft_review": ("standard", 0.2, 8192),
    "task.draft_revise": ("standard", 0.7, 8192),
    "task.draft_rewrite_beat": ("standard", 0.6, 4096),
    "task.draft_deaify": ("standard", 0.5, 8192),
    "task.draft_deaify_edits": ("standard", 0.3, 4096),
    "task.deslop_judge": ("standard", 0.1, 4096),
}

# 路由注释头（文件第一行逐字，惯例同 P2 task.plot_units.md）
ROUTING_HEADER = {
    "task.context_select": "<!-- tier: lite | temperature: 0.2 | max_tokens: 8192 -->",
    "task.draft_continue": "<!-- tier: standard | temperature: 0.9 | max_tokens: 8192 -->",
    "task.draft_review": "<!-- tier: standard | temperature: 0.2 | max_tokens: 8192 -->",
    "task.draft_revise": "<!-- tier: standard | temperature: 0.7 | max_tokens: 8192 -->",
    "task.draft_rewrite_beat": "<!-- tier: standard | temperature: 0.6 | max_tokens: 4096 -->",
    "task.draft_deaify": "<!-- tier: standard | temperature: 0.5 | max_tokens: 8192 -->",
    "task.draft_deaify_edits": "<!-- tier: standard | temperature: 0.3 | max_tokens: 4096 -->",
    "task.deslop_judge": "<!-- tier: standard | temperature: 0.1 | max_tokens: 4096 -->",
}

_VAR_RE = re.compile(r"\{\{(\w+)\}\}")


@pytest.fixture()
def loader(tmp_path):
    home = tmp_path / "home"
    (home / ".harness" / "prompts").mkdir(parents=True)
    return PromptLoader(home_dir=home)


@pytest.mark.parametrize("key", PROMPT_KEYS)
def test_builtin_seed_loadable(loader, key):
    assert loader.get(key).strip()


@pytest.mark.parametrize("key", PROMPT_KEYS)
def test_var_set_matches_contract(loader, key):
    found = set(_VAR_RE.findall(loader.get(key)))
    assert found == VAR_CONTRACT[key], (
        f"{key} 变量漂移：多出 {sorted(found - VAR_CONTRACT[key])}，"
        f"缺失 {sorted(VAR_CONTRACT[key] - found)}"
    )


def test_writing_routing_pinned():
    """P3 七键逐值钉死。路由表是共享生长表（P4 起新增记忆键），故只钉本契约键集、
    不做全集相等——新增键由 tests/test_p4_prompts.py 各自钉值。"""
    for key, expected in EXPECTED_ROUTING.items():
        assert WRITING_ROUTING.get(key) == expected, \
            f"{key} 路由漂移：{WRITING_ROUTING.get(key)}"


@pytest.mark.parametrize("key", PROMPT_KEYS)
def test_routing_header_verbatim(loader, key):
    first_line = loader.get(key).splitlines()[0]
    assert first_line == ROUTING_HEADER[key]


def test_draft_continue_p57_human_voice_sections(loader):
    """P57：draft_continue 固化幽默战术 + 用词规范两节（F3 实验配方）。"""
    text = loader.get("task.draft_continue")
    assert "【幽默战术" in text
    assert "【用词规范" in text
    # 用词规范必须点名禁用的文艺缩略名词（旧痕/痕迹/眸光/气息），且不得给同义词替换表
    for banned in ("旧痕", "痕迹", "眸光", "气息"):
        assert banned in text
    assert "同义词替换" in text
    assert "一律换成大白话" not in text


def test_p58_anti_repetition_and_meme_prompts(loader):
    """P58（-4 第 1 章外部审核 + 开源调研）：续写/去味/审核三端固化信息去重、
    现代梗不解释、高压真实失措与工程词残留禁令。"""
    cont = loader.get("task.draft_continue")
    for kw in ("同一信息只说一次", "禁止换角度复述", "不解释笑点", "生理失措"):
        assert kw in cont, f"draft_continue 缺少 {kw}"
    dea = loader.get("task.draft_deaify")
    for kw in ("保留首次出现", "工程词", "**"):
        assert kw in dea, f"draft_deaify 缺少 {kw}"
    rev = loader.get("task.draft_review")
    for kw in ("跨段复读", "解释机件", "工程词泄漏"):
        assert kw in rev, f"draft_review 缺少 {kw}"


def test_draft_continue_scene_dialogue_no_forced_simile_quota(loader):
    """P61：取消「每拍 1~2 处比喻」硬指标（逼出硬凑比喻），补场景化对白与反捧场王纪律。"""
    text = loader.get("task.draft_continue")
    assert "每拍 1~2 处" not in text
    assert "硬凑比喻" in text
    assert "捧场王" in text


def test_p62_micro_syntactic_ai_flavor_rules(loader):
    """P62：句法级 AI 腔（装冷酷单发短句／机械三连清单／总起复述／战术解说）进写作与审查四端。"""
    for key in ("task.draft_continue", "task.draft_review",
                "task.draft_deaify", "task.draft_flavor_scan"):
        text = loader.get(key)
        for kw in ("装冷酷短句", "三连清单", "总起复述", "战术解说"):
            assert kw in text, f"{key} 缺少句法级 AI 腔判据：{kw}"


def test_p62b_template_scene_opening_rules(loader):
    """P62b（用户指出第 1 章前三段 AI 味）：模板化场景开场——无主体感官拼盘／静态道具逐一盘点／穿越验身模板——进四端。"""
    for key in ("task.draft_continue", "task.draft_review",
                "task.draft_deaify", "task.draft_flavor_scan"):
        text = loader.get(key)
        assert "模板化场景开场" in text, f"{key} 缺少模板化场景开场判据"


def test_b26_flavor_scan_comma_parallel_example(loader):
    """B26：前置味检⑤补逗号短句版「没拔，也没松」示例（原例仅句号长句导致漏判）。"""
    text = loader.get("task.draft_flavor_scan")
    assert "没拔，也没松" in text


def test_b27_no_outline_jargon_in_dialogue(loader):
    """B27：细纲工程指称（「原主」「正主」）不得搬进角色对白——写作与审核两端约束。"""
    cont = loader.get("task.draft_continue")
    rev = loader.get("task.draft_review")
    assert "原主" in cont and "对白" in cont
    assert "原主" in rev


def test_b28_flavor_scan_covers_dialogue_stiffness(loader):
    """B28：前置味检不再一刀切跳过对白——正常口语不报，对白装腔对仗/排比/翻译腔必报。"""
    text = loader.get("task.draft_flavor_scan")
    assert "不报对话内的人物口语" not in text
    assert "对白装腔" in text


def test_p63_narrative_contract_and_style_sample(loader):
    """P63：生成端正向叙事契约（聚焦/叙述者不越权/内心留毛边）；去掉误导性的「先写感官细节」。"""
    text = loader.get("task.draft_continue")
    for kw in ("叙事契约", "聚焦", "叙述者不越权"):
        assert kw in text, f"draft_continue 缺少 {kw}"
    assert "进场先落在具体动作或感官细节上" not in text


def test_p64_creation_method_and_opening_beat_rule(loader):
    """P64：system 槽 global.creation_method 落盘（交锋先行 + 不编角色卡未给细节）；chapter_beats 首拍对峙先行；draft_continue 禁编旧伤来历。"""
    method = loader.get("global.creation_method")
    for kw in ("【叙事方法", "交锋", "不临时编造"):
        assert kw in method, f"global.creation_method 缺少 {kw}"
    beats_tpl = loader.get("task.chapter_beats")
    for kw in ("首拍", "对峙", "continuity_facts"):
        assert kw in beats_tpl, f"chapter_beats 缺少 {kw}"
    assert "不临时编造" in loader.get("task.draft_continue")
