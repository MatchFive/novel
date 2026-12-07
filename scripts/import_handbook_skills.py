"""P53 T1 教程库 → 用户级 skills 转换器（一次性脚本，可重跑幂等）。

数据源：web_dream 的 ``handbook_docs`` 表（SQLite，**只读打开**）；产物：
``<out_dir>/<slug>/SKILL.md``（frontmatter name/description + 教程原文原样——
用户拍板「原样转换」）。目录名即身份（P43 裁决）；重跑保留 .disabled 禁用标记。

用法：
    python -m scripts.import_handbook_skills [--db webdream.db] [--out skills_dir]

--db 缺省指本机 web_dream 库；--out 缺省 ``~/.harness/skills``。
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

#: id → (slug, 类)。写死（目录名即身份）；新增教程须同步此表 + 注入映射。
HANDBOOK_SLUGS: dict[int, tuple[str, str]] = {
    1: ("plot-golden-three", "大纲"),
    2: ("plot-design", "大纲"),
    3: ("char-craft", "角色"),
    4: ("world-building-handbook", "世界观"),
    5: ("cheat-design", "其他"),
    6: ("char-protagonist", "角色"),
    7: ("char-supporting", "角色"),
    8: ("char-villain", "角色"),
    9: ("char-female", "角色"),
    10: ("prose-dialogue", "正文"),
    11: ("prose-battle", "正文"),
    12: ("prose-psychology", "正文"),
    13: ("prose-atmosphere", "正文"),
    14: ("plot-foreshadow", "大纲"),
    15: ("plot-tropes", "大纲"),
    16: ("prose-opening", "正文"),
    17: ("plot-climax", "大纲"),
    18: ("plot-outline", "大纲"),
}

#: 重跑保护：目录内存在此标记 = 用户已禁用，覆盖正文但不得删它。
DISABLED_FILE = ".disabled"

DEFAULT_DB = Path(r"D:\project\web_dream\backend\data\webdream.db")


def render_skill_md(slug: str, category: str, title: str, content: str) -> str:
    """教程原文 → SKILL.md 文本（frontmatter + 正文原样，不蒸馏不改写）。"""
    description = f"网文方法论·{category}·{title}".replace("'", " ").replace('"', " ")
    body = content.strip("\n")
    return (f"---\nname: {slug}\ndescription: {description}\n---\n\n{body}\n")


def import_handbook(db_path: Path, out_dir: Path) -> list[str]:
    """导入 HANDBOOK_SLUGS 里在库中真实存在的条目 → 返回写盘的 slug 列表。

    只读打开；缺 id 跳过（返回列表里不出现）；重跑覆盖 SKILL.md 正文但
    保留 .disabled 标记；垃圾数据（不在表里的 id）天然不碰。
    """
    con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        rows = {
            r[0]: (r[1], r[2] or "", r[3] or "")
            for r in con.execute(
                "select id, title, category, content from handbook_docs")
        }
    finally:
        con.close()

    out_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []
    for hid, (slug, category) in HANDBOOK_SLUGS.items():
        row = rows.get(hid)
        if row is None or not row[0]:          # 库里没有 / 空标题 → 跳过
            continue
        title, _cat, content = row
        target = out_dir / slug / "SKILL.md"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(render_skill_md(slug, category or _cat or "", title, content),
                          encoding="utf-8")
        written.append(slug)
    return written


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="web_dream handbook → harness 用户级 skills")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB,
                        help=f"web_dream SQLite 库（缺省 {DEFAULT_DB}）")
    parser.add_argument("--out", type=Path, default=None,
                        help="输出 skills 目录（缺省 ~/.harness/skills）")
    args = parser.parse_args(argv)
    out = args.out or (Path.home() / ".harness" / "skills")
    written = import_handbook(args.db, out)
    print(f"已写入 {len(written)} 个 skill 到 {out}：{'、'.join(written)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
