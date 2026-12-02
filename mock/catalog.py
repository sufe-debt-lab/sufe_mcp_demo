"""Production-portable data contract for SUFE MCP: capabilities, validation, dedup, and pagination."""

import copy
from dataclasses import dataclass
from datetime import datetime
import re

from metadata import CORPUS_META, TOOL_TO_KIND, field_description, tool_description

KINDS = TOOL_TO_KIND

_PUNCT_RE = re.compile(r"[\s\-—–_:：,，.。;；!！?？()（）\[\]【】《》\"'“”‘’·•/\\]+")
_DOI_PREFIX_RE = re.compile(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", re.IGNORECASE)
_DATETIME_RE = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")


@dataclass(frozen=True)
class ToolCapability:
    name: str
    kind: str
    label: str
    supports_keyword: bool
    filter_labels: tuple[str, ...]
    input_schema: dict
    description: str


def normalize_key(value):
    if not isinstance(value, str):
        return ""
    return _PUNCT_RE.sub("", value.strip()).casefold()


def validate_datetime_range(arguments):
    start, end = arguments.get("publishStart"), arguments.get("publishEnd")
    for field, value in (("publishStart", start), ("publishEnd", end)):
        if value is None:
            continue
        try:
            if not isinstance(value, str) or not _DATETIME_RE.fullmatch(value):
                raise ValueError
            datetime.fromisoformat(value)
        except ValueError:
            return (
                f"{field} 格式无效（收到 {value!r}），需要 YYYY-MM-DDTHH:mm:ss，"
                "例如 2026-01-01T00:00:00。"
            )
    if start and end and start > end:
        return "publishStart 必须早于或等于 publishEnd。"
    return None


def enrich_input_schema(kind, raw_schema):
    """Preserve every upstream constraint verbatim while filling missing field descriptions."""
    schema = copy.deepcopy(raw_schema)
    props = schema.get("properties")
    if not isinstance(props, dict):
        return schema
    for field, prop in props.items():
        if not isinstance(prop, dict):
            continue
        desc = field_description(kind, field)
        if desc and (
            not prop.get("description")
            or prop.get("description") == "YYYY-MM-DDTHH:mm:ss"
        ):
            prop["description"] = desc
    return schema


def _extract_filter_labels(prop_names):
    parts = []
    if {"publishStart", "publishEnd"} <= prop_names:
        parts.append("发表时间")
    if "country" in prop_names:
        parts.append("国家或地区")
    if "sourceId" in prop_names:
        parts.append("已知来源")
    return tuple(parts)


def parse_capabilities(specs):
    """Parse upstream tool specs once at the boundary into immutable ToolCapability entries."""
    caps = []
    for spec in specs:
        name = spec.get("name")
        if name not in KINDS:
            continue
        kind = KINDS[name]
        schema = enrich_input_schema(kind, spec.get("inputSchema", {}))
        props = schema.get("properties")
        prop_names = set(props) if isinstance(props, dict) else set()
        supports_keyword = "keyword" in prop_names
        filter_labels = _extract_filter_labels(prop_names)
        desc = tool_description(kind, supports_keyword, filter_labels) or spec.get("description", "")
        caps.append(
            ToolCapability(
                name=name,
                kind=kind,
                label=CORPUS_META[kind]["label"],
                supports_keyword=supports_keyword,
                filter_labels=filter_labels,
                input_schema=schema,
                description=desc,
            )
        )
    return caps


def _normalize_doi(value):
    if not isinstance(value, str):
        return None
    cleaned = _DOI_PREFIX_RE.sub("", value.strip()).strip().casefold()
    return cleaned or None


def _is_http_url(value):
    return isinstance(value, str) and value.startswith(("http://", "https://"))


def _dedup_fallback_key(kind, item):
    """Conservative fallback key when DOI is absent; requires non-empty venue/source."""
    title = normalize_key(item.get("title"))
    if not title:
        return None
    if kind == "papers":
        venue = normalize_key(item.get("journal") or item.get("source"))
        return ("papers", title, venue) if venue else None
    if kind == "thinktanks":
        venue = normalize_key(item.get("institution") or item.get("source"))
        return ("thinktanks", title, venue) if venue else None
    day = str(item.get("publishTime") or "")[:10]
    source = normalize_key(item.get("source"))
    return ("news", title, day, source) if (day and source) else None


def _completeness_score(item):
    text = item.get("abstract") or item.get("summary") or ""
    return (
        len(text.strip()) if isinstance(text, str) else 0,
        1 if _normalize_doi(item.get("doi")) else 0,
        1 if _is_http_url(item.get("url")) else 0,
        1 if item.get("authors") or item.get("author") else 0,
    )


def _merge_duplicate(primary, secondary):
    """Fill non-conflicting missing metadata on primary from secondary and keep alternateUrls."""
    merged = dict(primary)
    if not _normalize_doi(merged.get("doi")) and _normalize_doi(secondary.get("doi")):
        merged["doi"] = secondary["doi"]
    if not _is_http_url(merged.get("url")) and _is_http_url(secondary.get("url")):
        merged["url"] = secondary["url"]
    for field in ("authors", "author", "journal", "institution", "source", "sourceId"):
        cur = merged.get(field)
        cand = secondary.get(field)
        if (cur is None or cur == "" or cur == []) and cand not in (None, "", []):
            merged[field] = cand
    alts = []
    for candidate in (
        *(merged.get("alternateUrls") or []),
        secondary.get("url"),
        *(secondary.get("alternateUrls") or []),
    ):
        if (
            _is_http_url(candidate)
            and candidate != merged.get("url")
            and candidate not in alts
        ):
            alts.append(candidate)
    if alts:
        merged["alternateUrls"] = alts
    return merged


def deduplicate_items(kind, items):
    """Merge cross-source duplicates on the current page: DOI first, never merge conflicting DOIs."""
    dois_by_fallback = {}
    for row in items:
        doi = _normalize_doi(row.get("doi"))
        fkey = _dedup_fallback_key(kind, row)
        if doi and fkey is not None:
            dois_by_fallback.setdefault(fkey, set()).add(doi)
    ambiguous_fallbacks = {fkey for fkey, dois in dois_by_fallback.items() if len(dois) >= 2}

    merged = []
    index_by_doi = {}
    index_by_fallback = {}
    duplicates = 0
    for row in items:
        doi = _normalize_doi(row.get("doi"))
        fkey = _dedup_fallback_key(kind, row)
        pos = None
        if doi and doi in index_by_doi:
            pos = index_by_doi[doi]
        elif fkey is not None and fkey not in ambiguous_fallbacks and fkey in index_by_fallback:
            pos = index_by_fallback[fkey]
        if pos is None:
            item = dict(row)
            pos = len(merged)
            merged.append(item)
            if doi:
                index_by_doi[doi] = pos
            if fkey is not None and fkey not in ambiguous_fallbacks and fkey not in index_by_fallback:
                index_by_fallback[fkey] = pos
            continue

        duplicates += 1
        existing = merged[pos]
        if _completeness_score(row) > _completeness_score(existing):
            primary, secondary = row, existing
        else:
            primary, secondary = existing, row
        combined = _merge_duplicate(primary, secondary)
        merged[pos] = combined
        combined_doi = _normalize_doi(combined.get("doi"))
        if combined_doi:
            index_by_doi[combined_doi] = pos
        if fkey is not None and fkey not in ambiguous_fallbacks and fkey not in index_by_fallback:
            index_by_fallback[fkey] = pos
    return merged, duplicates


def build_applied_filters(arguments, page, size):
    # TODO(prod): 代理层无法获取数据库真实执行条件，只能复写入参；
    # 生产应由查询层回显真实生效筛选（含默认排序与隐式条件），避免入参与执行口径脱节。
    applied = {}
    for key in ("keyword", "country", "publishStart", "publishEnd", "sourceId"):
        if key in arguments and arguments[key] is not None:
            applied[key] = arguments[key]
    applied["page"] = page
    applied["size"] = size
    return applied


def build_output_schema():
    """JSON Schema 2020-12 for standard paginated search tool structuredContent."""
    nullable_str = {"type": ["string", "null"]}
    return {
        "type": "object",
        "required": [
            "appliedFilters",
            "total",
            "page",
            "size",
            "hasMore",
            "duplicatesMerged",
            "items",
        ],
        "properties": {
            "appliedFilters": {
                "type": "object",
                "description": "本次查询生效筛选条件与分页参数。",
                "required": ["page", "size"],
                "properties": {
                    "keyword": nullable_str,
                    "country": nullable_str,
                    "publishStart": nullable_str,
                    "publishEnd": nullable_str,
                    "sourceId": {"type": ["integer", "null"]},
                    "page": {"type": "integer", "minimum": 0},
                    "size": {"type": "integer", "minimum": 0},
                },
                "additionalProperties": True,
            },
            "total": {
                "type": "integer",
                "minimum": 0,
                "description": "上游接口未去重的原始匹配总条数。",
            },
            "page": {"type": "integer", "minimum": 0, "description": "当前页码（从 1 开始）。"},
            "size": {"type": "integer", "minimum": 0, "description": "本页请求条数上限。"},
            "hasMore": {"type": "boolean", "description": "按原始分页计算，后面是否仍有未读取分页。"},
            "duplicatesMerged": {
                "type": "integer",
                "minimum": 0,
                "description": "本页内合并掉的跨源重复条数（仅限单页去重）。",
            },
            "items": {
                "type": "array",
                "description": "本页单页去重后的记录列表；跨多次查询或跨页结果需按 id 或 doi 合并计数。",
                "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": ["string", "integer", "null"]},
                        "title": nullable_str,
                        "summary": nullable_str,
                        "abstract": nullable_str,
                        "doi": nullable_str,
                        "url": nullable_str,
                        "alternateUrls": {"type": "array", "items": {"type": "string"}},
                        "source": nullable_str,
                        "sourceId": {"type": ["integer", "null"]},
                        "journal": nullable_str,
                        "institution": nullable_str,
                        "country": nullable_str,
                        "publishTime": nullable_str,
                    },
                    "additionalProperties": True,
                },
            },
        },
        "additionalProperties": False,
    }


def build_result_envelope(cap, arguments, page_data):
    """Build a standard paginated search response with single-page deduplication only."""
    # TODO(prod): 单页去重是第一阶段零改库的过渡方案，会导致未去重 total 与去重后 items 口径分裂；
    # 后端在入库/检索层实现全局去重后，可移除单页去重调用及 duplicatesMerged 过渡字段。
    raw_items = page_data["items"]
    total = page_data["total"]
    page = page_data["page"]
    size = page_data["size"]
    items, duplicates = deduplicate_items(cap.kind, raw_items)
    has_more = (page - 1) * size + len(raw_items) < total if page > 0 and size > 0 else False
    return {
        "appliedFilters": build_applied_filters(arguments, page, size),
        "total": total,
        "page": page,
        "size": size,
        "hasMore": has_more,
        "duplicatesMerged": duplicates,
        "items": items,
    }
