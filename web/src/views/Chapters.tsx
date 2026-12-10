/// 章节视图：逐章表格（seq/title/status/plot_id/word_count/flavor_score/blocked_by）。
/// 点行展开本章细纲（拆章落盘的 beats，拍级 event + 预估字数；未拆章提示补拆）。

import { useCallback, useEffect, useState } from "react";
import { apiGet } from "../api/client";
import type { ChaptersResponse } from "../api/types";
import { ViewError } from "../components/ViewError";
import { useSession } from "../state/session";

export function Chapters() {
  const { projectId } = useSession();
  const [data, setData] = useState<ChaptersResponse | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);

  const reload = useCallback(() => {
    setData(null);
    setError(null);
    apiGet<ChaptersResponse>(`/api/project/${encodeURIComponent(projectId)}/chapters`)
      .then(setData)
      .catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, [projectId]);

  useEffect(() => {
    reload();
  }, [reload]);

  if (error) return <ViewError message={error} onRetry={reload} />;
  if (!data) return <div className="view"><p className="muted">加载中…</p></div>;

  return (
    <div className="view">
      <h2>章节</h2>
      {data.chapters.length === 0 && (
        <p className="muted empty-hint">
          （还没有章节——在大纲里规划情节后，起个 run 交付「写第 N 章」即可开写）
        </p>
      )}
      {data.chapters.length > 0 && (
        <table className="data-table">
          <thead>
            <tr>
              <th>#</th>
              <th>标题</th>
              <th>状态</th>
              <th>情节</th>
              <th>字数</th>
              <th>去味分</th>
              <th>被拦（blocked_by）</th>
            </tr>
          </thead>
          <tbody>
            {data.chapters.map((c) => (
              <ChapterRows
                key={c.seq}
                chapter={c}
                expanded={expanded === c.seq}
                onToggle={() => setExpanded(expanded === c.seq ? null : c.seq)}
              />
            ))}
          </tbody>
        </table>
      )}
      <p className="muted chapters-hint">💡 点击任意行展开本章细纲。</p>
    </div>
  );
}

function ChapterRows({
  chapter: c,
  expanded,
  onToggle,
}: {
  chapter: ChaptersResponse["chapters"][number];
  expanded: boolean;
  onToggle: () => void;
}) {
  const beats = c.beats ?? [];
  return (
    <>
      <tr
        className={c.blocked_by.length ? "row-blocked" : undefined}
        onClick={onToggle}
        title="点击展开细纲"
      >
        <td>{c.seq}</td>
        <td>{c.title ?? "–"}</td>
        <td><span className={`badge status-${c.status ?? "none"}`}>{c.status ?? "–"}</span></td>
        <td>{c.plot_id ?? "–"}</td>
        <td>{c.word_count ?? "–"}</td>
        <td>{c.flavor_score ?? "–"}</td>
        <td>{c.blocked_by.length ? c.blocked_by.join("、") : "—"}</td>
      </tr>
      {expanded && (
        <tr className="chapter-beats-row">
          <td colSpan={7}>
            {beats.length === 0 ? (
              <span className="muted">（无细纲——本章尚未拆章，跑 plan_chapters 后生成）</span>
            ) : (
              <ol className="beats-list">
                {beats.map((b, i) => (
                  <li key={i}>
                    <span>{b.event}</span>
                    {b.expected_words ? (
                      <span className="badge beats-words">≈{b.expected_words}字</span>
                    ) : null}
                  </li>
                ))}
              </ol>
            )}
          </td>
        </tr>
      )}
    </>
  );
}
