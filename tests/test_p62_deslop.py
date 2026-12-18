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
