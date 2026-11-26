/// Skills 视图（P43-T8）：两级 skills 清单（名称/作用域/描述/注入点）+ 启停 + 全文展开。
/// 契约：GET /skills、GET /skills/{dir}、POST /skills/{dir}/toggle（app.py P43-T5）。
/// 身份键 = 目录名（裁决 2）；禁用后注入全路径跳过（文风钩子/定向注入/agent 加载）。

import { useCallback, useEffect, useState } from "react";
import { apiGet, apiPost } from "../api/client";
import type { SkillDetail, SkillItem, SkillsResponse } from "../api/types";
import { ViewError } from "../components/ViewError";
import { useSession } from "../state/session";

export function Skills() {
  const { projectId } = useSession();
  const [skills, setSkills] = useState<SkillItem[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [details, setDetails] = useState<Record<string, SkillDetail>>({});
  const [toggling, setToggling] = useState<string | null>(null);

  const base = `/api/project/${encodeURIComponent(projectId)}/skills`;

  const reload = useCallback(() => {
    setSkills(null);
    setError(null);
    apiGet<SkillsResponse>(base)
      .then((r) => setSkills(r.skills))
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, [base]);

  useEffect(() => {
    reload();
  }, [reload]);

  async function toggle(skill: SkillItem) {
    setToggling(skill.dir);
    setError(null);
    try {
      await apiPost(`${base}/${encodeURIComponent(skill.dir)}/toggle`,
                    { disabled: !skill.disabled });
      // 详情缓存里的 disabled 也过期了——一并清掉
      setDetails((prev) => {
        const next = { ...prev };
        delete next[skill.dir];
        return next;
      });
      reload();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setToggling(null);
    }
  }

  async function loadDetail(dir: string) {
    if (details[dir]) return;
    try {
      const d = await apiGet<SkillDetail>(`${base}/${encodeURIComponent(dir)}`);
      setDetails((prev) => ({ ...prev, [dir]: d }));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  }

  if (error && !skills) return <ViewError message={error} onRetry={reload} />;
  if (!skills) return <div className="view"><p className="muted">加载中…</p></div>;

  return (
    <div className="view">
      <div className="view-header"><h2>写作技能（{skills.length}）</h2></div>
      <p className="muted">
        项目级（本书 .harness/skills）覆盖用户级（~/.harness/skills）同名。禁用后所有注入
        路径（文风钩子 / 定向注入 / agent 加载）一律跳过该技能。
      </p>

      {skills.length === 0 && (
        <p className="muted empty-hint">
          （还没有 skill——可在 REPL 用 /stylecollect 生成文风档案，或手工放置
          SKILL.md 到 .harness/skills/&lt;名&gt;/）
        </p>
      )}

      {skills.map((s) => (
        <div key={s.dir} className={s.disabled ? "skill-row skill-disabled" : "skill-row"}>
          <div className="skill-row-head">
            <span className="skill-name">
              {s.name}
              {s.dir !== s.name && <span className="muted">（目录：{s.dir}）</span>}
            </span>
            <span className={`badge scope-${s.scope}`}>
              {s.scope === "project" ? "项目级" : "用户级"}
            </span>
            {s.disabled && <span className="badge status-pending">已禁用</span>}
            <span className="muted skill-injection">{s.injection}</span>
          </div>
          {s.description && <p className="muted skill-description">{s.description}</p>}
          <div className="skill-row-actions">
            <label className="skill-toggle">
              <input
                type="checkbox"
                checked={!s.disabled}
                disabled={toggling === s.dir}
                onChange={() => void toggle(s)}
              />
              启用
            </label>
            {s.scope === "user" && (
              <span className="muted skill-user-note">（用户级：开关影响所有书）</span>
            )}
            <details onToggle={(e) => {
              if ((e.target as HTMLDetailsElement).open) void loadDetail(s.dir);
            }}>
              <summary>查看全文</summary>
              <pre className="skill-body">
                {details[s.dir] ? details[s.dir].body : "加载中…"}
              </pre>
            </details>
          </div>
        </div>
      ))}
      {error && <p className="error-text">{error}</p>}
    </div>
  );
}
