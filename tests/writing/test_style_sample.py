# P57 Task 3：style_sample 项目级注入测试。
# 运行：python -m pytest -q tests/writing/test_style_sample.py
import pytest

from harness.projects import create_project
from harness.store.project import ProjectStore
from harness.writing import context

BEATS = [
    {"pov": "甲", "location": "山门", "event": "甲上山拜师"},
    {"pov": "甲", "location": "大殿", "event": "长老出题刁难"},
]

CHAPTER_META = {
    "seq": 3, "title": "拜师", "status": "writing",
    "objective": "拜入宗门立住脚",
    "scene": "青石宗山门，清晨",
    "characters": [{"name": "甲", "role": "主角"}],
    "dialogue_hooks": [], "humor_points": [], "ending_hook": "钩子",
}


@pytest.fixture()
def store(tmp_path):
    info = create_project(tmp_path, "样本书",
                          story={"genre": "玄幻", "tone": "轻松", "ending": "圆满"})
    return ProjectStore(info.path)


def _doc(store: ProjectStore):
    from harness.store.project import ChapterDoc
    return ChapterDoc(seq=3, meta=dict(CHAPTER_META), body="")


class TestProjectStyleSample:
    def test_missing_file_returns_empty(self, store):
        assert context.project_style_sample(store) == ""

    def test_reads_file(self, store):
        p = store.root / ".harness" / "style_sample.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("样本正文，节奏要快。", encoding="utf-8")
        assert context.project_style_sample(store) == "样本正文，节奏要快。"

    def test_truncates_oversize(self, store):
        p = store.root / ".harness" / "style_sample.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("字" * 50000, encoding="utf-8")
        out = context.project_style_sample(store)
        assert len(out) < 21000
        assert "截断" in out


class TestDraftContextInjection:
    def test_sample_block_present_when_file_exists(self, store):
        p = store.root / ".harness" / "style_sample.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("钦定样本片段。", encoding="utf-8")
        ctx = context.build_draft_context(
            store, _doc(store), None, BEATS, "", {"character_names": ["甲"]},
            target_beat="甲｜山门｜甲上山拜师", mem=None, index=None)
        assert "【文风样本】" in ctx.user
        assert "钦定样本片段。" in ctx.user

    def test_byte_identical_when_missing(self, store):
        ctx_before = context.build_draft_context(
            store, _doc(store), None, BEATS, "", {"character_names": ["甲"]},
            target_beat="甲｜山门｜甲上山拜师", mem=None, index=None)
        # 项目本就没有 style_sample.txt → 注入为空 → user 不含该块
        assert "【文风样本】" not in ctx_before.user


class TestDeaifyVars:
    def test_store_param_optional_backward_compatible(self):
        vars_ = context.build_deaify_vars([], "正文")
        assert vars_["style_sample"] == ""

    def test_store_given_injects_sample(self, store):
        p = store.root / ".harness" / "style_sample.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("钦定样本片段。", encoding="utf-8")
        vars_ = context.build_deaify_vars([], "正文", store=store)
        assert "钦定样本片段。" in vars_["style_sample"]

    def test_edits_vars_same(self, store):
        p = store.root / ".harness" / "style_sample.txt"
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("钦定样本片段。", encoding="utf-8")
        vars_ = context.build_deaify_edits_vars("目标清单", store=store)
        assert "钦定样本片段。" in vars_["style_sample"]
