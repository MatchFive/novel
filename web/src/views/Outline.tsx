/// 大纲视图：卷骨架（arcs）+ 按卷分组的情节；planned_volume_count 顶栏提示。
/// P56：情节块渲染拍级细纲（beats 原始文本逐行）与爽点拍（gags JSON），
/// 数据本就在 /outline payload 里（store.read_plots 原样带 KV），此前只渲染了 summary。

import { useCallback, useEffect, useState } from "react";
import { apiGet } from "../api/client";
import type { OutlineResponse } from "../api/types";
import { ViewError } from "../components/ViewError";
import { useSession } from "../state/session";

export function Outline() {
  const { projectId } = useSession();
  const [data, setData] = useState<OutlineResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const reload = useCallback(() => {
    setData(null);
    setError(null);
    apiGet<OutlineResponse>(`/api/project/${encodeURIComponent(projectId)}/outline`)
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
      <h2>
        大纲
        {data.planned_volume_count != null && (
          <span className="muted">（预计 {data.planned_volume_count} 卷）</span>
        )}
      </h2>

      <section>
        <h3>卷骨架</h3>
        {data.arcs.length === 0 && (
          <p className="muted empty-hint">（还没有卷骨架——起个 run 交付「规划大纲」，或在 outline/arcs.md 里手维护）</p>
        )}
        {data.arcs.map((arc, i) => (
          <div key={i} className="card">
            {Object.entries(arc).map(([k, v]) => (
              <div key={k} className="kv">
                <span className="kv-key">{k}</span>
                <span className="kv-value">{formatValue(v)}</span>
              </div>
            ))}
          </div>
        ))}
      </section>

      <section>
        <h3>情节</h3>
        {data.volumes.length === 0 && (
          <p className="muted empty-hint">（还没有情节——卷骨架定了之后，起 run 交付「第 N 卷情节」逐步填满）</p>
        )}
        {data.volumes.map((v) => (
          <div key={v.vol} className="card">
            <h4>第 {v.vol} 卷</h4>
            {v.plots.length === 0 && <p className="muted">（本卷暂无情节）</p>}
            {v.plots.map((p) => (
              <div key={p.seq} className="plot-block">
                <div className="plot-head">
                  <span className="plot-seq">P{p.seq}</span>
                  <span className="plot-title">{p.title}</span>
                  <span className={`badge status-${p.status}`}>{p.status}</span>
                </div>
                {p.summary && <p className="plot-summary">{p.summary}</p>}
                {(p.conflict || p.resolution) && (
                  <div className="plot-kv">
                    {p.conflict && (
                      <p><span className="plot-kv-key">冲突</span>{p.conflict}</p>
                    )}
                    {p.resolution && (
                      <p><span className="plot-kv-key">解决</span>{p.resolution}</p>
                    )}
                  </div>
                )}
                {p.beats && (
                  <div className="plot-beats">
                    <h5>章节细纲</h5>
                    {p.beats.split("\n").filter((line) => line.trim()).map((line, i) => (
                      <p key={i} className="beat-line">{line}</p>
                    ))}
                  </div>
                )}
                <GagList raw={p.gags} />
              </div>
            ))}
          </div>
        ))}
      </section>
    </div>
  );
}

function formatValue(v: unknown): string {
  if (v === null || v === undefined) return "–";
  if (typeof v === "string") return v;
  return JSON.stringify(v);
}

interface Gag {
  beat?: string;
  type?: string;
  setup?: string;
  punch?: string;
  engagement?: string;
}

/** 爽点拍（gags 原始 JSON 文本 → 对象/数组；解析失败按原文展示，绝不空白） */
function GagList({ raw }: { raw?: string }) {
  if (!raw || !raw.trim()) return null;
  let gags: Gag[] | null = null;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (Array.isArray(parsed)) {
      gags = parsed.filter((g): g is Gag => typeof g === "object" && g !== null);
    } else if (typeof parsed === "object" && parsed !== null) {
      gags = [parsed as Gag];
    }
  } catch {
    gags = null;   // 非单合法 JSON（多行各自成对象等）→ 原文兜底
  }
  if (!gags || gags.length === 0) {
    return (
      <div className="plot-gags">
        <h5>爽点拍</h5>
        <p className="beat-line">{raw}</p>
      </div>
    );
  }
  return (
    <div className="plot-gags">
      <h5>爽点拍</h5>
      {gags.map((g, i) => (
        <div key={i} className="gag-block">
          <p className="gag-head">
            {g.beat && <strong>{g.beat}</strong>}
            {g.type && <span className="badge">{g.type}</span>}
          </p>
          {g.setup && <p className="beat-line">铺垫：{g.setup}</p>}
          {g.punch && <p className="beat-line">爆点：{g.punch}</p>}
          {g.engagement && <p className="beat-line">看点：{g.engagement}</p>}
        </div>
      ))}
    </div>
  );
}
