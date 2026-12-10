/// 七视图共用的 API JSON 形状（以 harness.web.readers / app.py 为准，逐字同形）。

// ---------------------------------------------------------------- 书架 / state

export interface ProjectRef {
  id: string;
  title: string;
}

export interface StateResponse {
  status: string | null;
  brief: string | null;
  counts: import("../state/session").Counts;
  running: boolean;
}

// ---------------------------------------------------------------- 事件流

export interface EventItem {
  seq: number;
  type?: string;
  [key: string]: unknown;
}

export interface EventsResponse {
  events: EventItem[];
  last_seq: number;
}

// ---------------------------------------------------------------- SSE 流

/** events.log 一行的完整形状（run/events.py append 口径：seq/kind/payload/ts）。 */
export interface StreamEvent {
  seq: number;
  kind: string;
  payload: Record<string, unknown>;
  ts: string;
}

/** 首帧 event: hello 的 data（src/harness/web/stream.py 口径）。 */
export interface HelloData {
  project: string;
  last_seq: number;
}

/** event: approval_pending 的 data（spec §6.3；W3 接线，本任务仅占位）。 */
export interface ApprovalPendingData {
  question: string;
  options: string[];
  count: number;
  multi: boolean;
  /** 机器头轮次（终审 #1）：所见轮次，应答时回传——跨轮（双击/两标签页）服务端 409。 */
  round?: string | null;
}

// ---------------------------------------------------------------- 大纲

export interface OutlineArc {
  vol?: number;
  title?: string;
  [key: string]: unknown;
}

export interface PlotBlock {
  seq: number;
  title: string;
  status: string;
  summary?: string;
  content?: string;
  /** 拍级细纲原始文本（章N｜…逐行）；P56 大纲视图渲染「章节细纲」 */
  beats?: string;
  /** 爽点拍原始 JSON 文本（对象或数组）；解析失败前端按原文展示 */
  gags?: string;
  conflict?: string;
  resolution?: string;
  [key: string]: unknown;
}

export interface OutlineVolume {
  vol: number;
  plots: PlotBlock[];
}

export interface OutlineResponse {
  arcs: OutlineArc[];
  planned_volume_count: number | null;
  volumes: OutlineVolume[];
}

// ---------------------------------------------------------------- 章节 / 正文

export interface ChapterBeat {
  event?: string;
  expected_words?: number;
  [key: string]: unknown;
}

export interface ChapterRow {
  seq: number;
  title: string | null;
  status: string | null;
  plot_id: string | null;
  word_count: number | null;
  flavor_score: number | null;
  blocked_by: string[];
  /** 章级细纲（拆章落盘在章 front-matter beats；无细纲=未拆章 → []） */
  beats?: ChapterBeat[];
}

export interface ChaptersResponse {
  chapters: ChapterRow[];
}

export interface ChapterDetail {
  seq: number;
  meta: Record<string, unknown>;
  body: string;
  path: string;
  review: Record<string, unknown> | null;
}

/** PUT /chapters/{seq} 的应答：只改正文段，meta 由后端原样保留（§4.8）。 */
export interface ChapterSaveResponse {
  seq: number;
  word_count: number;
  status: string | null;
}

// ---------------------------------------------------------------- 角色

export interface CastMember {
  name: string;
  beats: number;
  chapters: number;
  first_chapter: number;
  share: number;
}

/** 角色卡 profile 十键（characters.PROFILE_KEYS 同形；P57-14 扩 gender/age/identity/origin 四维度键；缺键由后端规整补 ""）。 */
export interface CharacterCardProfile {
  gender: string;
  age: string;
  identity: string;
  origin: string;
  personality: string;
  motivation: string;
  background: string;
  appearance: string;
  speech_style: string;
  ability: string;
}

/** 角色卡（list_characters 的 meta dict 子集；只钉 profile 契约，其余键透传）。 */
export interface CharacterCard {
  name: string;
  role_type?: string;
  aliases?: string[];
  profile: CharacterCardProfile;
  [key: string]: unknown;
}

export interface CastMemberWithCard extends CastMember {
  /** 角色卡；无卡 → null（渲染侧须守卫）。 */
  card: CharacterCard | null;
  /** 记忆库角色现状（state.characters 条目：realm/location/affiliation/notes…）；无 → null。 */
  memory: Record<string, unknown> | null;
}

export interface CharactersResponse {
  protagonists: CastMemberWithCard[];
  candidates: CastMemberWithCard[];
  walk_ons: CastMember[];
  /** 卡库：卡名/别名都未在正文出场的整张卡（规划期可见已批准的角色卡）。 */
  library: CharacterCard[];
  counts: { carded: number; pending: number; walk_on: number };
}

// ---------------------------------------------------------------- 记忆

export interface MemoryResponse {
  state: {
    characters: Record<string, unknown>;
    world: Record<string, unknown>; // 键为 "kind|key"（WORLD_KEY_SEP="|"）
  };
  state_text: string | null;
  digests: { vol: number; path: string }[];
  chapter_memories: number[];
}

export interface ChapterMemory extends Record<string, unknown> {
  empty_dimensions: string[];
}

// ---------------------------------------------------------------- 问题台账

export interface Issue {
  id: string;
  source: string;
  title: string;
  detail: string;
  quote: string | null;
  status: string;
  created_at: string;
  chapter: number | null;
}

// ---------------------------------------------------------------- 世界观（P43-T6）

export interface WorldEntry {
  title: string;
  category: string;
  summary: string;
  content: string;
  importance: string;
}

export interface WorldResponse {
  entries: WorldEntry[];
}

/** PUT /world/entries 的请求体：original_title 空=新增、非空=编辑。 */
export interface WorldEntryBody extends WorldEntry {
  original_title: string;
}

// ---------------------------------------------------------------- 文风（P43-T7）

export interface StyleResponse {
  exists: boolean;
  content: string;
}

// ---------------------------------------------------------------- Skills（P43-T8）

export interface SkillItem {
  dir: string;
  name: string;
  description: string;
  scope: string; // "project" | "user"
  disabled: boolean;
  injection: string;
}

export interface SkillsResponse {
  skills: SkillItem[];
}

export interface SkillDetail {
  dir: string;
  name: string;
  scope: string;
  disabled: boolean;
  body: string;
}
