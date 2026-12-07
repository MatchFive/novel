"""P53 T1 教程库→skills 转换器测试：fixture 库 3 真 1 垃圾，核落盘格式/过滤/重跑保护。"""
import sqlite3
from pathlib import Path

from scripts.import_handbook_skills import HANDBOOK_SLUGS, import_handbook


def _mk_db(path: Path, rows: list[tuple]) -> Path:
    con = sqlite3.connect(path)
    con.execute(
        "create table handbook_docs (id integer primary key, project_id integer, "
        "owner_id integer, title text not null, category text, source_type text, "
        "content text not null, enabled integer default 1, created_at text)")
    con.executemany(
        "insert into handbook_docs (id, title, category, content, enabled) "
        "values (?, ?, ?, ?, 1)", rows)
    con.commit()
    con.close()
    return path


def _read(db: Path, out: Path, rows: list[tuple]):
    return import_handbook(_mk_db(db, rows), out)


def test_import_writes_only_listed_ids_verbatim(tmp_path):
    """表中在册 id 原样落盘（正文逐字不变）、不在册的垃圾 id 不碰。"""
    db = _mk_db(tmp_path / "h.db", [
        (3, "人物塑造（AI 提炼）", "角色", "人物立起来靠三个支柱……",),
        (12, "心理描写方法（AI 提炼）", "正文", "心理描写贵在克制，先写动作后写心事……",),
        (11, "战斗场面描写技巧（AI 提炼）", "正文", "战斗先定空间再定节奏……",),
        (20, "???? 1", None, "垃圾数据不该出现",),
    ])
    out = tmp_path / "skills"
    written = import_handbook(db, out)

    assert sorted(written) == ["char-craft", "prose-battle", "prose-psychology"]
    assert not (out / "junk").exists()
    for slug in written:
        assert (out / slug / "SKILL.md").exists()
    md = (out / "prose-psychology" / "SKILL.md").read_text(encoding="utf-8")
    assert md.startswith("---\nname: prose-psychology\n")
    assert "description: 网文方法论·正文·心理描写方法（AI 提炼）" in md
    assert "心理描写贵在克制，先写动作后写心事……" in md          # 原文逐字


def test_rerun_preserves_disabled_marker(tmp_path):
    """重跑覆盖正文但不得删用户的 .disabled 禁用标记（P43 裁决 1 同款）。"""
    db = _mk_db(tmp_path / "h.db",
                [(3, "人物塑造（AI 提炼）", "角色", "原文 v1",)])
    out = tmp_path / "skills"
    import_handbook(db, out)
    (out / "char-craft" / ".disabled").touch()

    _mk_db(tmp_path / "h2.db", [(3, "人物塑造（AI 提炼）", "角色", "原文 v2",)])
    import_handbook(tmp_path / "h2.db", out)

    assert "原文 v2" in (out / "char-craft" / "SKILL.md").read_text(encoding="utf-8")
    assert (out / "char-craft" / ".disabled").exists()


def test_missing_ids_skipped_not_fatal(tmp_path):
    """表里缺 id → 跳过不炸，写出的只有存在项。"""
    db = _mk_db(tmp_path / "h.db", [(1, "黄金三章（AI 提炼）", "大纲", "开篇三章定生死……",)])
    written = import_handbook(db, tmp_path / "skills")
    assert written == ["plot-golden-three"]


def test_all_18_slugs_registered():
    """18 篇注册表与 web_dream 真文档 id 一一对应、slug 不撞既有 skill 名。"""
    assert len(HANDBOOK_SLUGS) == 18
    assert sorted(HANDBOOK_SLUGS) == list(range(1, 19))
    assert "world-building-handbook" in HANDBOOK_SLUGS[4]   # 避开 TARGETED_INJECT 的 world_building
