# P53 教程库 → Skills + 双链注入 设计

> 来源：用户指令「感觉缺少了 skills，比如角色设计、心理描写等可以从 D:\project\web_dream
> 教程库取写作指导，制作成 skills」；两个已拍板决策：**正文和规划链都要注入**（不同类型
> 指导去不同链）、**内容原样转换**（不蒸馏）。

## 意图与为什么

返修马拉松暴露的质量问题（公文同构、爽点缺席、感情线停滞）本质是写作方法论缺席——
web_dream 教程库里有现成的 18 篇 AI 提炼网文方法论（2-8K 字/篇），harness 的 skills
体系（P5/P43）已建好但注入通道很窄（只有项目级 style 进正文、TARGETED_INJECT 只挂
3 个规划任务且映射的 skill 名不存在）。本设计把教程变成 skills 并**真正接进**规划链
与正文链。

## 目标 / 非目标 / 反目标

- **目标**：①18 篇教程原样转用户级 SKILL.md；②正文链**按拍路由**注入场面描写类指导
  （心理/战斗/对话/环境/开头）；③规划链注入角色类（建卡）与大纲类（情节/拆章）指导。
- **非目标**：不蒸馏/改写教程内容；不动项目级 style 文风钩子；不动 story-deslop 等既有 skill。
- **反目标**：每拍无脑注入全部 skill（prompt 爆炸）；注入导致无 skill 项目的行为有任何
  字节变化（零变化纪律，同 P5 既定口径）。

## 现状事实（勘察结论）

- 教程库：`D:\project\web_dream\backend\data\webdream.db` 表 `handbook_docs`，
  id 1-18 为真文档（title/category/content，2-8K 字），id 20-31 为测试垃圾（title="???? N"），
  id 19 内置短文档（enabled=0）。**转换源取 id 1-18**。
- skills 体系：`~/.harness/skills/<目录名>/SKILL.md`（frontmatter name/description + 正文），
  目录名即身份；`.disabled` 标记禁用；`skill_injection(root, task_key)` 按
  `TARGETED_INJECT: dict[str,str]` 单值映射注入，无映射/无 skill → `""` 字节级零变化。
- 正文链注入点：`writing/context.py build_draft_context`——core 块序（永不丢）+
  droppable（预算裁剪）；`style_guide` 变量已存在（项目级 style）。
- 规划链任务键（TARGETED_INJECT 现有）：task.auto_master_plan / task.auto_plan_plots /
  task.auto_modify_propose。建卡链任务键实现期核对（characters.py 的 draft/build prompt 键）。

## 设计

### ① 转换器（一次性，可重跑幂等）

`scripts/import_handbook_skills.py`（repo 内，手动跑）：读 webdream.db（**只读**，
`sqlite3.connect(f"file:{path}?mode=ro", uri=True)`），id 1-18 → 用户级 skills。
slug 命名表（写死在脚本里，目录名即身份）：

| id | slug | 类 |
|---|---|---|
| 1 | plot-golden-three | 大纲（黄金三章） |
| 2 | plot-design | 大纲 |
| 3 | char-craft | 角色（人物塑造总纲） |
| 4 | world-building-handbook | 世界观 |
| 5 | cheat-design | 其他（金手指） |
| 6 | char-protagonist | 角色 |
| 7 | char-supporting | 角色 |
| 8 | char-villain | 角色 |
| 9 | char-female | 角色 |
| 10 | prose-dialogue | 正文 |
| 11 | prose-battle | 正文 |
| 12 | prose-psychology | 正文 |
| 13 | prose-atmosphere | 正文 |
| 14 | plot-foreshadow | 大纲 |
| 15 | plot-tropes | 大纲（套路爽点） |
| 16 | prose-opening | 正文（开头） |
| 17 | plot-climax | 大纲 |
| 18 | plot-outline | 大纲 |

SKILL.md = frontmatter（name=slug、description=「网文方法论·{分类}·{原题}」）+ 原文
content 原样。已存在同名目录 → 覆盖正文但**保留 .disabled 标记**（用户禁用态不被
重跑冲掉）。注意 id 4 slug 避开 TARGETED_INJECT 已占名 `world_building`。

### ② 关键词路由器（新机制，一处实现两处复用）

`harness/skills.py` 新增：

```python
CRAFT_ROUTES: dict[str, tuple[str, ...]] = {
    # skill slug -> 触发关键词（命中任一即候选）
    "prose-battle": ("战", "袭", "刀", "剑", "箭", "盾", "厮杀", "交火", "伏击", "武"),
    "prose-psychology": ("心想", "暗想", "犹豫", "挣扎", "惧", "盘算", "决意", "动摇", "愧"),
    "prose-dialogue": ("谈判", "质问", "对质", "争执", "说服", "议", "答", "宣"),
    "prose-atmosphere": ("夜色", "雨", "雪", "雾", "林", "天色", "氛围", "晨光", "黄昏"),
    # R3：plot-golden-three / prose-opening 不在拍级路由表——归位见裁决 R3
}

def route_skill_injection(root, text: str, pool: tuple[str, ...], *,
                          cap: int = 1, char_cap: int = 8000,
                          user_dir=None) -> str:
    """text 命中 pool 内某 skill 的关键词 → 渲染该 skill 注入块（同 skill_injection
    渲染口径）；多命中取命中词数最多者（cap=1）；无命中/无 skill → ""（零变化）。
    char_cap 是多篇取舍上限，单篇超 cap 仍全量注入、绝不截断（裁决 R2）。"""
```

- 关键词表是**我的拍板**（可按实测调整）；命中判定 = 子串计数。
- cap=1：每拍最多注入一篇（正文拍 prompt 已大，两篇会挤掉 droppable 材料）。

### ③ 正文链注入（场面描写类 5 篇池）

`build_draft_context`：用 `target_beat` 文本（本拍 event+pov+location）跑
`route_skill_injection(root, beat_text, pool=PROSE_POOL)`，PROSE_POOL =
(prose-battle, prose-psychology, prose-dialogue, prose-atmosphere, prose-opening)。
渲染块 `【写作技巧（本篇适用）】` 进 **core 尾部**（永不丢；单篇全量注入不截断——
最长 7575 字 ≈ +3.8K tokens/拍，整章约 +10-15%，可接受）。**prose-opening 例外**
（裁决 R3）：全书 seq≤3 的章无条件注入、不占 cap（与命中篇叠加，仅前 3 章）。
无命中且非开篇章 → 零变化。

### ④ 规划链注入

- `TARGETED_INJECT` 值放宽为 `str | tuple[str, ...]`（str 旧行为逐字不变，既有测试
  原样绿）；`skill_injection` 支持多 skill 顺序渲染（总 char_cap 12K）。
- 映射新增/调整（实现期核对建卡任务键后定稿）：
  - task.auto_master_plan → 追加 plot-design、plot-tropes（既有 master_plan 名保留在首位）
  - task.auto_plan_plots → 追加 plot-outline、plot-foreshadow、plot-climax
  - 建卡任务（draft_character/build_characters 的 task key）→ char-craft 总纲一篇；
    角色专篇（protagonist/supporting/villain/female）**不挂死映射**——build_characters
    按 role_type 用 route_skill_injection 动态选（villain→char-villain 等，映射表
    ROLE_SKILL_ROUTES）。
  - cheat-design → task.auto_master_plan 池（金手指设计属情节规划）
  - world-building-handbook → task.auto_modify_propose 追加（世界观修改时参考）

### ⑤ 测试（TDD）

- route_skill_injection：命中/多命中取最多/无命中零变化/char_cap/禁用 skill 不注入。
- skill_injection 多值：tuple 顺序渲染、str 旧行为字节不变（既有测试全绿即证）。
- build_draft_context：战斗拍 → 【写作技巧】块出现且含 prose-battle 内容；日常拍无命中
  → 与现状字节一致；seq≤3 才入 prose-opening 池。
- 规划链：master_plan 注入含 plot-design 内容；无 skill 目录 → 零变化。
- 转换器：fixture db（3 真 1 垃圾）→ 3 个 SKILL.md 落盘、frontmatter 正确、垃圾过滤、
  重跑保留 .disabled。

## 约束

- 零变化纪律：无 skills / 无命中 → 所有现有测试原样全绿（P5 既定口径延续）。
- 教程内容**原样**进 body，不改写不蒸馏（用户拍板）。
- webdream.db 只读打开；转换器不进运行时链（手动脚本）。
- token 预算：正文链每拍最多 +1 篇（≤8K 字）；规划链每任务 ≤12K 字。

## 留给实现者的

- 关键词表实测微调；转换器是否顺手导出 _handbook_export.json 交叉校验（可选）。

## 建造者检查裁决（2026-12-07，四问全裁——均为我的拍板，用户可推翻）

- **R1 角色专篇路由（Q1）**：role_type 词表钉死 protagonist/major/supporting/daily
  （characters.py 既往裁决「反派无键不挂」不动 schema）。路由改**双通道**：
  role_type 直查（protagonist→char-protagonist、supporting/major→char-supporting）+
  对 requirement/name 文本跑关键词路由（反派/恶役→char-villain、女主/少女→char-female）。
  两通道都未命中 → char-craft 总纲兜底。不发明性别推断维度。
- **R2 char_cap 语义（Q2）**：cap 是**多篇取舍上限**，不是截断刀——单篇超 cap 仍
  **全量注入**（原样转换精神，最长 char-villain 7575 字可接受）；规划链多篇合计超
  char_cap 时**丢尾部低优先级篇**（映射表顺序即优先级），任何情况不截断正文。
  正文链 cap=1 篇全量。②的签名默认值改 char_cap=8000。
- **R3 开篇两篇归位（Q3）**：prose-opening——seq≤3 的章**无条件注入且不占 cap**
  （开篇章额外 +1 篇，全书仅 3 章，token 可控），从 CRAFT_ROUTES 移除其关键词条目；
  plot-golden-three——挂 task.auto_plan_plots 池、**仅当规划卷=第 1 卷**入池
  （调用处知道 vol），从 CRAFT_ROUTES 移除（它不是拍级路由料）。
- **R4 拆章链（Q4）**：接 `task.chapter_beats` 一个点（拍设计是拆章质量核心），
  挂 plot-design 单篇；task.plot_units 本期不接。零变化核查纳入 chapters.py 测试。
