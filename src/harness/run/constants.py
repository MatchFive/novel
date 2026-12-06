"""run 包全局常量（计划附录 C.1 逐字值）。"""

# Agent 循环
MAX_STEPS = 60
MAX_NOOP_STREAK = 6
COOLDOWN_STEPS = 3
MAX_PARALLEL = 6
STEP_PLAN_MAX_STEPS = 12

# token 预算（P1 员工主循环）：累计超线即暂停。
# P46（2026-12-01）：2M → 8M——思考型模型（MiniMax-M3.1 系，思考不可关且计费）
# 单章全链 ~24 万 token，长篇连写 run（18 章级）2M 必中途暂停；8M 仍保失控刹车语义。
# P49（2026-12-05）：8M → 20M——ch22-50 马拉松 run（28 章级+两轮细纲重排）实测 8M 在
# ch28 落地后触线；20M 覆盖 25+ 章余量，刹车语义不变。
# P50（2026-12-07）：20M → 40M——ch22-50 全 50 章落地后触线（20007055），
# 用户批准续跑全书 QA 返修环（global_check fix：ch30/37 情节、ch49 人物、爽点等）。
BUDGET_MAX_TOKENS = 40_000_000

# 观测裁剪
OBS_MAX = 1500
OBS_SOFT_LINE = 240
OBS_HARD_BATCH = 80

# 事件扫描
SCAN_CAP = 2_000_000
WORK_MEMORY_REPLAY = 12

# events.log 轮转
EVENTS_ROTATE_BYTES = 50 * 1024 * 1024
EVENTS_ROTATE_LINES = 50_000

# 瞬时失败标记（命中不熔断，观测加 FAILED-TRANSIENT: 前缀）
TRANSIENT_MARKERS = ("timeout", "timed out", "超时", "connection", "连接", "截断")
