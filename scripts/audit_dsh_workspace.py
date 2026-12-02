#!/usr/bin/env python3
"""Lightweight audit tool for DSH v4 sessions in one evaluation workspace.

Reads ~/.dsh/sessions/*/*/session.v4.jsonl.zstd for the given workspace and checks:
- business tool calls, 429/error counts, and non-SUFE tool spillover (bash/web_fetch/etc.)
- exact citation URL matching against tool results in the same session
- technical marker leaks and English sentence openers
- overlapping session time windows (to catch concurrent rate-limit contamination)

Compatible with Python 3.9+ (uses stdlib compression.zstd on 3.14+, falling back
to the zstandard package or the `zstd` CLI).
"""

import argparse
import html
import ipaddress
import json
import re
import subprocess
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

BUSINESS_TOOLS = {"search_news", "search_papers", "search_thinktanks"}
RESOURCE_TOOLS = {"read_mcp_resource", "list_mcp_resources", "list_mcp_resource_templates"}
TECH_MARKERS = (
    "search_news", "search_papers", "search_thinktanks",
    "publishStart", "publishEnd", "sourceId",
    "duplicatesMerged", "uniqueReturned", "appliedFilters",
    "hasMore", "inputSchema", "sufe://", "mcp__",
)
URL_RE = re.compile(r"""https?://[^\s<>"'\x60\[\]（）【】《》。，、；：！？\u4e00-\u9fff]+""")


def read_zstd_lines(path):
    """Yield lines from a .zstd file across Python versions."""
    try:
        from compression import zstd as std_zstd  # Python 3.14+
    except ImportError:
        std_zstd = None
    if std_zstd is not None:
        with std_zstd.open(path, "rt", encoding="utf-8") as fh:
            yield from fh
        return

    try:
        import zstandard  # optional third-party package
    except ImportError:
        zstandard = None
    if zstandard is not None:
        with path.open("rb") as raw, zstandard.ZstdDecompressor().stream_reader(raw) as reader:
            for line in reader.read().decode("utf-8").splitlines():
                yield line
        return

    try:
        proc = subprocess.run(
            ["zstd", "-dc", str(path)],
            capture_output=True,
            text=True,
            check=True,
        )
    except FileNotFoundError as exc:
        raise RuntimeError(
            "Unable to read .zstd logs: use Python 3.14+, `pip install zstandard`, or install the `zstd` CLI."
        ) from exc
    yield from proc.stdout.splitlines()


def visible_text(blocks):
    return "\n".join(b["text"] for b in blocks if b.get("type") == "text" and isinstance(b.get("text"), str))


def is_public_url(value):
    if not isinstance(value, str):
        return False
    try:
        u = urlsplit(value)
        host = u.hostname or ""
        if u.scheme not in {"https", "http"} or u.username or u.password or "." not in host:
            return False
        if host.endswith((".local", ".localhost")):
            return False
        try:
            if not ipaddress.ip_address(host).is_global:
                return False
        except ValueError:
            pass
        return not re.search(r"(?:^|&)(?:token|access_token|api[_-]?key|signature|password)=", u.query, re.I)
    except ValueError:
        return False


def extract_urls(text):
    urls = []
    for match in URL_RE.finditer(text):
        url = html.unescape(match.group()).rstrip(".,;:!?*")
        while url.endswith(")") and url.count(")") > url.count("("):
            url = url[:-1]
        if is_public_url(url) and url not in urls:
            urls.append(url)
    return urls


def parse_json_dict(raw):
    if isinstance(raw, dict):
        return raw
    try:
        val = json.loads(raw)
    except (TypeError, ValueError):
        return {}
    return val if isinstance(val, dict) else {}


def audit_session(events):
    header, *rest = events
    # Keep only the first tool/result per callId (later events are compaction replacements).
    first_result = {}
    for ev in rest:
        if ev.get("type") == "tool/result":
            cid = ev["data"]["message"]["toolCallId"]
            first_result.setdefault(cid, ev)

    returned_urls = defaultdict(list)
    business_calls = 0
    business_errors = 0
    rate_limited = 0
    resource_calls = 0
    other_tools = Counter()
    call_times = []
    routes = set()
    titles = []
    presets = []
    last_user_seq = 0
    answers = []

    for ev in rest:
        kind = ev.get("type")
        data = ev.get("data", {})
        if kind == "agent-preset/selected":
            presets.append(data.get("agentPreset"))
        elif kind == "session/title":
            titles.append(data.get("title"))
        elif kind == "user/message" and data.get("source", {}).get("kind") == "user":
            last_user_seq = ev["seq"]
        elif kind == "assistant/message":
            msg = data.get("message", {})
            src = msg.get("source", {})
            if src.get("provider") or src.get("model"):
                routes.add(f"{src.get('provider')}/{src.get('model')}")
            answers.append((ev["seq"], visible_text(msg.get("content", []))))
        elif kind == "tool/call":
            name = data.get("name", "")
            short = name.split("__")[-1]
            res_ev = first_result.get(data.get("callId"))
            msg = res_ev["data"]["message"] if res_ev else {}
            text = visible_text(msg.get("content", []))
            ok = (not msg.get("isError", False)) if res_ev else None
            if ev.get("time"):
                call_times.append(ev["time"])
            if res_ev and res_ev.get("time"):
                call_times.append(res_ev["time"])

            if name.startswith("mcp__") and short in BUSINESS_TOOLS:
                business_calls += 1
                if ok is False:
                    business_errors += 1
                    if "限流" in text or "429" in text:
                        rate_limited += 1
                page = parse_json_dict(text)
                for item in page.get("items") or []:
                    if not isinstance(item, dict):
                        continue
                    for url in [item.get("url"), *(item.get("alternateUrls") or [])]:
                        if is_public_url(url):
                            returned_urls[url].append(ev["seq"])
            elif name in RESOURCE_TOOLS:
                resource_calls += 1
            else:
                other_tools[name] += 1

    final_seq, body = answers[-1] if answers and answers[-1][0] > last_user_seq else (None, "")
    plain = URL_RE.sub("", body)
    cited = extract_urls(body)
    unmatched = [
        url for url in cited
        if not any(last_user_seq < seq < final_seq for seq in returned_urls.get(url, ()))
    ]

    return {
        "session_id": header.get("id"),
        "created": header.get("createdAt"),
        "title": titles[-1] if titles else "(untitled)",
        "preset": presets[-1] if presets else header.get("agentPreset"),
        "routes": sorted(routes),
        "start_ms": min(call_times) if call_times else None,
        "end_ms": max(call_times) if call_times else None,
        "business_calls": business_calls,
        "business_errors": business_errors,
        "rate_limited": rate_limited,
        "resource_calls": resource_calls,
        "other_tools": dict(other_tools),
        "citations_total": len(cited),
        "citations_matched": len(cited) - len(unmatched),
        "unmatched_urls": unmatched,
        "tech_markers": [m for m in TECH_MARKERS if m in plain],
        "english_opener": bool(re.match(r"^[*#\s]*[A-Za-z]+(?:['’][A-Za-z]+)?\s+[A-Za-z]+", body)),
    }


def find_overlaps(sessions):
    overlaps = []
    for i, a in enumerate(sessions):
        for j in range(i + 1, len(sessions)):
            b = sessions[j]
            if not (a["start_ms"] and a["end_ms"] and b["start_ms"] and b["end_ms"]):
                continue
            start = max(a["start_ms"], b["start_ms"])
            end = min(a["end_ms"], b["end_ms"])
            if start < end:
                overlaps.append({
                    "a": a["title"],
                    "b": b["title"],
                    "overlap_seconds": round((end - start) / 1000.0, 1),
                })
    return overlaps


def audit_workspace(workspace, root):
    sessions = []
    for path in sorted(root.glob("*/*/session.v4.jsonl.zstd")):
        lines = read_zstd_lines(path)
        first = next(lines, "")
        if not first:
            continue
        header = json.loads(first)
        cwd = header.get("cwd", "")
        try:
            matched = Path(cwd).resolve() == workspace
        except OSError:
            matched = False
        if not matched:
            continue
        events = [header, *(json.loads(line) for line in lines if line.strip())]
        sessions.append(audit_session(events))
    return sorted(sessions, key=lambda s: s["created"] or "")


def fmt_ts(ms):
    return datetime.fromtimestamp(ms / 1000.0).strftime("%H:%M:%S") if ms else "-"


def print_report(workspace_name, sessions, overlaps):
    print(f"Workspace: {workspace_name} ({len(sessions)} sessions)")
    print("-" * 96)
    for idx, s in enumerate(sessions, 1):
        window = f"{fmt_ts(s['start_ms'])}-{fmt_ts(s['end_ms'])}"
        cite = f"{s['citations_matched']}/{s['citations_total']}"
        flags = []
        if s["business_errors"]:
            flags.append(f"err={s['business_errors']}(429={s['rate_limited']})")
        if s["other_tools"]:
            flags.append("other=" + ",".join(f"{k}:{v}" for k, v in s["other_tools"].items()))
        if s["tech_markers"]:
            flags.append("markers=" + ",".join(s["tech_markers"]))
        if s["english_opener"]:
            flags.append("en-opener")
        flag_str = f" | {' ; '.join(flags)}" if flags else ""
        print(
            f"[{idx:02d}] {s['title']} | {window} | biz={s['business_calls']} res={s['resource_calls']} "
            f"| cites={cite} | {','.join(s['routes']) or '-'}{flag_str}"
        )
        for bad_url in s["unmatched_urls"]:
            print(f"     UNMATCHED URL: {bad_url}")

    total_biz = sum(s["business_calls"] for s in sessions)
    total_err = sum(s["business_errors"] for s in sessions)
    total_429 = sum(s["rate_limited"] for s in sessions)
    total_cites = sum(s["citations_total"] for s in sessions)
    matched_cites = sum(s["citations_matched"] for s in sessions)
    print("-" * 96)
    print(
        f"Summary: sessions={len(sessions)}, biz={total_biz}, errors={total_err} (429={total_429}), "
        f"citations={matched_cites}/{total_cites}, overlaps={len(overlaps)}"
    )
    if overlaps:
        print("WARNING: overlapping session windows detected (may cause concurrent 429 rate limits):")
        for ov in overlaps:
            print(f"  - {ov['a']} <-> {ov['b']} ({ov['overlap_seconds']}s)")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path, help="Evaluation workspace directory")
    parser.add_argument("--root", type=Path, default=Path.home() / ".dsh" / "sessions", help="DSH sessions root")
    parser.add_argument("--json", dest="json_out", type=Path, help="Optional path to write compact JSON summary")
    args = parser.parse_args()

    workspace = args.workspace.resolve(strict=True)
    sessions = audit_workspace(workspace, args.root)
    overlaps = find_overlaps(sessions)
    print_report(workspace.name, sessions, overlaps)

    if args.json_out:
        payload = {
            "workspace_name": workspace.name,
            "host": "DSH",
            "sessions": sessions,
            "overlaps": overlaps,
        }
        args.json_out.parent.mkdir(parents=True, exist_ok=True)
        args.json_out.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(f"Compact summary written to {args.json_out}")


if __name__ == "__main__":
    main()
