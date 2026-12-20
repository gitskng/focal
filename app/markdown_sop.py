from __future__ import annotations

import html
import re
from pathlib import Path
from typing import Any

from .db import get_paths

SLUG_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}$|^_[a-zA-Z0-9][a-zA-Z0-9_-]{0,80}$")
PCR_CALC_COMMENT_RE = re.compile(r"<!--\s*(?:calculator:\s*)?pcr_cycles\s*-->", re.IGNORECASE)

# Matches e.g. "1 hr 30 min", "15 min", "45 sec", "2.5 hr", "[10m]", "(30s)"
COMPOUND_TIME_RE = re.compile(
    r"(?P<hr>\d+(?:\.\d+)?)\s*(?:hours?|hrs?|hr)\s*(?:(?P<min>\d+(?:\.\d+)?)\s*(?:minutes?|mins?|min))?",
    re.IGNORECASE,
)
SINGLE_TIME_RE = re.compile(
    r"(?<![A-Za-z0-9/])(?P<val>\d+(?:\.\d+)?)\s*(?P<unit>minutes?|mins?|min|seconds?|secs?|sec)\b"
    r"|\[(?P<bval>\d+(?:\.\d+)?)(?P<bunit>[hms])\]",
    re.IGNORECASE,
)

CALC_COL_RE = re.compile(r"(1\s*x|per\s*sample|per\s*rxn|per\s*reaction|per\s*1x|µl\s*/\s*rxn|ul\s*/\s*rxn)", re.IGNORECASE)
OVERAGE_COMMENT_RE = re.compile(r"<!--\s*(?:calculator:\s*)?overage\s*=\s*(\d+(?:\.\d+)?)%?\s*-->", re.IGNORECASE)


def slugify(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9_-]+", "_", name.strip()).strip("_").lower()
    if not s or not SLUG_RE.match(s):
        raise ValueError("Invalid protocol slug")
    return s


def _resolve_existing_protocol(slug: str) -> Path | None:
    if not SLUG_RE.match(slug):
        raise ValueError(f"Invalid protocol slug: {slug}")
    pdir = get_paths()["protocols_dir"].resolve()
    direct_md = (pdir / f"{slug}.md").resolve()
    if direct_md.is_relative_to(pdir) and direct_md.is_file():
        return direct_md
    direct_html = (pdir / f"{slug}.html").resolve()
    if direct_html.is_relative_to(pdir) and direct_html.is_file():
        return direct_html
    for cand in sorted([*pdir.glob("*.md"), *pdir.glob("*.html")]):
        try:
            cslug = cand.stem if SLUG_RE.match(cand.stem) else slugify(cand.stem)
        except ValueError:
            continue
        if cslug == slug and cand.resolve().is_relative_to(pdir):
            return cand.resolve()
    return None


def _protocol_path(slug: str) -> Path:
    if not SLUG_RE.match(slug):
        raise ValueError(f"Invalid protocol slug: {slug}")
    pdir = get_paths()["protocols_dir"].resolve()
    target = (pdir / f"{slug}.md").resolve()
    if not target.is_relative_to(pdir):
        raise PermissionError("Protocol path escapes protocols directory")
    return target


def extract_timers(text: str) -> list[dict[str, Any]]:
    timers: list[dict[str, Any]] = []
    consumed_spans: list[tuple[int, int]] = []

    for m in COMPOUND_TIME_RE.finditer(text):
        hrs = float(m.group("hr"))
        mins = float(m.group("min") or 0)
        secs = int(round(hrs * 3600 + mins * 60))
        if secs > 0:
            label = m.group(0).strip()
            timers.append({"label": label, "seconds": secs})
            consumed_spans.append(m.span())

    for m in SINGLE_TIME_RE.finditer(text):
        span = m.span()
        if any(span[0] >= cs[0] and span[1] <= cs[1] for cs in consumed_spans):
            continue
        if m.group("val"):
            val = float(m.group("val"))
            unit = m.group("unit").lower()
            secs = int(round(val * 60)) if unit.startswith("m") else int(round(val))
            label = f"{m.group('val')} {'min' if unit.startswith('m') else 'sec'}"
        else:
            val = float(m.group("bval"))
            u = m.group("bunit").lower()
            mult = 3600 if u == "h" else (60 if u == "m" else 1)
            secs = int(round(val * mult))
            label = f"{m.group('bval')}{u}"
        if secs > 0:
            timers.append({"label": label, "seconds": secs})
    return timers


def _split_frontmatter(raw: str) -> tuple[dict[str, str], str]:
    lines = raw.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, raw
    meta: dict[str, str] = {}
    end_idx = None
    for idx in range(1, min(len(lines), 30)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
        if ":" in lines[idx]:
            k, v = lines[idx].split(":", 1)
            meta[k.strip().lower()] = v.strip().strip('"').strip("'")
    if end_idx is None:
        return {}, raw
    body = "\n".join(lines[end_idx + 1 :])
    return meta, body


def _parse_pipe_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def parse_protocol_markdown(slug: str, raw: str) -> dict[str, Any]:
    meta, body = _split_frontmatter(raw)
    lines = body.splitlines()

    title = meta.get("title", "")
    version = meta.get("version", "1.0")
    category = meta.get("category", "General")
    tags = [t.strip() for t in meta.get("tags", "").split(",") if t.strip()]

    default_overage = 10.0
    m_ov = OVERAGE_COMMENT_RE.search(raw)
    if m_ov:
        default_overage = float(m_ov.group(1))

    blocks: list[dict[str, Any]] = []
    steps: list[dict[str, Any]] = []
    calculators: list[dict[str, Any]] = []
    current_heading = ""
    step_counter = 0
    calc_counter = 0

    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        if stripped.startswith("<!--"):
            if PCR_CALC_COMMENT_RE.search(stripped):
                blocks.append({"type": "pcr_calculator"})
            i += 1
            continue

        # Heading
        if stripped.startswith("#"):
            hashes = len(stripped) - len(stripped.lstrip("#"))
            htext = stripped[hashes:].strip()
            if hashes == 1 and not title:
                title = htext
            current_heading = htext
            blocks.append({"type": "heading", "level": min(hashes, 4), "text": htext})
            i += 1
            continue

        # Pipe table (check if calculator or regular table)
        if "|" in stripped and i + 1 < len(lines) and re.match(r"^\s*\|?[\s:\-]+\|[\s:\-|]+$", lines[i + 1]):
            headers = _parse_pipe_row(stripped)
            i += 2
            rows: list[list[str]] = []
            while i < len(lines) and "|" in lines[i].strip() and lines[i].strip():
                rows.append(_parse_pipe_row(lines[i]))
                i += 1

            vol_col_idx = next((idx for idx, h in enumerate(headers) if CALC_COL_RE.search(h)), None)
            if vol_col_idx is not None:
                calc_counter += 1
                unit = "mL" if "ml" in headers[vol_col_idx].lower() else "µL"
                reagents = []
                for r in rows:
                    if not r or not r[0]:
                        continue
                    rname = r[0]
                    if rname.lower().startswith("total"):
                        continue
                    raw_vol = r[vol_col_idx] if vol_col_idx < len(r) else ""
                    num_match = re.search(r"(\d+(?:\.\d+)?)", raw_vol)
                    per_1x = float(num_match.group(1)) if num_match else None
                    extra = {
                        headers[cidx]: (r[cidx] if cidx < len(r) else "")
                        for cidx in range(len(headers))
                        if cidx not in (0, vol_col_idx)
                    }
                    reagents.append(
                        {
                            "reagent": rname,
                            "per_1x": per_1x,
                            "raw_vol": raw_vol,
                            "extra": extra,
                        }
                    )
                calc_obj = {
                    "id": f"calc-{calc_counter}",
                    "title": current_heading or f"Master Mix {calc_counter}",
                    "unit": unit,
                    "vol_header": headers[vol_col_idx],
                    "extra_headers": [headers[cidx] for cidx in range(len(headers)) if cidx not in (0, vol_col_idx)],
                    "default_overage_pct": default_overage,
                    "reagents": reagents,
                }
                calculators.append(calc_obj)
                blocks.append({"type": "calculator", "calculator": calc_obj})
            else:
                blocks.append({"type": "table", "headers": headers, "rows": rows})
            continue

        # Interactive step checkbox: - [ ] or - [x] or 1. [ ]
        m_step = re.match(r"^(?:[-*+]|\d+\.)\s*\[([ xX])\]\s+(.+)$", stripped)
        if m_step:
            step_counter += 1
            sid = f"step-{step_counter}"
            stext = m_step.group(2).strip()
            timers = extract_timers(stext)
            step_obj = {
                "id": sid,
                "index": step_counter,
                "section": current_heading,
                "text": stext,
                "default_checked": m_step.group(1).lower() == "x",
                "timers": timers,
            }
            steps.append(step_obj)
            blocks.append({"type": "step", "step": step_obj})
            i += 1
            continue

        # Bullet / numbered non-checkbox note
        if re.match(r"^(?:[-*+]|\d+\.)\s+", stripped):
            items: list[str] = []
            while i < len(lines):
                s2 = lines[i].strip()
                if re.match(r"^(?:[-*+]|\d+\.)\s+\[[ xX]\]\s+", s2):
                    break
                m_li = re.match(r"^(?:[-*+]|\d+\.)\s+(.+)$", s2)
                if not m_li:
                    break
                items.append(m_li.group(1).strip())
                i += 1
            blocks.append({"type": "list", "items": items})
            continue

        # Blockquote / callout
        if stripped.startswith(">"):
            qlines = []
            while i < len(lines) and lines[i].strip().startswith(">"):
                qlines.append(lines[i].strip()[1:].strip())
                i += 1
            blocks.append({"type": "callout", "text": " ".join(qlines)})
            continue

        # Paragraph
        plines = [stripped]
        i += 1
        while i < len(lines):
            nxt = lines[i].strip()
            if (
                not nxt
                or nxt.startswith("#")
                or nxt.startswith(">")
                or nxt.startswith("<!--")
                or "|" in nxt
                or re.match(r"^(?:[-*+]|\d+\.)\s+", nxt)
            ):
                break
            plines.append(nxt)
            i += 1
        blocks.append({"type": "paragraph", "text": " ".join(plines)})

    if not title:
        title = slug.replace("_", " ").strip().title()

    return {
        "slug": slug,
        "format": "markdown",
        "title": title,
        "version": version,
        "category": category,
        "tags": tags,
        "step_count": len(steps),
        "calculator_count": len(calculators),
        "default_overage_pct": default_overage,
        "steps": steps,
        "calculators": calculators,
        "blocks": blocks,
        "raw": raw,
    }


def _parse_html_protocol(slug: str, raw: str) -> dict[str, Any]:
    title = ""
    for pat in (r"<strong>(.*?)</strong>", r"<title[^>]*>(.*?)</title>", r"<h1[^>]*>(.*?)</h1>"):
        m = re.search(pat, raw[:8192], re.IGNORECASE | re.DOTALL)
        if m:
            cand = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
            if cand and len(cand) <= 120:
                title = cand
                break
    if not title:
        title = slug.replace("_", " ").replace("-", " ").title()
    step_cnt = len(re.findall(r'type=["\']?checkbox["\']?', raw, re.IGNORECASE))
    calc_cnt = len(re.findall(r"<form\b", raw, re.IGNORECASE))
    return {
        "slug": slug,
        "format": "html",
        "title": title,
        "version": "HTML",
        "category": "Interactive HTML",
        "tags": ["HTML"],
        "step_count": step_cnt,
        "calculator_count": calc_cnt,
        "default_overage_pct": 10.0,
        "steps": [],
        "calculators": [],
        "blocks": [],
        "raw": raw,
    }


def list_protocols() -> list[dict[str, Any]]:
    pdir = get_paths()["protocols_dir"]
    items = []
    seen: set[str] = set()
    files = sorted(
        [*pdir.glob("*.md"), *pdir.glob("*.html")],
        key=lambda p: (p.name.startswith("_"), p.suffix.lower() == ".html", p.name.lower()),
    )
    for path in files:
        try:
            slug = path.stem if SLUG_RE.match(path.stem) else slugify(path.stem)
        except ValueError:
            continue
        if slug in seen:
            continue
        seen.add(slug)
        raw = path.read_text(encoding="utf-8", errors="replace")
        parsed = _parse_html_protocol(slug, raw) if path.suffix.lower() == ".html" else parse_protocol_markdown(slug, raw)
        items.append(
            {
                "slug": parsed["slug"],
                "format": parsed["format"],
                "filename": path.name,
                "title": parsed["title"],
                "version": parsed["version"],
                "category": parsed["category"],
                "tags": parsed["tags"],
                "step_count": parsed["step_count"],
                "calculator_count": parsed["calculator_count"],
                "updated_at": int(path.stat().st_mtime),
            }
        )
    return items


def get_protocol(slug: str) -> dict[str, Any] | None:
    path = _resolve_existing_protocol(slug)
    if not path:
        return None
    raw = path.read_text(encoding="utf-8", errors="replace")
    if path.suffix.lower() == ".html":
        out = _parse_html_protocol(slug, raw)
        out["filename"] = path.name
        return out
    out = parse_protocol_markdown(slug, raw)
    out["filename"] = path.name
    return out


def get_protocol_file_path(slug: str) -> Path | None:
    return _resolve_existing_protocol(slug)


def save_protocol(slug_or_title: str, content: str, is_new: bool = False) -> dict[str, Any]:
    slug = slugify(slug_or_title) if not SLUG_RE.match(slug_or_title.strip()) else slug_or_title.strip()
    path = _protocol_path(slug)
    if is_new and path.exists():
        raise FileExistsError(f"Protocol '{slug}' already exists")
    path.write_text(content.rstrip() + "\n", encoding="utf-8")
    parsed = get_protocol(slug)
    assert parsed is not None
    return parsed


def delete_protocol(slug: str) -> None:
    path = _resolve_existing_protocol(slug)
    if not path or not path.is_file():
        raise KeyError(f"Protocol '{slug}' not found")
    path.unlink()
