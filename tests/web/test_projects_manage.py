"""项目管理（2026-11-25 用户拍板）：删除项目 + 前端打开项目文件夹。

- DELETE /api/projects/{id}：整目录物理删除（前端确认卡负责拦手滑）；
  run 在跑 → 409 busy；未知项目 → 404；删后清掉 sessions/stores/fix_projects 缓存。
- POST /api/projects/{id}/open_folder：os.startfile 拉起系统文件管理器（本机
  单用户应用，路径来自项目注册表而非任意入参——无任意路径打开面）。
"""
from fastapi.testclient import TestClient

from harness.config import Settings, load_settings
from harness.web.app import create_app


def _client(tmp_path, toml=True):
    novels = tmp_path / "novels"
    novels.mkdir(parents=True, exist_ok=True)
    cfg = tmp_path / "config.toml"
    if toml:
        cfg.write_text(f'library_root = "{novels.as_posix()}"\n', encoding="utf-8")
        settings = load_settings(global_path=cfg)
    else:
        settings = Settings(library_root=novels, providers={}, default_provider="",
                            default_tier="standard", web_verify=True)
    return TestClient(create_app(settings, config_path=cfg)), novels


def _mk(client, title):
    resp = client.post("/api/projects", json={"title": title})
    assert resp.status_code == 200
    return resp.json()["id"]


def test_delete_project_removes_folder_and_evicts_caches(tmp_path):
    """删除项目：目录物理消失 + 会话/共享 store 缓存清账（下次不再撞旧句柄）。"""
    client, novels = _client(tmp_path)
    pid = _mk(client, "将死之书")
    root = novels / pid
    assert root.is_dir()
    client.app.state.sessions[pid] = object()
    client.app.state.stores[pid] = object()

    resp = client.delete(f"/api/projects/{pid}")
    assert resp.status_code == 200 and resp.json() == {"ok": True}
    assert not root.exists()
    assert pid not in client.app.state.sessions
    assert pid not in client.app.state.stores
    # 书架不再列出
    ids = [p["id"] for p in client.get("/api/projects").json()["projects"]]
    assert pid not in ids


def test_delete_unknown_project_404(tmp_path):
    client, _novels = _client(tmp_path)
    resp = client.delete("/api/projects/不存在之书")
    assert resp.status_code == 404


def test_delete_project_with_readonly_git_objects(tmp_path):
    """2026-11-27 用户实测 WinError 5：项目带 .git（P35 快照），git objects 在
    Windows 上是**只读文件**，裸 shutil.rmtree 拒绝访问 → 删除 500。删除必须
    对只读文件去只读后重试。"""
    import os
    import stat

    client, novels = _client(tmp_path)
    pid = _mk(client, "带git的书")
    obj = novels / pid / ".git" / "objects" / "0a"
    obj.mkdir(parents=True)
    blob = obj / "777fd8cf95e74df8ea5cd1b926efb2eb5c8e20"
    blob.write_text("blob", encoding="utf-8")
    os.chmod(blob, stat.S_IREAD)  # git object 的只读属性

    resp = client.delete(f"/api/projects/{pid}")

    assert resp.status_code == 200 and resp.json() == {"ok": True}
    assert not (novels / pid).exists()


def test_delete_refused_while_run_alive(tmp_path, monkeypatch):
    """run 在飞时删除 → 409（run 正写着要被删的目录）。"""
    client, _novels = _client(tmp_path)
    pid = _mk(client, "在跑之书")
    monkeypatch.setattr(client.app.state.runner, "alive", lambda: True)
    resp = client.delete(f"/api/projects/{pid}")
    assert resp.status_code == 409
    assert (client.app.state.settings.library_root / pid).is_dir()   # 原样保留


def test_open_folder_launches_file_manager(tmp_path, monkeypatch):
    """打开项目文件夹：os.startfile 收到**项目根**（注册表解析出的真实路径）。"""
    import os

    client, novels = _client(tmp_path)
    pid = _mk(client, "打开之书")
    seen = []

    monkeypatch.setattr(os, "startfile", lambda p: seen.append(p))
    resp = client.post(f"/api/projects/{pid}/open_folder")
    assert resp.status_code == 200 and resp.json() == {"ok": True}
    import os.path
    assert os.path.normpath(seen[0]) == os.path.normpath(str(novels / pid))


def test_open_folder_unknown_404_and_failure_500(tmp_path, monkeypatch):
    """未知项目 404；系统打开失败（OSError）→ 500 如实报。"""
    import os

    client, _novels = _client(tmp_path)
    assert client.post("/api/projects/不存在之书/open_folder").status_code == 404

    pid = _mk(client, "失败之书")

    def boom(p):
        raise OSError("no shell")

    monkeypatch.setattr(os, "startfile", boom)
    resp = client.post(f"/api/projects/{pid}/open_folder")
    assert resp.status_code == 500 and "error" in resp.json()


def test_rename_project_rewrites_readme_title(tmp_path):
    """重命名（2026-11-25 用户反馈「书架编辑」）：PUT 改 README 题头——
    目录 slug（项目 id）不动，书架立即列新名。"""
    client, novels = _client(tmp_path)
    pid = _mk(client, "旧名之书")

    resp = client.put(f"/api/projects/{pid}", json={"title": "新名之书"})
    assert resp.status_code == 200 and resp.json()["title"] == "新名之书"
    readme = (novels / pid / "README.md").read_text(encoding="utf-8")
    assert readme.splitlines()[0] == "# 新名之书"
    # 其余行原样保留
    assert "题材：" in readme
    # id 不变、书架列新名
    listed = {p["id"]: p["title"] for p in client.get("/api/projects").json()["projects"]}
    assert listed[pid] == "新名之书"
    assert (novels / pid).is_dir()


def test_rename_unknown_404_and_empty_title_400(tmp_path):
    client, _novels = _client(tmp_path)
    assert client.put("/api/projects/不存在之书", json={"title": "x"}).status_code == 404
    pid = _mk(client, "改名之书")
    resp = client.put(f"/api/projects/{pid}", json={"title": "   "})
    assert resp.status_code == 400
    before = client.get("/api/projects").json()["projects"]
    assert [p["title"] for p in before if p["id"] == pid] == ["改名之书"]
