# 来源：AI 味 detect() 18 条规则的 golden 测试（d:/project/local_dream/.superpowers/sdd/
# 2026-11-13-p3-writing-pipeline/task-2-brief.md；样例为自造短句，断言值均由规则定义推导）
"""harness.writing.flavor 的 golden 测试：18 条规则命中 / 只报不改 / 引号内不判 / 误杀防线 / 分数对拍。"""
import pytest

from harness.writing import flavor

RULE_NAMES_EXPECTED = [
    "否定对偶", "否定对仗短句", "二元并置", "同构递进", "动作套话", "空泛副词", "弱化副词",
    "书面套词", "总结升华", "能力宣告", "过渡套话", "工程词泄漏", "格式残留",
    "短句金句化", "字数对不上", "字数元描述", "编号枚举",
    "短句独段", "比喻堆叠", "机械复读", "句长过匀", "段落复读", "对白工程指称",
    "对白对称癖",
]

# 每条规则一条自造样例（必命中该规则；允许顺带命中别的规则）
SAMPLES: dict[str, str] = {
    "否定对偶": "这不是结局，是另一个开始。",
    "否定对仗短句": "手按在剑柄上，没拔，也没松。",
    "二元并置": "她是那么温柔，那么安静。",
    "同构递进": "风越刮越大，越吹越急。",
    "动作套话": "他深吸一口气，重新站起来。",
    "空泛副词": "他极其冷静地看着这一切。",
    "弱化副词": "她缓缓转过身去。",
    "书面套词": "月色恍若流水。",
    "总结升华": "她知道，真正的较量才刚刚开始。",
    "能力宣告": "这是他老本行，干这行他熟。",
    "过渡套话": "总而言之，这一局他赢了。",
    "短句金句化": "不是感激。是算账。那眼神他认得。",
    "字数对不上": "他盯着「炭窑能抵」这三个字，半晌没说话。",
    "字数元描述": "他写下三个字，折好纸条。",
    "编号枚举": "第一个念头还没落下，第二个念头又冒了出来。",
    "短句独段": "烫。\n字灭了。\n他转身走了。\n夜还长。",
    "比喻堆叠": "他跑得像风，站得像松，卧得像弓，坐得像钟。",
    "机械复读": "他揉太阳穴。太阳穴突突地跳。他按住太阳穴，太阳穴还是疼。",
    "句长过匀": ("他推开那扇斑驳的木门走了进去。她合上那本厚重的旧书坐了下来。"
                 "风穿过空旷的庭院吹动衣角。雨敲打着青石板路渐渐停息。远处传来悠长的钟声回荡山间。"),
    "段落复读": "他敲了敲门，等了许久无人应答。廊下的风冷得刺骨。他敲了敲门，等了许久无人应答。",
    "工程词泄漏": "按照细纲的安排，这里本该有个爽点，他却只觉得疲惫。",
    "格式残留": "他推开那扇门，看见桌上放着**一封没有署名的信**，信封已经泛黄。",
    "对白工程指称": "“原主的文书压了两个月。”她说。",
    "对白对称癖": "“不是我怕，是他欺人太甚。”他顿了顿，“没退，也没躲。”",
}


def test_constants():
    assert flavor.THRESHOLD == 6.0
    assert flavor.rule_names() == RULE_NAMES_EXPECTED
    assert len(flavor._SCORE_ONLY) == 12
    assert len(flavor._SKIP_IN_QUOTE) == 6
    assert len(flavor.LEGIT_SAMPLES) == 5


@pytest.mark.parametrize("rule", flavor.rule_names())
def test_detect_each_rule_hits(rule):
    # 每条例句必命中对应规则
    report = flavor.detect(SAMPLES[rule])
    assert rule in {h.rule for h in report.hits}


def test_score_only_rules_not_in_targets():
    # 11 条只报不改：命中照计数，但一律不进定点改写名单
    for rule in flavor._SCORE_ONLY:
        report = flavor.detect(SAMPLES[rule])
        hits = [h for h in report.hits if h.rule == rule]
        assert hits, f"{rule} 样例未命中"
        assert all(h.score_only for h in hits)
        assert report.score > 0
        assert report.targets() == []


def test_serious_requires_actionable_hit():
    # 分数超阈值但全是只报不改 → 不算 serious
    text = "他缓缓走着，又缓缓停下，缓缓转身，缓缓坐下，缓缓点头。"
    report = flavor.detect(text)
    assert report.score >= flavor.THRESHOLD
    assert all(h.score_only for h in report.hits)
    assert report.serious is False


def test_serious_true_with_actionable_hit():
    text = "他深吸一口气。" * 30  # 30 处动作套话 ×0.5，超阈值且可改写
    report = flavor.detect(text)
    assert report.serious is True
    assert len(report.targets()) >= 1


def test_legit_samples_never_hit_by_actionable_rules():
    # 误杀防线（附录 D.3）：可改写规则不命中任何合法样本
    actionable = set(flavor.rule_names()) - set(flavor._SCORE_ONLY)
    assert len(actionable) == 12
    for sample in flavor.LEGIT_SAMPLES:
        report = flavor.detect(sample)
        bad = [h.rule for h in report.hits if h.rule in actionable]
        assert bad == []


def test_negative_parallel_short_clause_boundaries():
    """B26：旁白「没拔，也没松」「没笑，也没恼」命中且可改写；对白与长句不误伤。"""
    for bad in ("手按在剑柄上，没拔，也没松。", "她没笑，也没恼。"):
        hits = [h for h in flavor.detect(bad).hits if h.rule == "否定对仗短句"]
        assert hits, bad
        assert all(not h.score_only for h in hits)
    for ok in ("“没哭，也没闹，这孩子真乖。”",
               "“我没说不认，也没认。”",
               "他没有拔剑，也没有退后一步。"):
        assert "否定对仗短句" not in {h.rule for h in flavor.detect(ok).hits}, ok


def test_dialogue_jargon_yuanzhu_flagged_only_in_quotes():
    """B27：角色对白冒出细纲用语「原主」→ 命中可改写；魂穿主角旁白/内心称「原主」不判。"""
    bad = "“原主的文书压了两个月。”瑟洛薇站在他侧后，“没人来领。”"
    hits = [h for h in flavor.detect(bad).hits if h.rule == "对白工程指称"]
    assert hits and all(not h.score_only for h in hits)
    ok = "陆沉舟低头看着这具年轻的身体，不知道原主还留下多少麻烦。"
    assert "对白工程指称" not in {h.rule for h in flavor.detect(ok).hits}


def test_dialogue_parallel_habit_needs_two_in_quotes():
    """B28：对白单发「不是A，是B」/「没X，也没Y」不误杀；同章对白对仗成癖（≥2 处）点名。"""
    single = "“我不是不想去，是去不了。”他把碗往桌上一放，“家里那摊子事你也看见了。”"
    assert "对白对称癖" not in {h.rule for h in flavor.detect(single).hits}
    habit = "“不是我怕，是他欺人太甚。”他顿了顿，“没退，也没躲。”"
    hits = [h for h in flavor.detect(habit).hits if h.rule == "对白对称癖"]
    assert hits and all(h.score_only for h in hits)


def test_skip_in_quote_rules():
    # 4 条引号内不判：包进「」后该规则不再命中
    for rule in flavor._SKIP_IN_QUOTE:
        quoted = f"「{SAMPLES[rule].strip()}」"
        assert rule not in {h.rule for h in flavor.detect(quoted).hits}
    # 不在白名单的规则引号内照判
    assert "动作套话" in {h.rule for h in flavor.detect("「他深吸一口气。」").hits}


def test_score_math():
    # 手工对拍：动作套话 0.5 + 弱化副词 0.2，Σweight/字数×1000 保留 1 位
    text = "他深吸一口气，又缓缓坐下。"
    assert len(text) == 13
    report = flavor.detect(text)
    assert report.score == round((0.5 + 0.2) / 13 * 1000, 1) == 53.8


def test_empty_text():
    report = flavor.detect("")
    assert report.score == 0.0
    assert report.hits == []
    assert report.serious is False


def test_targets_dedup_and_cap():
    # 同规则同原句多处命中：计数全保留，定点目标去重
    report = flavor.detect("他深吸一口气。他又深吸一口气。")
    assert len([h for h in report.hits if h.rule == "动作套话"]) == 2
    targets = report.targets()
    assert len(targets) == 1
    # 封顶 n：25 条例句各命中一次（quote 互不相同）→ 可改写命中 25 条，targets 只给 20 条
    words = ["温柔", "安静", "从容", "坚定", "淡然", "专注", "轻盈", "沉稳",
             "清冷", "炽热", "决绝", "坦荡", "谨慎", "敏捷", "耐心", "固执",
             "洒脱", "警觉", "贪婪", "疲惫", "木讷", "敏锐", "憨厚", "孤傲", "虔诚"]
    long_report = flavor.detect("".join(f"她那么{w}，那么动人。" for w in words))
    assert len([h for h in long_report.hits if h.rule == "二元并置"]) == 25
    assert len(long_report.targets()) == 20
    assert len(long_report.targets(n=5)) == 5


def test_flavor_brief_format():
    text = "夜色很深。他深吸一口气，转身走进巷子里。"
    report = flavor.detect(text)
    out = flavor.flavor_brief(text, report.targets())
    assert out.startswith("1. 原文「深吸一口气」")
    assert "（上文…夜色很深。他｜下文，转身走进巷子里。…）" in out
    assert "｜判定：动作套话——" in out
    assert "｜处理：" in out


def test_flavor_brief_truncates_long_quote():
    long_quote = "长" * 50
    hit = flavor.FlavorHit(rule="测试", weight=1.0, quote=long_quote,
                           analysis="因为", fix="改法", score_only=False,
                           start=2, end=2 + len(long_quote))
    out = flavor.flavor_brief("前缀" + long_quote + "后缀", [hit])
    assert out.startswith(f"1. 原文「{'长' * 40}…」")


# ---------------------------------------------------------------- P58：开源方案调研落地

def test_short_run_exempts_dialogue():
    """oh-story-claudecode 纪律：紧张对白里的连续短句是好笔法，不是「金句化」。
    外部审核盛赞的「谁抖了？／没抖，我看错了。」不得再被误判。"""
    text = "瑟琳抱着卷宗，指节压得发白。\n“谁抖了？”\n“没抖，我看错了。”\n“那就好。”\n他没再追问。"
    hits = [h for h in flavor.detect(text).hits if h.rule == "短句金句化"]
    assert hits == []
    # 旁白里的连续短句仍照判
    narration = "不是感激。是算账。那眼神他认得。"
    assert "短句金句化" in {h.rule for h in flavor.detect(narration).hits}


def test_paragraph_repeat_catches_cross_paragraph_and_adjacent():
    """跨段复述同一整句（P57 过细细纲导致同一信息写两遍）→ 命中可改写的段落复读。"""
    s = "文书司只要一个随行的抄录员"
    text = f"“{s}。”陈既明把那枚铜印推了回去。\n\n院外传来两声梆子响。\n\n“{s}。”他重复了一遍。"
    rep = flavor.detect(text)
    hits = [h for h in rep.hits if h.rule == "段落复读"]
    assert len(hits) == 1
    assert hits[0].score_only is False
    # 紧邻整句复读
    adj = "他站在廊下停住了脚步。他站在廊下停住了脚步。风从巷口灌进来。"
    assert "段落复读" in {h.rule for h in flavor.detect(adj).hits}
    # 短称呼/短句复读不误报（<10 实义字）
    short = "他点头。好。她转身。好。"
    assert "段落复读" not in {h.rule for h in flavor.detect(short).hits}


def test_engineering_leak_ignores_dialogue():
    """细纲/伏笔/本章等工程词漏进旁白即报；对白里聊「这局人设」不判。"""
    assert "工程词泄漏" in {h.rule for h in flavor.detect("这里埋下一个伏笔。").hits}
    assert "工程词泄漏" not in {h.rule for h in flavor.detect("“他就是这种人设，改不了。”她说。").hits}


@pytest.mark.parametrize("phrase", [
    "指尖泛白", "心跳漏了一拍", "眼中闪过一丝冷意", "那一刻他终于意识到",
    "嘴角勾起一抹弧度", "时间仿佛静止", "他不由得后退半步",
])
def test_novel_humanize_cliches_hit_action_phrase(phrase):
    """novel-humanize 小说模板句黑名单：旁白里的高频套话并入动作套话。"""
    report = flavor.detect(f"雨敲着窗棂，他{phrase}，半晌没出声。")
    assert "动作套话" in {h.rule for h in report.hits}
