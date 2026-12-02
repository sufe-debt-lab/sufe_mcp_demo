"""Centralized MCP metadata copy and renderers for SUFE intelligence center.

Single place to maintain and tune all model-facing and user-facing text:
tool descriptions, parameter descriptions, handshake instructions, and the
reader-guide resource. Kept separate from data/dedup logic in catalog.py so
copy tuning and production migration stay straightforward.
"""

READER_GUIDE_URI = "sufe://catalog/reader-guide"

# TODO(prod): 此静态资源用于兼容不注入握手 instructions 的宿主（如 pi direct）；
# 生产按灰度决定是否开放，若目标客户端均稳定消费握手 instructions，可省略以缩减协议面。
READER_GUIDE_RESOURCE = {
    "uri": READER_GUIDE_URI,
    "name": "资料使用指南",
    "description": "情报中心开放资料范围、返回字段与筛选边界说明（纯中文）。回答可用资料或筛选能力时可直接读取，无需试查。",
    "mime_type": "text/plain",
}

SERVICE_NAME_CN = "上海财经大学智能情报中心只读检索服务"
# TODO(prod): 生产仅对接真实数据源、无模拟模式，迁移时可移除该常量及 live=False 分支。
OFFLINE_NOTICE = "当前连接使用的是本地模拟数据，并非真实检索结果。"
# TODO(prod): 硬编码了当前未接入的网页模块；第二阶段开放国际组织、宏观指标或正文接口后，
# 须改为随已开放工具动态推导，否则会向模型误报已上线模块仍不可查。
WEB_ONLY_MODULES = "国际组织文献、宏观经济指标库、论文与报告全文预览及自动化报告目前仅在平台网页端提供。"
# TODO(prod): 两处过渡耦合——(1) 因当前后端未做全局去重且 DSH 不向模型发送 outputSchema，
# 只能借工具描述说明单页去重与原始总数的差异，后端上线全局去重后应删去前半句；
# (2) 若生产关闭 reader-guide 资源，须同步移除后半句指引，避免模型去读不存在的资源。
TOOL_GUIDE_POINTER = (
    "返回为单页去重结果，原始总数为上游未去重计数，跨查询或跨页需按记录标识合并。"
    "仅用于具体记录检索；了解资料范围或筛选能力请先读取《资料使用指南》，无需试查。"
)

# Unified per-corpus copy indexed by kind (OCP: add/tune a corpus in one place).
CORPUS_META = {
    "news": {
        "tool": "search_news",
        "label": "国际财经新闻",
        "use": "国际财经新闻（政策动态、市场资讯与事件报道）",
        "caveat": "部分新闻摘要为空",
        # TODO(prod): 仅因当前后端按报道媒体地而非事件发生地筛选才需提醒；
        # 查询层支持区分来源地与事件发生地后须改写，避免误导模型二次过滤。
        "country_description": "国家或地区名称（如“中国”“美国”）。按报道媒体或来源地区筛选，结果可能包含当地媒体对其他地区事件的报道。",
        "description_with_keyword": (
            "按关键词与{scope}分页检索国际财经新闻，返回标题、摘要（可能为空）、发布时间、来源与原文链接。"
            + TOOL_GUIDE_POINTER
        ),
        "description_no_keyword": (
            "按{scope}分页检索国际财经新闻，返回标题、摘要（可能为空）、发布时间、来源与原文链接。暂不支持关键词检索。"
            + TOOL_GUIDE_POINTER
        ),
        "guide_with_keyword": (
            "- 国际财经新闻：支持主题词与时间、地区、已知来源组合筛选。"
            "返回标题、摘要（部分条目为空）、发布时间、媒体来源与原文链接；地区筛选按媒体来源地，事件发生地以标题与摘要为准。"
        ),
        "guide_no_keyword": (
            "- 国际财经新闻：暂不支持主题词筛选，仅支持按发表时间、国家或地区、已知来源分页拉取。"
            "返回标题、摘要（部分条目为空）、发布时间、媒体来源与原文链接；地区筛选按媒体来源地，事件发生地以标题与摘要为准。"
        ),
    },
    "papers": {
        "tool": "search_papers",
        "label": "学术论文",
        "use": "学术论文（期刊题录、摘要与出处信息）",
        "caveat": None,
        "country_description": "国家或地区名称（如“中国”“美国”），最长 64 字符。",
        "description_with_keyword": (
            "按关键词、发表时间、国家或地区与已知来源分页检索学术论文，"
            "返回标题、摘要（不含全文）、期刊、DOI（可能为空）、发表时间与原文链接。"
            + TOOL_GUIDE_POINTER
        ),
        "description_no_keyword": (
            "按{scope}分页检索学术论文，返回标题、摘要（不含全文）、期刊、DOI（可能为空）、发表时间与原文链接。"
            + TOOL_GUIDE_POINTER
        ),
        "guide_with_keyword": (
            "- 学术论文：支持按单个核心词、发表时间、国家或地区、已知来源检索。"
            "仅返回题录、期刊、可空 DOI、原文链接与上游摘要（不含全文），结果已做单页跨源去重并保留其余来源链接。"
        ),
        "guide_no_keyword": (
            "- 学术论文：支持按发表时间、国家或地区、已知来源检索。"
            "仅返回题录、期刊、可空 DOI、原文链接与上游摘要（不含全文），结果已做单页跨源去重并保留其余来源链接。"
        ),
    },
    "thinktanks": {
        "tool": "search_thinktanks",
        "label": "智库与评级报告",
        "use": "智库与评级报告（研究机构与评级机构的公开报告预览）",
        # TODO(prod): 下方关于“截断/200 字预览”的描述依赖当前列表接口现状；
        # 后端扩容摘要或返回结构化 summaryStatus 字段后应移除固定字数写法，避免与真实数据脱节。
        "caveat": "智库摘要可能截断",
        "country_description": "国家或地区名称（如“中国”“美国”），最长 64 字符。",
        "description_with_keyword": (
            "按关键词、发表时间、国家或地区与已知来源分页检索智库与评级机构报告，"
            "返回标题、摘要（列表仅提供预览，可能截断或为空）、机构、发表时间与原文链接。"
            + TOOL_GUIDE_POINTER
        ),
        "description_no_keyword": (
            "按{scope}分页检索智库与评级机构报告，"
            "返回标题、摘要（列表仅提供预览，可能截断或为空）、机构、发表时间与原文链接。"
            + TOOL_GUIDE_POINTER
        ),
        "guide_with_keyword": (
            "- 智库与评级报告：支持按单个核心词、发表时间、国家或地区、已知来源检索。"
            "列表仅提供预览摘要（常见为 200 字截断或为空），核对完整数据与论证需查看原文链接。"
        ),
        "guide_no_keyword": (
            "- 智库与评级报告：支持按发表时间、国家或地区、已知来源检索。"
            "列表仅提供预览摘要（常见为 200 字截断或为空），核对完整数据与论证需查看原文链接。"
        ),
    },
}

TOOL_TO_KIND = {meta["tool"]: kind for kind, meta in CORPUS_META.items()}

FIELD_DESCRIPTIONS = {
    "publishStart": "起始发布时间，格式 YYYY-MM-DDTHH:mm:ss（如 2026-01-01T00:00:00）。",
    "publishEnd": "截止发布时间，格式 YYYY-MM-DDTHH:mm:ss（如 2026-11-28T23:59:59）。",
    # TODO(prod): 当前缺少来源编号查询入口，故限制仅传入已知编号；上线权威来源目录后应改为引导先查来源表。
    "sourceId": "来源编号（正整数），仅在已知确切编号时传入。",
    "page": "页码（1–1000，默认 1）。",
    "size": "每页返回条数（1–20，默认 10）。",
    "keyword": "主题检索词（最长 200 字符），建议传入单个核心检索词，避免用空格拼接多个词。",
}

# TODO(prod): 第 3 条的“单页跨源去重”源于第一阶段无全局去重的妥协，后端全局去重后应简化；
# 第 1、4 条属于面向对话助手的交互约束，若生产同时服务自动化/脚本调用方，可按需裁剪以减少无效约束。
INSTRUCTION_RULES = (
    "仅询问可用资料范围、筛选能力或未接入模块时，直接依据上述说明或读取《资料使用指南》作答，无需发起业务检索。",
    "检索接口仅返回分页题录与摘要（{caveats}），回答应忠实于返回内容，未披露信息不作臆测，核对细节请指向原文链接。",
    "检索时保持单个核心主题词与准确的时间、地区筛选条件；返回结果已做单页跨源去重，未读取全部分页时须如实说明当前检索范围。",
    "向普通用户答复时使用自然中文；除非对方明确询问接口接入或排障，否则不暴露内部工具名与参数名。",
)

GUIDE_SECTION_TITLES = (
    "【开放资料与筛选范围】",
    "【各资料库字段与数据边界】",
    "【未接入模块与检索说明】",
)

GUIDE_GENERAL_TIP = (
    "检索建议使用单个核心词并明确时间范围与地区；接口仅返回分页题录与摘要，引用具体细节请核对原文链接。"
    "仅介绍可用资料与筛选范围时无需发起业务试查，面向普通用户答复时请用自然中文表述，不直接列出内部接口名或英文参数名。"
)


def field_description(kind, field):
    if field == "country":
        return CORPUS_META.get(kind, {}).get("country_description")
    return FIELD_DESCRIPTIONS.get(field)


def tool_description(kind, supports_keyword, filter_labels):
    meta = CORPUS_META.get(kind)
    if not meta:
        return ""
    scope = "、".join(filter_labels) if filter_labels else "发表时间、国家或地区、已知来源"
    template = meta["description_with_keyword"] if supports_keyword else meta["description_no_keyword"]
    return template.format(scope=scope)


def capability_summary(caps, live):
    uses = "；".join(CORPUS_META[c.kind]["use"] for c in caps) or "此次授权暂无可检索的资料"
    common = set.intersection(*(set(c.filter_labels) for c in caps)) if caps else set()
    ordered_common = [f for f in ("发表时间", "国家或地区", "已知来源") if f in common]
    filters = f"均支持按{'、'.join(ordered_common)}筛选。" if ordered_common else ""
    kw_labels = "、".join(c.label for c in caps if c.supports_keyword)
    if kw_labels:
        filters += f"{kw_labels}支持按主题词检索。"
    for cap in caps:
        if not cap.supports_keyword:
            own = "、".join(cap.filter_labels) if cap.filter_labels else "发表时间、国家或地区"
            filters += f"{cap.label}支持按{own}筛选，暂不支持主题关键词检索。"
    return (
        f"{SERVICE_NAME_CN}。本次授权开放 {len(caps)} 类资料：{uses}。{filters}"
        + WEB_ONLY_MODULES
        + ("" if live else OFFLINE_NOTICE)
    )


def instructions(caps, live):
    caveats = ["不含全文"]
    for cap in caps:
        caveat = CORPUS_META[cap.kind].get("caveat")
        if caveat:
            caveats.append(caveat)
    rendered_rules = [rule.format(caveats="；".join(caveats)) for rule in INSTRUCTION_RULES]
    return "\n".join([capability_summary(caps, live), *rendered_rules])


def reader_guide(caps, live):
    sections = [
        GUIDE_SECTION_TITLES[0],
        capability_summary(caps, live),
        "",
        GUIDE_SECTION_TITLES[1],
    ]
    for cap in caps:
        meta = CORPUS_META[cap.kind]
        sections.append(meta["guide_with_keyword"] if cap.supports_keyword else meta["guide_no_keyword"])
    sections.extend(
        [
            "",
            GUIDE_SECTION_TITLES[2],
            f"- 网页端专属模块：{WEB_ONLY_MODULES}",
            f"- {GUIDE_GENERAL_TIP}",
        ]
    )
    return "\n".join(sections)
