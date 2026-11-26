"""P43-T5：Skills API——两级清单（注入点标注）/ 内容 / 启停 toggle。

契约（计划 Task 5 Interfaces）：
- ``GET /api/project/{pid}/skills`` → ``{"skills": [{dir,name,description,scope,disabled,injection}]}``
  （scan_skills 全量含禁用；dir=目录名；injection=文风钩子/定向注入/agent 可按需加载）。
- ``GET .../skills/{dirname}`` → ``{dir,name,scope,disabled,body}``（禁用也可见内容）；未知 404。
- ``POST .../skills/{dirname}/toggle`` body ``{"disabled": bool}`` → ``{dir,disabled}``；未知 404。
- 身份键 = **目录名**（裁决 2）；用户级目录经 monkeypatch ``user_skills_dir`` 隔离。
"""
import pytest
from fastapi.testclient import TestClient

from harness.config import Settings


def write_skill(base, dirname, *, name=None, description="", body="要点正文。"):
    d = base / dirname
    d.mkdir(parents=True, exist_ok=True)
    text = "---\n"
    if name is not None:
        text += f"name: {name}\n"
    if description:
        text += f"description: {description}\n"
    text += "---\n\n" + body + "\n"
    (d / "SKILL.md").write_text(text, encoding="utf-8")
    return d


@pytest.fixture
def settings(tmp_path):
    return Settings(
        library_root=tmp_path / "novels",
        providers={},
        default_provider="",
        default_tier="standard",
        web_verify=True,
    )


@pytest.fixture
def user_dir(tmp_path, monkeypatch):
    """隔离真实 ~/.harness/skills（调用期求值点）。"""
    d = tmp_path / "user_skills"
    d.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr("harness.skills.user_skills_dir", lambda: d)
    return d


@pytest.fixture
def client(settings):
    from harness.web.app import create_app

    return TestClient(create_app(settings))


@pytest.fixture
def pid(client):
    resp = client.post("/api/projects", json={"title": "技能书"})
    assert resp.status_code == 200
    return resp.json()["id"]


def _project_skills(settings, pid):
    return settings.library_root / pid / ".harness" / "skills"


def test_skills_list_two_scopes_and_shadowing(client, settings, pid, user_dir):
    write_skill(user_dir, "gold", name="gold", description="情节准则")
    write_skill(user_dir, "master_plan", name="master_plan", description="用户版")
    write_skill(_project_skills(settings, pid), "master_plan", name="master_plan",
                description="项目版")

    got = client.get(f"/api/project/{pid}/skills").json()

    by_name = {s["name"]: s for s in got["skills"]}
    assert set(by_name) == {"gold", "master_plan"}  # 同名遮蔽：只显项目级
    assert by_name["master_plan"]["scope"] == "project"
    assert by_name["master_plan"]["description"] == "项目版"
    assert by_name["master_plan"]["dir"] == "master_plan"
    assert by_name["gold"]["scope"] == "user"
    assert by_name["gold"]["disabled"] is False


def test_injection_labels(client, settings, pid, user_dir):
    write_skill(_project_skills(settings, pid), "style", name="style", description="文风")
    write_skill(_project_skills(settings, pid), "master_plan", name="master_plan")
    write_skill(_project_skills(settings, pid), "freeform", name="freeform")

    got = client.get(f"/api/project/{pid}/skills").json()
    by_name = {s["name"]: s for s in got["skills"]}

    assert by_name["style"]["injection"] == "文风钩子（写作时注入）"
    assert by_name["master_plan"]["injection"] == "定向注入：task.auto_master_plan"
    assert by_name["freeform"]["injection"] == "agent 可按需加载"


def test_style_label_only_for_project_dir_style(client, settings, pid, user_dir):
    """终审 #2：文风钩子真实口径 = 项目级 + 目录名 style（writing/context.py 直读，
    无 frontmatter 兜底、用户级不注入——设计 §2.6）。标注不得虚报：
    用户级目录 style、项目级 frontmatter-name=style 的别目录，都不是文风钩子。"""
    write_skill(user_dir, "style", name="user_style", description="用户文风")
    write_skill(_project_skills(settings, pid), "my_style", name="style",
                description="别目录的文风")

    got = client.get(f"/api/project/{pid}/skills").json()
    by_dir = {s["dir"]: s for s in got["skills"]}

    assert by_dir["style"]["scope"] == "user"
    assert by_dir["style"]["injection"] == "agent 可按需加载"
    assert by_dir["my_style"]["injection"] == "agent 可按需加载"


def test_detail_includes_disabled_body(client, settings, pid, user_dir):
    d = write_skill(_project_skills(settings, pid), "master_plan", name="master_plan",
                    description="卷骨架")
    (d / ".disabled").write_text("", encoding="utf-8")

    resp = client.get(f"/api/project/{pid}/skills/master_plan")

    assert resp.status_code == 200
    got = resp.json()
    assert got["dir"] == "master_plan"
    assert got["disabled"] is True
    assert "要点正文。" in got["body"]

    assert client.get(f"/api/project/{pid}/skills/nope").status_code == 404


def test_toggle_roundtrip_effective(client, settings, pid, user_dir):
    from harness.skills import load_skill_by_dir

    write_skill(_project_skills(settings, pid), "master_plan", name="master_plan")

    resp = client.post(f"/api/project/{pid}/skills/master_plan/toggle",
                       json={"disabled": True})
    assert resp.status_code == 200
    assert resp.json() == {"dir": "master_plan", "disabled": True}
    root = settings.library_root / pid
    assert load_skill_by_dir(root, "master_plan") is None  # 注入路径已拦
    got = client.get(f"/api/project/{pid}/skills").json()
    assert got["skills"][0]["disabled"] is True

    resp = client.post(f"/api/project/{pid}/skills/master_plan/toggle",
                       json={"disabled": False})
    assert resp.json()["disabled"] is False
    assert load_skill_by_dir(root, "master_plan") is not None

    assert client.post(f"/api/project/{pid}/skills/nope/toggle",
                       json={"disabled": True}).status_code == 404


def test_dirname_differs_from_frontmatter_name(client, settings, pid, user_dir):
    """裁决 2：目录名 ≠ frontmatter name → 列表 dir/name 分列，detail/toggle 用目录名。"""
    write_skill(_project_skills(settings, pid), "mp", name="master_plan",
                description="卷骨架")

    got = client.get(f"/api/project/{pid}/skills").json()
    assert got["skills"][0]["dir"] == "mp"
    assert got["skills"][0]["name"] == "master_plan"
    # 注入点标注也认 frontmatter name（TARGETED_INJECT 查找键两口径）
    assert got["skills"][0]["injection"] == "定向注入：task.auto_master_plan"

    assert client.get(f"/api/project/{pid}/skills/mp").status_code == 200
    resp = client.post(f"/api/project/{pid}/skills/mp/toggle", json={"disabled": True})
    assert resp.status_code == 200
    from harness.skills import skill_injection
    assert skill_injection(settings.library_root / pid, "task.auto_master_plan") == ""
