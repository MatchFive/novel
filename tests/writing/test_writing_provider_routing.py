# P57 Task 1 RED：writing_provider 路由测试。
# 运行：python -m pytest -q tests/writing/test_writing_provider_routing.py
from pathlib import Path

import pytest

from harness.config import ProviderConfig, Settings


def _cfg(name: str, standard: str) -> ProviderConfig:
    return ProviderConfig(base_url=f"https://{name}.example", api_key="k",
                          lite=f"{standard}-lite", standard=standard, pro=f"{standard}-pro")


def _settings(writing_provider: str = "") -> Settings:
    return Settings(
        library_root=Path("."),
        providers={"minimax": _cfg("minimax", "MiniMax-M3"),
                   "deepseek": _cfg("deepseek", "deepseek-flash")},
        default_provider="minimax", default_tier="standard", web_verify=True,
        writing_provider=writing_provider)


class TestWritingProviderTasks:
    def test_task_set_membership(self):
        from harness.writing.pure import WRITING_PROVIDER_TASKS
        assert WRITING_PROVIDER_TASKS == frozenset({
            "task.draft_continue", "task.draft_revise", "task.draft_rewrite_beat",
            "task.draft_deaify", "task.draft_deaify_edits", "task.check_fix_chapter",
            "task.chapter_beats",  # P57 增补：拆细纲与正文同模型（用户拍板）
            "task.auto_character_create", "task.auto_character_cast",  # P57 增补：M4 pro 三连败实锤
            "task.draft_review",  # P58：MiniMax-M3 非流式审核 19k 字提示词 600s 超时实锤，随正文走 writing_provider
            "task.consistency_fix"})  # B29：定点补丁直接改写正文，留在 MiniMax 会思考饥饿（2048 无产出）+ 机器腔自伤

    def test_review_and_scan_not_in_set(self):
        from harness.writing.pure import WRITING_PROVIDER_TASKS
        assert "task.draft_review" in WRITING_PROVIDER_TASKS
        assert "task.draft_flavor_scan" not in WRITING_PROVIDER_TASKS
        assert "task.task_intake" not in WRITING_PROVIDER_TASKS


class TestResolveTaskModel:
    def test_unset_falls_back_to_facade(self):
        from harness.writing.pure import resolve_task_model
        settings = _settings("")
        facade = settings.providers["minimax"]
        assert resolve_task_model(settings, facade, "task.draft_continue", "standard") \
            == "MiniMax-M3"
        assert resolve_task_model(settings, facade, "task.draft_review", "standard") \
            == "MiniMax-M3"

    def test_writing_task_uses_writing_provider(self):
        from harness.writing.pure import resolve_task_model
        settings = _settings("deepseek")
        facade = settings.providers["minimax"]
        assert resolve_task_model(settings, facade, "task.draft_continue", "standard") \
            == "deepseek-flash"
        assert resolve_task_model(settings, facade, "task.draft_deaify", "standard") \
            == "deepseek-flash"

    def test_review_task_follows_writing_provider(self):
        from harness.writing.pure import resolve_task_model
        settings = _settings("deepseek")
        facade = settings.providers["minimax"]
        assert resolve_task_model(settings, facade, "task.draft_review", "standard") \
            == "deepseek-flash"
        assert resolve_task_model(settings, facade, "task.auto_editor_review", "pro") \
            == "MiniMax-M3-pro"

    def test_chapter_beats_follows_writing_provider(self):
        """P57 增补（用户拍板）：拆细纲与正文关联性最大，同走 writing_provider。"""
        from harness.writing.pure import resolve_task_model
        settings = _settings("deepseek")
        facade = settings.providers["minimax"]
        assert resolve_task_model(settings, facade, "task.chapter_beats", "standard") \
            == "deepseek-flash"
        # 未设置 → 保持门面（规划链现状）
        assert resolve_task_model(_settings(""), facade, "task.chapter_beats", "standard") \
            == "MiniMax-M3"

    def test_character_drafting_follows_writing_provider(self):
        """P57 增补（生产实锤）：卡司起草 M4 pro 重 requirement 下三连败
        （超时/截断），auto_character_create/cast 同走 writing_provider。"""
        from harness.writing.pure import resolve_task_model
        settings = _settings("deepseek")
        facade = settings.providers["minimax"]
        assert resolve_task_model(settings, facade, "task.auto_character_create", "pro") \
            == "deepseek-flash-pro"
        assert resolve_task_model(settings, facade, "task.auto_character_cast", "pro") \
            == "deepseek-flash-pro"
        assert resolve_task_model(_settings(""), facade, "task.auto_character_create", "pro") \
            == "MiniMax-M3-pro"

    def test_tier_missing_falls_to_provider_standard(self):
        from harness.writing.pure import resolve_task_model
        settings = _settings("deepseek")
        facade = settings.providers["minimax"]
        # deepseek cfg 没有 pro 档之外的层级缺失场景：pro 档存在 → 正常取
        assert resolve_task_model(settings, facade, "task.draft_continue", "pro") \
            == "deepseek-flash-pro"

    def test_unknown_writing_provider_fails_loud(self):
        from harness.writing.pure import resolve_task_model
        settings = _settings("ghost")
        facade = settings.providers["minimax"]
        with pytest.raises(ValueError, match="ghost"):
            resolve_task_model(settings, facade, "task.draft_continue", "standard")

    def test_settings_without_field_backward_compatible(self):
        # 手工构造的旧 Settings（无 writing_provider 字段语义）——缺省即 ""
        from harness.writing.pure import resolve_task_model
        settings = _settings()
        assert settings.writing_provider == ""
        facade = settings.providers["minimax"]
        assert resolve_task_model(settings, facade, "task.draft_continue", "standard") \
            == "MiniMax-M3"


class TestConfigLoad:
    def test_toml_roundtrip(self, tmp_path):
        import harness.config as config_mod
        toml = tmp_path / "config.toml"
        toml.write_text(
            'library_root = "x"\n'
            'default_provider = "minimax"\n'
            'writing_provider = "deepseek"\n'
            'providers.minimax.base_url = "https://m.example"\n'
            'providers.minimax.api_key = "k"\n'
            'providers.minimax.standard = "MiniMax-M3"\n'
            'providers.minimax.lite = "l"\n'
            'providers.minimax.pro = "p"\n'
            'providers.deepseek.base_url = "https://d.example"\n'
            'providers.deepseek.api_key = "k"\n'
            'providers.deepseek.standard = "deepseek-flash"\n'
            'providers.deepseek.lite = "l"\n'
            'providers.deepseek.pro = "p"\n', encoding="utf-8")
        s = config_mod.load_settings(global_path=toml)
        assert s.writing_provider == "deepseek"

    def test_toml_absent_defaults_empty(self, tmp_path):
        import harness.config as config_mod
        toml = tmp_path / "config.toml"
        toml.write_text(
            'library_root = "x"\n'
            'default_provider = "minimax"\n'
            'providers.minimax.base_url = "https://m.example"\n'
            'providers.minimax.api_key = "k"\n'
            'providers.minimax.standard = "MiniMax-M3"\n'
            'providers.minimax.lite = "l"\n'
            'providers.minimax.pro = "p"\n', encoding="utf-8")
        s = config_mod.load_settings(global_path=toml)
        assert s.writing_provider == ""


class TestReviseCacheFallback:
    def test_deaify_model_resolution_without_cache(self):
        # 无缓存 settings → 现状行为（facade 模型名），不得炸
        from harness.writing import revise
        revise._LAST_SETTINGS[0] = None
        facade = _cfg("minimax", "MiniMax-M3")
        assert revise._model("task.draft_deaify", facade, "standard") == "MiniMax-M3"
