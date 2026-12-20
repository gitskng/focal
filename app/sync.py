from __future__ import annotations

import csv
import html
import io
import json
import re
import xml.etree.ElementTree as ET
import zipfile
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .db import (
    LCM_STATUSES,
    RNASEQ_STATUSES,
    RNASEQ_TYPES,
    _clean_opt_float,
    _clean_opt_int,
    connect,
    get_lcm_matrix,
    get_paths,
    get_project_rnaseq_summary,
    get_rnaseq_view,
    list_projects,
    now_iso,
    upsert_lcm_block,
    upsert_lcm_target,
)

SKIP_PROJECT_DIRS = {
    "research_hub",
    "focal",
    "lab_pa",
}

SKIP_WALK_DIRS = {
    "restricted",
    ".git",
    ".venv",
    "venv",
    "env",
    "environment",
    "site-packages",
    "rlib",
    "vendor",
    "node_modules",
    "outs",
    "full_text",
    "full_texts",
    "sources",
    "source_audit",
    "geo_soft",
    "cache",
    "__pycache__",
    ".claude",
    ".local-ai",
    ".research-env",
    "czi",
    "consensus",
}

SKIP_HTML_PATTERNS = re.compile(
    r"^(index|00index|web_summary|tables|c123|main|prospective|external|skeleton)\.html$"
    r"|^body_\d"
    r"|(_body|_template|report_source|_public_files|_download_index|_directory|_repository_page|all_figures|single_figure|ipython_inline_figure)\.html$",
    re.IGNORECASE,
)

VERSIONED_HTML_RE = re.compile(r"^(.+?)_v\d+(?:_[^/]+)?\.html$", re.IGNORECASE)
SURGICAL_BLOCK_RE = re.compile(r"^[A-Z]{1,4}\d{2}-\d{3,}$")
EXTERNAL_ACC_RE = re.compile(r"(?<![A-Za-z0-9])(GSE\d{4,}|PRJNA\d{4,}|TCGA-[A-Z]{2,}|OMIX\d{4,})")

STATUS_ALIASES = {
    "ok": "sequenced",
    "pass": "qc_passed",
    "passed": "qc_passed",
    "qc": "qc_passed",
    "qc_passed": "qc_passed",
    "seq": "sequenced",
    "sequenced": "sequenced",
    "done": "dissected",
    "captured": "dissected",
    "dissected": "dissected",
    "have": "dissected",
    "true": "dissected",
    "1": "dissected",
    "yes": "dissected",
    "y": "dissected",
    "queue": "queued",
    "queued": "queued",
    "next": "queued",
    "redo": "redo",
    "repeat": "redo",
    "low_reads": "redo",
    "hold": "hold",
    "on_hold": "hold",
    "missing": "hold",
    "need": "need",
    "todo": "need",
    "pending": "need",
    "false": "need",
    "0": "need",
    "no": "need",
    "n": "need",
}


def _assert_not_restricted(path: Path) -> None:
    if any(part.lower() == "restricted" for part in path.parts):
        raise PermissionError(f"Refusing to access restricted path: {path}")


def _should_skip_dir(dirname: str) -> bool:
    low = dirname.lower()
    return (
        dirname.startswith(".")
        or low in SKIP_WALK_DIRS
        or low.endswith("-env")
        or low.endswith("_env")
        or low.startswith("source_audit")
        or low.startswith("run_202")
    )


def _safe_walk_files(root: Path, max_depth: int = 5) -> list[Path]:
    _assert_not_restricted(root)
    results: list[Path] = []

    def _rec(cur: Path, depth: int) -> None:
        if depth > max_depth:
            return
        try:
            entries = sorted(cur.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for e in entries:
            if e.is_symlink():
                continue
            if e.is_dir():
                if not _should_skip_dir(e.name):
                    _rec(e, depth + 1)
            elif e.is_file():
                results.append(e)

    _rec(root, 1)
    return results


def _mtime_date(path: Path) -> str:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d")
    except OSError:
        return ""


def _parse_readme(project_dir: Path) -> tuple[str, str, str]:
    readme_path = project_dir / "README.md"
    _assert_not_restricted(readme_path)
    if not readme_path.is_file():
        # Check immediate subprojects (e.g. multi-pipeline directories)
        sub_texts: list[str] = []
        for sub in sorted(project_dir.iterdir(), key=lambda p: p.name.lower()):
            if sub.is_dir() and not _should_skip_dir(sub.name):
                sr = sub / "README.md"
                if sr.is_file():
                    _assert_not_restricted(sr)
                    sub_texts.append(f"## {sub.name}\n\n" + sr.read_text(encoding="utf-8", errors="replace").strip())
        full = "\n\n---\n\n".join(sub_texts)
        if not full:
            return "", "", ""
        first_para = next((ln.strip() for ln in full.splitlines() if ln.strip() and not ln.strip().startswith("#")), "")
        return "", first_para[:420], full[:24000]

    full_raw = readme_path.read_text(encoding="utf-8", errors="replace")
    lines = full_raw.splitlines()
    title = ""
    summary_lines: list[str] = []
    in_code = False
    for raw in lines:
        line = raw.strip()
        if line.startswith("```"):
            in_code = not in_code
            if summary_lines:
                break
            continue
        if in_code or not line:
            if summary_lines and not line:
                break
            continue
        if line.startswith("# "):
            if not title:
                title = line[2:].strip()
            continue
        if line.startswith("#"):
            if summary_lines:
                break
            continue
        summary_lines.append(line)
        if len(" ".join(summary_lines)) > 360:
            break
    summary = " ".join(summary_lines)
    if len(summary) > 420:
        summary = summary[:417].rstrip() + "..."
    return title, summary, full_raw[:24000]


def _parse_changelog(changelog_path: Path, max_entries: int = 80) -> list[dict[str, Any]]:
    _assert_not_restricted(changelog_path)
    if not changelog_path.is_file():
        return []
    lines = changelog_path.read_text(encoding="utf-8", errors="replace").splitlines()
    entries: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    for raw in lines:
        s = raw.strip()
        if s.startswith("## "):
            if current:
                entries.append(current)
                if len(entries) >= max_entries:
                    current = None
                    break
            heading = s[3:].strip()
            m = re.match(r"^(\d{4}-\d{2}-\d{2}(?:\s*\([^)]+\))?)\s*[-–—:]\s*(.+)$", heading)
            if m:
                current = {"date": m.group(1), "title": m.group(2).strip(), "bullets": []}
            else:
                current = {"date": "", "title": heading, "bullets": []}
        elif current is not None and s.startswith("- "):
            if len(current["bullets"]) < 8:
                bullet = s[2:].strip()
                if len(bullet) > 420:
                    bullet = bullet[:417].rstrip() + "..."
                current["bullets"].append(bullet)
    if current and len(entries) < max_entries:
        entries.append(current)
    return entries


def _extract_html_title(path: Path) -> str:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(16384)
    except OSError:
        return ""
    for pat in (r"<title[^>]*>(.*?)</title>", r"<h1[^>]*>(.*?)</h1>"):
        m = re.search(pat, head, re.IGNORECASE | re.DOTALL)
        if m:
            clean = re.sub(r"<[^>]+>", "", m.group(1))
            clean = html.unescape(" ".join(clean.split())).strip()
            if clean and len(clean) <= 140:
                return clean
    return ""


def _classify_report_category(rel_posix: str) -> str:
    low = rel_posix.lower()
    if "manuscript" in low:
        return "Manuscript"
    if "literature" in low or "review" in low:
        return "Literature Review"
    if "single_cell" in low:
        return "Single-Cell"
    return "Analysis Report"


def discover_project_reports(project_dir: Path, readme_raw: str = "") -> list[dict[str, Any]]:
    all_files = _safe_walk_files(project_dir, max_depth=5)
    html_candidates: list[Path] = []
    fallback_candidates: list[Path] = []

    for f in all_files:
        rel_parts_low = [p.lower() for p in f.relative_to(project_dir).parts]
        if "public" in rel_parts_low:
            continue
        suf = f.suffix.lower()
        try:
            sz = f.stat().st_size
        except OSError:
            continue

        if suf == ".html":
            # shortcut: skips HTML > 35 MB (raw histo dumps), raise cap if embedding giant single-file atlases
            if sz < 64 or sz > 35 * 1024 * 1024:
                continue
            if SKIP_HTML_PATTERNS.search(f.name):
                continue
            if "gene_donor_curation" in "/".join(rel_parts_low):
                continue
            html_candidates.append(f)
        elif suf in (".pdf", ".md"):
            in_report_dir = any(p in ("report", "reports") for p in rel_parts_low[:-1])
            is_notes = suf == ".md" and any(k in f.name.upper() for k in ("ADDENDUM", "REVISION_NOTES", "ANALYSIS_REPORT"))
            if (in_report_dir or is_notes) and 200 <= sz <= 25 * 1024 * 1024 and f.name.upper() != "INDEX.MD":
                fallback_candidates.append(f)

    # Filter superseded _v1.._v4 HTML drafts when unversioned base HTML exists in the same folder
    candidate_names_by_dir: dict[Path, set[str]] = {}
    for f in html_candidates:
        candidate_names_by_dir.setdefault(f.parent, set()).add(f.name.lower())

    reports: list[dict[str, Any]] = []
    for f in html_candidates:
        mv = VERSIONED_HTML_RE.match(f.name)
        if mv:
            base_html = f"{mv.group(1).lower()}.html"
            if base_html in candidate_names_by_dir.get(f.parent, set()):
                continue
        rel_posix = f.relative_to(project_dir).as_posix()
        featured = (rel_posix in readme_raw) or (f.name in readme_raw)
        title = _extract_html_title(f) or f.stem.replace("_", " ").replace("-", " ")
        reports.append(
            {
                "rel_path": rel_posix,
                "filename": f.name,
                "title": title,
                "kind": "html",
                "category": _classify_report_category(rel_posix),
                "featured": featured,
                "size_kb": max(1, f.stat().st_size // 1024),
                "updated_at": _mtime_date(f),
            }
        )

    # Include key PDF / Markdown reports when no HTML reports exist (or when explicitly featured in README)
    has_html = len(reports) > 0
    for f in fallback_candidates:
        rel_posix = f.relative_to(project_dir).as_posix()
        featured = (rel_posix in readme_raw) or (f.name in readme_raw)
        if has_html and not featured:
            continue
        kind = "pdf" if f.suffix.lower() == ".pdf" else "markdown"
        reports.append(
            {
                "rel_path": rel_posix,
                "filename": f.name,
                "title": f.stem.replace("_", " "),
                "kind": kind,
                "category": "Report (" + kind.upper() + ")",
                "featured": featured,
                "size_kb": max(1, f.stat().st_size // 1024),
                "updated_at": _mtime_date(f),
            }
        )

    reports.sort(key=lambda r: (not r["featured"], r["kind"] != "html", r["updated_at"] or "", r["rel_path"]), reverse=False)
    # Within featured / non-featured groups, sort newest updated_at first
    featured_list = sorted([r for r in reports if r["featured"]], key=lambda r: r["updated_at"], reverse=True)
    other_list = sorted([r for r in reports if not r["featured"]], key=lambda r: (r["kind"] == "html", r["updated_at"]), reverse=True)
    return featured_list + other_list


def _summarize_metadata_csv(path: Path, rel_posix: str) -> dict[str, Any] | None:
    _assert_not_restricted(path)
    low_name = path.name.lower()
    if any(
        low_name.endswith(suf)
        for suf in ("_counts.csv", "counts.csv", "_expr.csv", "_norm_matrix.csv", "_genes.csv", "cibersortx_results.csv", "_scores.csv")
    ) or low_name.startswith("ensembl_"):
        return None
    if "clinical_info" in low_name:
        # Skip raw clinical sheets in case sensitive fields sit outside restricted/
        return None

    delim = "\t" if path.suffix.lower() == ".tsv" else ","
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None

    reader = csv.DictReader(io.StringIO(text.lstrip("\ufeff")), delimiter=delim)
    headers = [h for h in (reader.fieldnames or []) if h is not None]
    if not headers or len(headers) > 40:
        return None

    rows: list[dict[str, str]] = []
    for r in reader:
        rows.append(r)
        if len(rows) >= 5000:
            break
    if not rows:
        return None

    # Identify safe patient / donor / de-identified block count
    donor_col = next(
        (
            h
            for h in headers
            if h.lower() in ("patient", "patient_id", "case_id", "nps_id", "patient_index", "donor", "donor_id")
        ),
        None,
    )
    block_col = next((h for h in headers if h.lower() in ("block_id", "anonymized_library_id")), None)

    unique_cases: set[str] = set()
    id_col_used = donor_col or block_col
    if id_col_used:
        for r in rows:
            val = (r.get(id_col_used) or "").strip()
            if val and val.upper() != "NA" and not SURGICAL_BLOCK_RE.match(val):
                unique_cases.add(val)

    # Summarize informative categorical breakdowns
    cat_candidates = (
        "type",
        "group",
        "grp",
        "sample_group",
        "diagnosis",
        "sample_type",
        "cell_type",
        "dissection_type",
        "roi",
        "region",
        "has_lcm",
        "has_bulk",
        "eos_level",
        "class",
        "cohort",
    )
    breakdowns: list[dict[str, Any]] = []
    header_map = {h.lower(): h for h in headers if h}
    for cand in cat_candidates:
        col = header_map.get(cand)
        if not col:
            continue
        counts: Counter[str] = Counter()
        for r in rows:
            v = (r.get(col) or "").strip()
            if not v or v.upper() == "NA" or SURGICAL_BLOCK_RE.match(v):
                continue
            counts[v] += 1
        if 1 <= len(counts) <= 12:
            breakdowns.append(
                {
                    "column": col,
                    "counts": [{"label": k, "count": c} for k, c in counts.most_common(10)],
                }
            )
        if len(breakdowns) >= 4:
            break

    # Safe display headers (hide columns containing surgical pathology accession IDs)
    safe_headers = []
    for h in headers:
        if not h:
            continue
        sample_vals = [(r.get(h) or "").strip() for r in rows[:25] if (r.get(h) or "").strip()]
        if sample_vals and any(SURGICAL_BLOCK_RE.match(v) for v in sample_vals):
            continue
        safe_headers.append(h)

    return {
        "rel_path": rel_posix,
        "name": path.name,
        "rows": len(rows),
        "unique_cases": len(unique_cases) if unique_cases else None,
        "case_unit": (id_col_used or "").replace("_", " "),
        "columns": safe_headers[:16],
        "breakdowns": breakdowns,
        "updated_at": _mtime_date(path),
    }


def analyze_project_inputs(project_dir: Path, readme_raw: str = "") -> dict[str, Any]:
    all_files = _safe_walk_files(project_dir, max_depth=5)
    tables: list[dict[str, Any]] = []
    docs: list[dict[str, str]] = []
    ext_accessions: dict[str, dict[str, Any]] = {}

    for m in EXTERNAL_ACC_RE.finditer(readme_raw):
        acc = m.group(1)
        ext_accessions.setdefault(acc, {"accession": acc, "samples": None, "source": "README"})

    for f in all_files:
        rel = f.relative_to(project_dir)
        rel_posix = rel.as_posix()
        parts_low = [p.lower() for p in rel.parts]

        # Detect external accessions from folder or file names
        for m in EXTERNAL_ACC_RE.finditer(rel_posix):
            acc = m.group(1)
            info = ext_accessions.setdefault(acc, {"accession": acc, "samples": None, "source": rel.parts[0]})
            if f.suffix.lower() == ".csv" and any(k in f.name.lower() for k in ("_meta", "_pheno", "_labels")) and f.stat().st_size <= 2_000_000:
                try:
                    n_lines = max(0, sum(1 for _ in f.open("r", encoding="utf-8", errors="replace")) - 1)
                    if n_lines > 0:
                        info["samples"] = n_lines
                except OSError:
                    pass

        # Skip results/output/literature/scripts/generated folders for primary input table cards
        if any(
            p in ("results", "output", "figures", "literature", "1_literature", "scripts", "pipeline", "slides", "reports", "standardized", "public", "per_sample")
            for p in parts_low
        ):
            continue

        if f.name.lower() in ("readme.md", "provenance.md", "design.md") and len(rel.parts) >= 2:
            if any(k in parts_low for k in ("input", "2_lpsscore", "cohort")):
                try:
                    snippet = f.read_text(encoding="utf-8", errors="replace").strip()[:2400]
                    docs.append({"rel_path": rel_posix, "content": snippet})
                except OSError:
                    pass
            continue

        if f.suffix.lower() in (".csv", ".tsv") and f.stat().st_size <= 3_000_000:
            # Skip individual GEO files from cluttering primary in-house table list
            if EXTERNAL_ACC_RE.search(f.name) or "provenance/sequencing_runs" in rel_posix.lower() or "embeddings_rna" in rel_posix.lower() or "pilot/" in rel_posix.lower() or "subtype/" in rel_posix.lower():
                continue
            if any(k in parts_low for k in ("input", "metadata", "3_histo_analysis")) or "summary" in f.name.lower():
                summary = _summarize_metadata_csv(f, rel_posix)
                if summary:
                    tables.append(summary)

    return {
        "tables": tables[:12],
        "docs": docs[:4],
        "external_cohorts": sorted(ext_accessions.values(), key=lambda x: x["accession"]),
    }


def resolve_project_report_file(project_folder: str, rel_path: str) -> Path:
    if not project_folder:
        raise KeyError("Project has no workspace folder")
    base = Path(project_folder).resolve()
    target = (base / rel_path).resolve()
    if not target.is_relative_to(base):
        raise PermissionError("Path escapes project directory")
    _assert_not_restricted(target)
    if not target.is_file():
        raise KeyError(f"Report file not found: {rel_path}")
    return target


def _infer_default_compartments(slug: str, readme_text: str) -> list[str]:
    low = f"{slug} {readme_text}".lower()
    if "gland" in low or "polyp" in low or "papilloma" in low:
        return ["EPITHELIAL", "STROMA", "GLAND", "IMMUNE"]
    return ["TUMOR", "STROMA", "EPITHELIAL", "IMMUNE"]


def _compute_last_updated(entry: Path, changelog: list[dict[str, Any]], reports: list[dict[str, Any]]) -> str:
    candidates: list[str] = []
    for c in changelog:
        m = re.match(r"^(\d{4}-\d{2}-\d{2})", c.get("date") or "")
        if m:
            candidates.append(m.group(1))
    for p in (entry / "CHANGELOG.md", entry / "README.md"):
        if p.is_file():
            d = _mtime_date(p)
            if d:
                candidates.append(d)
    for r in reports:
        if r.get("updated_at"):
            candidates.append(r["updated_at"])
    return max(candidates) if candidates else _mtime_date(entry)


def sync_workspace_projects() -> list[dict[str, Any]]:
    projects_dir = get_paths()["projects_dir"]
    if not projects_dir.is_dir():
        return list_projects(include_archived=True)

    ts = now_iso()
    with connect() as conn:
        for entry in sorted(projects_dir.iterdir(), key=lambda p: p.name.lower()):
            if not entry.is_dir():
                continue
            name = entry.name
            low = name.lower()
            if name.startswith(".") or low in SKIP_PROJECT_DIRS or low.startswith("code_review"):
                continue
            if low == "restricted":
                continue

            readme_title, readme_summary, readme_full = _parse_readme(entry)
            changelog = _parse_changelog(entry / "CHANGELOG.md")
            reports = discover_project_reports(entry, readme_full)
            inputs_info = analyze_project_inputs(entry, readme_full)
            last_updated = _compute_last_updated(entry, changelog, reports)

            display_name = name.replace("_", " ")
            if readme_title and " - " in readme_title:
                subtitle = readme_title.split(" - ", 1)[1].strip()
                if subtitle and not readme_summary.startswith(subtitle):
                    readme_summary = f"{subtitle}. {readme_summary}".strip()

            existing = conn.execute("SELECT slug FROM projects WHERE slug = ?", (name,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE projects
                    SET folder_path = ?, readme_summary = ?, readme_full = ?,
                        last_updated = ?, changelog_json = ?, reports_json = ?,
                        inputs_json = ?, synced_at = ?
                    WHERE slug = ?
                    """,
                    (
                        str(entry),
                        readme_summary,
                        readme_full,
                        last_updated,
                        json.dumps(changelog),
                        json.dumps(reports),
                        json.dumps(inputs_info),
                        ts,
                        name,
                    ),
                )
            else:
                comps = _infer_default_compartments(name, readme_summary)
                conn.execute(
                    """
                    INSERT INTO projects (
                        slug, name, folder_path, archived, compartments_json,
                        readme_summary, readme_full, last_updated, changelog_json,
                        reports_json, inputs_json, synced_at, updated_at
                    ) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        name,
                        display_name,
                        str(entry),
                        json.dumps(comps),
                        readme_summary,
                        readme_full,
                        last_updated,
                        json.dumps(changelog),
                        json.dumps(reports),
                        json.dumps(inputs_info),
                        ts,
                        ts,
                    ),
                )
    return list_projects(include_archived=True)


def preview_csv(csv_text: str) -> dict[str, Any]:
    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    headers = list(reader.fieldnames or [])
    sample_rows = []
    for idx, row in enumerate(reader):
        if idx >= 5:
            break
        sample_rows.append(row)
    return {"headers": headers, "sample_rows": sample_rows}


def _normalize_status(raw: str, fallback: str = "need") -> str:
    val = (raw or "").strip().lower()
    if not val:
        return fallback
    if val in LCM_STATUSES:
        return val
    return STATUS_ALIASES.get(val, fallback)


def _extract_compartment_from_library_id(lib_id: str) -> str:
    # Matches IDs such as LIB_0101_EPITHELIAL -> EPITHELIAL
    parts = [p for p in re.split(r"[_\-\s]+", lib_id.strip()) if p]
    if len(parts) >= 2 and re.match(r"^[A-Za-z][A-Za-z0-9]{1,20}$", parts[-1]) and not parts[-1].isdigit():
        return parts[-1].upper()
    return ""


def import_lcm_csv(
    project_slug: str,
    csv_text: str,
    mapping: dict[str, Any],
) -> dict[str, int]:
    mode = str(mapping.get("mode") or "targets").strip().lower()
    block_col = str(mapping.get("block_col") or "").strip()
    if not block_col:
        raise ValueError("block_col mapping is required")

    reader = csv.DictReader(io.StringIO(csv_text.lstrip("\ufeff")))
    blocks_touched = 0
    targets_touched = 0
    skipped = 0

    type_filter_col = str(mapping.get("type_filter_col") or "").strip()
    type_filter_val = str(mapping.get("type_filter_val") or "").strip().lower()
    slide_col = str(mapping.get("slide_col") or "").strip()
    subgroup_cols = [c.strip() for c in (mapping.get("subgroup_cols") or []) if str(c).strip()]
    if not subgroup_cols and mapping.get("subgroup_col"):
        subgroup_cols = [str(mapping["subgroup_col"]).strip()]
    notes_col = str(mapping.get("notes_col") or "").strip()
    default_assay = str(mapping.get("default_assay") or "RNA").strip() or "RNA"

    for row in reader:
        if type_filter_col and type_filter_val:
            if str(row.get(type_filter_col) or "").strip().lower() != type_filter_val:
                skipped += 1
                continue
        bid = str(row.get(block_col) or "").strip()
        if not bid or SURGICAL_BLOCK_RE.match(bid):
            skipped += 1
            continue

        subgroup_parts = [str(row.get(c) or "").strip() for c in subgroup_cols if str(row.get(c) or "").strip()]
        subgroup = " / ".join(subgroup_parts)
        slide_id = str(row.get(slide_col) or "").strip() if slide_col else ""
        notes = str(row.get(notes_col) or "").strip() if notes_col else ""

        upsert_lcm_block(
            project_slug=project_slug,
            block_id=bid,
            slide_id=slide_id,
            subgroup=subgroup,
            default_assay=default_assay,
            notes=notes,
        )
        blocks_touched += 1

        if mode == "blocks":
            comps = [str(c).strip().upper() for c in (mapping.get("init_compartments") or []) if str(c).strip()]
            if not comps:
                continue
            has_lcm_col = str(mapping.get("has_lcm_col") or "").strip()
            have_status = _normalize_status(str(mapping.get("have_status") or "dissected"), "dissected")
            need_status = _normalize_status(str(mapping.get("need_status") or "need"), "need")
            row_status = need_status
            if has_lcm_col:
                raw_flag = str(row.get(has_lcm_col) or "").strip().lower()
                row_status = have_status if raw_flag in ("true", "1", "yes", "y", "t") else need_status
            for comp in comps:
                upsert_lcm_target(
                    project_slug=project_slug,
                    block_id=bid,
                    compartment=comp,
                    fields={"status": row_status, "assay": default_assay, "slide_id": slide_id},
                )
                targets_touched += 1
        else:
            comp_col = str(mapping.get("compartment_col") or "").strip()
            lib_col = str(mapping.get("library_col") or "").strip()
            comp = str(row.get(comp_col) or "").strip().upper() if comp_col else ""
            lib_id = str(row.get(lib_col) or "").strip() if lib_col else ""
            if not comp and lib_id:
                comp = _extract_compartment_from_library_id(lib_id)
            if not comp:
                comp = str(mapping.get("default_compartment") or "").strip().upper()
            if not comp:
                continue

            status_col = str(mapping.get("status_col") or "").strip()
            fallback_status = _normalize_status(str(mapping.get("default_status") or "need"), "need")
            st = _normalize_status(str(row.get(status_col) or ""), fallback_status) if status_col else fallback_status

            fields: dict[str, Any] = {
                "status": st,
                "assay": str(row.get(mapping.get("assay_col", "")) or default_assay).strip() or default_assay,
            }
            if slide_id:
                fields["slide_id"] = slide_id
            if lib_id:
                fields["library_id"] = lib_id
            for field_key, col_key in (
                ("cap_tube_id", "cap_col"),
                ("batch_id", "batch_col"),
                ("library_status", "library_status_col"),
                ("unit", "unit_col"),
            ):
                cname = str(mapping.get(col_key) or "").strip()
                if cname and str(row.get(cname) or "").strip():
                    fields[field_key] = str(row.get(cname)).strip()
            for num_key, col_key in (
                ("target_amount", "target_amount_col"),
                ("collected_amount", "collected_amount_col"),
                ("rin", "rin_col"),
                ("qubit", "qubit_col"),
            ):
                cname = str(mapping.get(col_key) or "").strip()
                if cname and str(row.get(cname) or "").strip():
                    try:
                        fields[num_key] = float(str(row.get(cname)).strip())
                    except ValueError:
                        pass
            if notes:
                fields["notes"] = notes

            upsert_lcm_target(project_slug=project_slug, block_id=bid, compartment=comp, fields=fields)
            targets_touched += 1

    return {"blocks_processed": blocks_touched, "targets_upserted": targets_touched, "rows_skipped": skipped}


def export_lcm_csv(
    project_slug: str | None = None,
    status_filter: str | None = None,
    batch_id: str | None = None,
    assay: str | None = None,
    search: str | None = None,
) -> str:
    matrix = get_lcm_matrix(
        project_slug=project_slug,
        status_filter=status_filter,
        batch_id=batch_id,
        assay=assay,
        search=search,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "project_slug",
            "block_id",
            "subgroup",
            "slide_id",
            "compartment",
            "status",
            "assay",
            "cap_tube_id",
            "batch_id",
            "target_amount",
            "collected_amount",
            "unit",
            "rin",
            "qubit",
            "library_id",
            "library_status",
            "dissected_at",
            "notes",
        ]
    )
    for b in matrix["blocks"]:
        tmap = b.get("targets") or {}
        if not tmap:
            writer.writerow(
                [
                    b["project_slug"],
                    b["block_id"],
                    b["subgroup"],
                    b["slide_id"],
                    "",
                    "",
                    b["default_assay"],
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    b["notes"],
                ]
            )
            continue
        for comp, t in sorted(tmap.items()):
            writer.writerow(
                [
                    b["project_slug"],
                    b["block_id"],
                    b["subgroup"],
                    t.get("slide_id") or b["slide_id"],
                    comp,
                    t["status"],
                    t["assay"],
                    t["cap_tube_id"],
                    t["batch_id"],
                    t["target_amount"] if t["target_amount"] is not None else "",
                    t["collected_amount"] if t["collected_amount"] is not None else "",
                    t["unit"],
                    t["rin"] if t["rin"] is not None else "",
                    t["qubit"] if t["qubit"] is not None else "",
                    t["library_id"],
                    t["library_status"],
                    t["dissected_at"],
                    t["notes"] or b["notes"],
                ]
            )
    return buf.getvalue()


# --- RNA-Seq Library Workbook (.xlsx / .csv) Import & Export ---

RNASEQ_PROJECT_CODE_MAP: dict[str, tuple[str, str]] = {
    "HNSCCUP": ("Unknown_Primary", "HNSCCUP"),
    "TONSIL": ("Unknown_Primary", "TONSIL"),
    "IP": ("Inverted_Papilloma", ""),
    "LPS": ("Liposarcoma", ""),
    "NP": ("Nasal_Polyp", ""),
    "NPC_1": ("Sequencing_First", ""),
    "SNUC": ("Sinonasal_Malignancies", ""),
}


def parse_xlsx_bytes(data: bytes) -> list[dict[str, str]]:
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        shared: list[str] = []
        if "xl/sharedStrings.xml" in zf.namelist():
            sroot = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in sroot.findall("m:si", ns):
                shared.append("".join(t.text or "" for t in si.findall(".//m:t", ns)))

        date_styles: set[int] = set()
        if "xl/styles.xml" in zf.namelist():
            stroot = ET.fromstring(zf.read("xl/styles.xml"))
            custom_fmts: dict[int, str] = {}
            nf_el = stroot.find("m:numFmts", ns)
            if nf_el is not None:
                for nf in nf_el.findall("m:numFmt", ns):
                    custom_fmts[int(nf.attrib["numFmtId"])] = nf.attrib.get("formatCode", "")
            builtin_dates = set(range(14, 23)) | set(range(45, 48))
            xfs = stroot.find("m:cellXfs", ns)
            if xfs is not None:
                for idx, xf in enumerate(xfs.findall("m:xf", ns)):
                    nfid = int(xf.attrib.get("numFmtId", "0"))
                    fcode = custom_fmts.get(nfid, "").lower()
                    fcode_clean = re.sub(r'"[^"]*"|\[[^\]]*\]', "", fcode)
                    if nfid in builtin_dates or (any(ch in fcode_clean for ch in ("y", "d")) and "m" in fcode_clean):
                        date_styles.add(idx)

        sheet_name = next(
            (n for n in sorted(zf.namelist()) if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")),
            None,
        )
        if not sheet_name:
            return []
        wroot = ET.fromstring(zf.read(sheet_name))

        def _col_idx(ref: str) -> int:
            letters = "".join(ch for ch in ref if ch.isalpha()).upper()
            n = 0
            for ch in letters:
                n = n * 26 + (ord(ch) - 64)
            return n - 1

        matrix: list[list[str]] = []
        for row_el in wroot.findall(".//m:sheetData/m:row", ns):
            vals: dict[int, str] = {}
            max_c = -1
            for c_el in row_el.findall("m:c", ns):
                ci = _col_idx(c_el.attrib.get("r", "A1"))
                max_c = max(max_c, ci)
                ctype = c_el.attrib.get("t", "")
                s_idx = int(c_el.attrib.get("s", "-1")) if "s" in c_el.attrib else -1
                v_el = c_el.find("m:v", ns)
                is_el = c_el.find("m:is", ns)
                val = ""
                if ctype == "s" and v_el is not None and v_el.text is not None:
                    val = shared[int(v_el.text)]
                elif ctype == "inlineStr" and is_el is not None:
                    val = "".join(t.text or "" for t in is_el.findall(".//m:t", ns))
                elif ctype == "e":
                    val = ""
                elif v_el is not None and v_el.text is not None:
                    raw_v = v_el.text.strip()
                    if ctype in ("str", "b"):
                        val = raw_v
                    elif s_idx in date_styles:
                        try:
                            serial = float(raw_v)
                            if 20000 <= serial <= 80000:
                                val = (date(1899, 12, 30) + timedelta(days=int(round(serial)))).isoformat()
                            else:
                                val = raw_v
                        except ValueError:
                            val = raw_v
                    else:
                        val = raw_v
                vals[ci] = val.strip()
            if max_c >= 0:
                matrix.append([vals.get(i, "") for i in range(max_c + 1)])

        if not matrix:
            return []
        headers = [h.strip() for h in matrix[0]]
        out: list[dict[str, str]] = []
        for r in matrix[1:]:
            if not any(r):
                continue
            out.append({headers[i]: (r[i] if i < len(r) else "") for i in range(len(headers)) if headers[i]})
        return out


def parse_tabular_upload(data: bytes, filename: str = "") -> list[dict[str, str]]:
    if filename.lower().endswith(".xlsx") or data[:4] == b"PK\x03\x04":
        return parse_xlsx_bytes(data)
    text = data.decode("utf-8", errors="replace").lstrip("\ufeff")
    first_line = text.splitlines()[0] if text.strip() else ""
    delim = "\t" if ("\t" in first_line and "," not in first_line) else ","
    return [dict(r) for r in csv.DictReader(io.StringIO(text), delimiter=delim)]


def _discover_rnaseq_enrichment() -> tuple[dict[str, int], dict[int, int], dict[str, set[str]], dict[str, set[int]]]:
    reads_by_sid: dict[str, int] = defaultdict(int)
    reads_by_stt: dict[int, int] = defaultdict(int)
    ana_sids: dict[str, set[str]] = defaultdict(set)
    ana_stts: dict[str, set[int]] = defaultdict(set)

    projects_dir = get_paths()["projects_dir"]
    if not projects_dir.is_dir():
        return reads_by_sid, reads_by_stt, ana_sids, ana_stts

    seq_csv = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "input" / "provenance" / "sequencing_runs" / "all_samples_sequenced.csv"
    if seq_csv.is_file():
        _assert_not_restricted(seq_csv)
        try:
            with seq_csv.open("r", encoding="utf-8", errors="replace") as fh:
                for sr in csv.DictReader(fh):
                    raw_r = (sr.get("reads") or "").strip()
                    if not raw_r:
                        continue
                    try:
                        rd = int(float(raw_r))
                    except ValueError:
                        continue
                    sid = (sr.get("sample_id") or "").strip()
                    dsid = (sr.get("demux_sample_id") or "").strip()
                    if sid:
                        reads_by_sid[sid] += rd
                    if dsid and dsid != sid:
                        reads_by_sid[dsid] += rd
                    tok = (
                        sid[:6]
                        if len(sid) >= 6 and sid[:6].isdigit()
                        else (dsid[:6] if len(dsid) >= 6 and dsid[:6].isdigit() else "")
                    )
                    if tok:
                        reads_by_stt[int(tok)] += rd
        except OSError:
            pass

    def _add_ana_id(pslug: str, raw_id: str) -> None:
        c = (raw_id or "").strip().strip('"')
        if not c:
            return
        ana_sids[pslug].add(c)
        if len(c) >= 6 and c[:6].isdigit():
            ana_stts[pslug].add(int(c[:6]))

    # 1. Unknown_Primary: prefer post-QC INCLUDE working set in input/discovery/metadata.csv (368 libs; SU002_B1 TUM dropped)
    up_meta = projects_dir / "Unknown_Primary" / "input" / "discovery" / "metadata.csv"
    up_counts = projects_dir / "Unknown_Primary" / "input" / "discovery" / "counts.csv"
    if up_meta.is_file():
        _assert_not_restricted(up_meta)
        try:
            with up_meta.open("r", encoding="utf-8", errors="replace") as fh:
                for r in csv.DictReader(fh):
                    sid = (r.get("") or r.get("library") or "").strip()
                    rem = (r.get("remark") or "").strip()
                    blk = (r.get("block_id") or "").strip()
                    dtype = (r.get("dissection_type") or "").strip().upper()
                    if not rem.startswith("INCLUDE"):
                        continue
                    if blk == "SU002_B1" and dtype == "TUM":
                        continue
                    _add_ana_id("Unknown_Primary", sid)
        except OSError:
            pass
    elif up_counts.is_file():
        _assert_not_restricted(up_counts)
        try:
            with up_counts.open("r", encoding="utf-8", errors="replace") as fh:
                for col in next(csv.reader(fh), [])[1:]:
                    _add_ana_id("Unknown_Primary", col)
        except OSError:
            pass

    # 2. Nasal_Polyp: prefer post-QC selected matrices in 2_bioinformatics/split/NP_AP_*_QC/
    np_lcm_qc = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "split" / "NP_AP_LCM_QC" / "NP_AP_LCM_selected_gene_counts.csv"
    np_bulk_qc = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "split" / "NP_AP_Bulk_QC" / "NP_AP_Bulk_selected_gene_counts.csv"
    np_raw_counts = projects_dir / "Nasal_Polyp" / "2_bioinformatics" / "input" / "gene_counts.csv"
    np_sources = [f for f in (np_lcm_qc, np_bulk_qc) if f.is_file()] or ([np_raw_counts] if np_raw_counts.is_file() else [])
    for cf in np_sources:
        _assert_not_restricted(cf)
        try:
            with cf.open("r", encoding="utf-8", errors="replace") as fh:
                for col in next(csv.reader(fh), [])[1:]:
                    _add_ana_id("Nasal_Polyp", col)
        except OSError:
            pass

    # 3. Sinonasal_Malignancies, Sequencing_First, Liposarcoma
    known_count_relpaths: dict[str, list[str]] = {
        "Sinonasal_Malignancies": [
            "2_bioinformatics/input/cohort/bulk/bulk_gene_counts.csv",
            "2_bioinformatics/input/cohort/lcm/lcm_gene_counts.csv",
        ],
        "Sequencing_First": ["2_bioinformatics/input/NPC_Diagnostic/gene_counts.csv"],
        "Liposarcoma": [
            "2_lpsscore/data/NUS/blinded_gene_counts.csv",
            "2_lpsscore/data/NUS/bulk_lcm_gene_counts.csv",
        ],
    }
    for pslug, rels in known_count_relpaths.items():
        for rel in rels:
            cf = projects_dir / pslug / rel
            if not cf.is_file():
                continue
            _assert_not_restricted(cf)
            try:
                with cf.open("r", encoding="utf-8", errors="replace") as fh:
                    hdr = next(csv.reader(fh), [])
                for col in hdr[1:]:
                    _add_ana_id(pslug, col)
            except OSError:
                pass

    ip_meta = projects_dir / "Inverted_Papilloma" / "2_final_analysis" / "input" / "sample_metadata.csv"
    if ip_meta.is_file():
        _assert_not_restricted(ip_meta)
        try:
            with ip_meta.open("r", encoding="utf-8", errors="replace") as fh:
                for r in csv.DictReader(fh):
                    lid = (r.get("library_id") or "").strip()
                    if lid:
                        ana_sids["Inverted_Papilloma"].add(lid)
                        if lid.isdigit():
                            ana_stts["Inverted_Papilloma"].add(int(lid))
        except OSError:
            pass

    return reads_by_sid, reads_by_stt, ana_sids, ana_stts


def _pick_col(row: dict[str, Any], *names: str) -> str:
    lower_map = {k.lower().strip(): v for k, v in row.items() if k}
    for n in names:
        if n in row and row[n] is not None:
            return str(row[n]).strip()
        low = n.lower().strip()
        if low in lower_map and lower_map[low] is not None:
            return str(lower_map[low]).strip()
    return ""


def import_rnaseq_data(
    data: bytes,
    filename: str = "",
    default_project_slug: str = "",
    auto_create_projects: bool = True,
) -> dict[str, Any]:
    rows = parse_tabular_upload(data, filename=filename)
    if not rows:
        raise ValueError("Uploaded file contains no library rows")

    reads_by_sid, reads_by_stt, ana_sids, ana_stts = _discover_rnaseq_enrichment()
    ts = now_iso()

    upserted = 0
    lcm_cnt = 0
    bulk_cnt = 0
    seq_cnt = 0
    prep_cnt = 0
    hold_cnt = 0
    skipped = 0
    projects_touched: set[str] = set()
    observed_comps: dict[str, Counter[str]] = defaultdict(Counter)

    with connect() as conn:
        existing_projs: dict[str, str] = {}
        for pr in conn.execute("SELECT slug, name FROM projects").fetchall():
            existing_projs[pr["slug"].lower()] = pr["slug"]
            existing_projs[pr["name"].lower().replace(" ", "_")] = pr["slug"]
            existing_projs[pr["name"].lower()] = pr["slug"]

        def _resolve_proj(raw_code: str, raw_cohort: str) -> tuple[str, str]:
            code_up = raw_code.strip().upper()
            cohort_up = raw_cohort.strip().upper()
            if code_up in RNASEQ_PROJECT_CODE_MAP:
                mapped_slug, mapped_cohort = RNASEQ_PROJECT_CODE_MAP[code_up]
                return mapped_slug, (cohort_up or mapped_cohort)
            if raw_code.strip():
                key = raw_code.strip().lower()
                key_u = key.replace(" ", "_")
                if key in existing_projs:
                    return existing_projs[key], cohort_up
                if key_u in existing_projs:
                    return existing_projs[key_u], cohort_up
                if auto_create_projects:
                    slug = re.sub(r"[^A-Za-z0-9_\-]+", "_", raw_code.strip()).strip("_")
                    return slug, cohort_up
            return default_project_slug.strip(), cohort_up

        for row in rows:
            sample_id = _pick_col(row, "sample_ID", "sample_id", "library_id")
            block_id = _pick_col(row, "sample_block", "block_id", "block")
            if not sample_id or not block_id or "/" in block_id or "\\" in block_id or SURGICAL_BLOCK_RE.match(block_id):
                skipped += 1
                continue

            raw_proj = _pick_col(row, "project", "project_slug")
            raw_cohort = _pick_col(row, "cohort", "subgroup")
            pslug, cohort = _resolve_proj(raw_proj, raw_cohort)
            if not pslug:
                skipped += 1
                continue

            if pslug.lower() not in existing_projs:
                if not auto_create_projects:
                    skipped += 1
                    continue
                disp_name = pslug.replace("_", " ")
                conn.execute(
                    """
                    INSERT INTO projects (slug, name, compartments_json, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(slug) DO NOTHING
                    """,
                    (pslug, disp_name, json.dumps(["ROI"]), ts),
                )
                existing_projs[pslug.lower()] = pslug

            input_type = _pick_col(row, "input_type")
            raw_lib_type = _pick_col(row, "lib_type", "type").upper()
            if raw_lib_type in RNASEQ_TYPES:
                lib_type = raw_lib_type
            elif input_type == "pre_isolated_RNA":
                lib_type = "BULK"
            else:
                lib_type = "LCM"
            if not input_type:
                input_type = "pre_isolated_RNA" if lib_type == "BULK" else "FFPE_tissue_block_sections"

            raw_comp = _pick_col(row, "dissection_index", "compartment", "roi").upper()
            if lib_type == "BULK" and raw_comp in ("", "NA"):
                compartment = "BULK"
            else:
                compartment = raw_comp or ("BULK" if lib_type == "BULK" else "ROI")

            raw_pool = _pick_col(row, "Pooling#", "pooling_date", "pooling")
            raw_status = _pick_col(row, "status").lower()
            if raw_status in RNASEQ_STATUSES:
                status = raw_status
                pooling_date = "" if raw_pool.upper() == "NA" else raw_pool
            else:
                if not raw_pool:
                    status = "prepped"
                    pooling_date = ""
                elif raw_pool.upper() in ("NA", "N/A", "#N/A"):
                    status = "hold"
                    pooling_date = ""
                else:
                    status = "sequenced"
                    pooling_date = raw_pool

            stt = _clean_opt_int(_pick_col(row, "STT", "stt"))
            if stt is None and len(sample_id) >= 6 and sample_id[:6].isdigit():
                stt = int(sample_id[:6])

            seq_reads = _clean_opt_int(_pick_col(row, "sequenced_reads", "reads"))
            if seq_reads is None and status == "sequenced":
                seq_reads = reads_by_sid.get(sample_id) or (reads_by_stt.get(stt) if stt is not None else None)

            raw_ana = _pick_col(row, "in_analysis").lower()
            if raw_ana in ("1", "true", "yes", "y"):
                in_ana = 1
            elif raw_ana in ("0", "false", "no", "n"):
                in_ana = 0
            else:
                in_ana = (
                    1
                    if (sample_id in ana_sids.get(pslug, set()) or (stt is not None and stt in ana_stts.get(pslug, set())))
                    else 0
                )

            pcr_idx = _pick_col(row, "index", "pcr_index")
            if pcr_idx.upper() == "NA":
                pcr_idx = ""
            batch_no = _pick_col(row, "batch_no", "batch_id", "batch")
            if batch_no.upper() == "NA":
                batch_no = ""
            prot_ver = _pick_col(row, "protocol_version")
            if prot_ver.upper() == "NA":
                prot_ver = ""

            raw_qpcr = _pick_col(row, "qPCR_conc_nM", "qpcr_nm")
            qpcr_val = _clean_opt_float(raw_qpcr)
            row_notes = _pick_col(row, "notes")
            if qpcr_val is None and raw_qpcr and raw_qpcr.upper() not in ("NA", "N/A", "#N/A", "-"):
                tag = f"qPCR: {raw_qpcr}"
                row_notes = f"{row_notes}; {tag}".strip("; ") if row_notes and tag not in row_notes else (row_notes or tag)

            conn.execute(
                """
                INSERT INTO rnaseq_libraries (
                    project_slug, cohort, stt, sample_id, lib_type, input_type,
                    block_id, block_year, compartment, status, prep_date,
                    protocol_version, batch_no, area, pcr_index, ts4200_pct,
                    fragment_bp, qpcr_nm, pooling_date, sequenced_reads,
                    in_analysis, old_id, notes, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sample_id) DO UPDATE SET
                    project_slug=excluded.project_slug,
                    cohort=excluded.cohort,
                    stt=excluded.stt,
                    lib_type=excluded.lib_type,
                    input_type=excluded.input_type,
                    block_id=excluded.block_id,
                    block_year=excluded.block_year,
                    compartment=excluded.compartment,
                    status=excluded.status,
                    prep_date=excluded.prep_date,
                    protocol_version=excluded.protocol_version,
                    batch_no=excluded.batch_no,
                    area=excluded.area,
                    pcr_index=excluded.pcr_index,
                    ts4200_pct=excluded.ts4200_pct,
                    fragment_bp=excluded.fragment_bp,
                    qpcr_nm=excluded.qpcr_nm,
                    pooling_date=excluded.pooling_date,
                    sequenced_reads=COALESCE(excluded.sequenced_reads, rnaseq_libraries.sequenced_reads),
                    in_analysis=excluded.in_analysis,
                    old_id=CASE WHEN excluded.old_id != '' THEN excluded.old_id ELSE rnaseq_libraries.old_id END,
                    notes=CASE WHEN excluded.notes != '' THEN excluded.notes ELSE rnaseq_libraries.notes END,
                    updated_at=excluded.updated_at
                """,
                (
                    pslug,
                    cohort,
                    stt,
                    sample_id,
                    lib_type,
                    input_type,
                    block_id,
                    _clean_opt_int(_pick_col(row, "block_year")),
                    compartment,
                    status,
                    _pick_col(row, "date", "prep_date"),
                    prot_ver,
                    batch_no,
                    _clean_opt_float(_pick_col(row, "microdissected_area_total", "area")),
                    pcr_idx,
                    _clean_opt_float(_pick_col(row, "TS4200_integrated_area_%", "ts4200_pct")),
                    _clean_opt_float(_pick_col(row, "average_fragment_size", "fragment_bp")),
                    qpcr_val,
                    pooling_date,
                    seq_reads,
                    in_ana,
                    _pick_col(row, "old_id"),
                    row_notes,
                    ts,
                ),
            )

            upserted += 1
            projects_touched.add(pslug)
            if lib_type == "BULK":
                bulk_cnt += 1
            else:
                lcm_cnt += 1
                if compartment and compartment != "BULK":
                    observed_comps[pslug][compartment] += 1
            if status == "sequenced":
                seq_cnt += 1
            elif status == "prepped":
                prep_cnt += 1
            else:
                hold_cnt += 1

        # Refresh project compartments_json from actual observed LCM compartments
        for pslug, comp_counter in observed_comps.items():
            ordered_comps = [c for c, _ in comp_counter.most_common()]
            if ordered_comps:
                conn.execute(
                    "UPDATE projects SET compartments_json = ?, updated_at = ? WHERE slug = ?",
                    (json.dumps(ordered_comps), ts, pslug),
                )

    return {
        "libraries_upserted": upserted,
        "lcm_count": lcm_cnt,
        "bulk_count": bulk_cnt,
        "sequenced_count": seq_cnt,
        "prepped_count": prep_cnt,
        "hold_count": hold_cnt,
        "rows_skipped": skipped,
        "projects_touched": sorted(projects_touched),
    }


def export_rnaseq_csv(
    project_slug: str | None = None,
    lib_type: str | None = None,
    cohort: str | None = None,
    status_filter: str | None = None,
    compartment: str | None = None,
    batch_no: str | None = None,
    search: str | None = None,
) -> str:
    view = get_rnaseq_view(
        project_slug=project_slug,
        lib_type=lib_type,
        cohort=cohort,
        status_filter=status_filter,
        compartment=compartment,
        batch_no=batch_no,
        search=search,
    )
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "project_slug",
            "cohort",
            "stt",
            "sample_id",
            "lib_type",
            "input_type",
            "block_id",
            "block_year",
            "compartment",
            "status",
            "prep_date",
            "protocol_version",
            "batch_no",
            "area",
            "pcr_index",
            "ts4200_pct",
            "fragment_bp",
            "qpcr_nm",
            "pooling_date",
            "sequenced_reads",
            "in_analysis",
            "old_id",
            "notes",
        ]
    )
    for lib in view["libraries"]:
        writer.writerow(
            [
                lib["project_slug"],
                lib["cohort"],
                lib["stt"] if lib["stt"] is not None else "",
                lib["sample_id"],
                lib["lib_type"],
                lib["input_type"],
                lib["block_id"],
                lib["block_year"] if lib["block_year"] is not None else "",
                lib["compartment"],
                lib["status"],
                lib["prep_date"],
                lib["protocol_version"],
                lib["batch_no"],
                lib["area"] if lib["area"] is not None else "",
                lib["pcr_index"],
                lib["ts4200_pct"] if lib["ts4200_pct"] is not None else "",
                lib["fragment_bp"] if lib["fragment_bp"] is not None else "",
                round(lib["qpcr_nm"], 3) if lib["qpcr_nm"] is not None else "",
                lib["pooling_date"],
                lib["sequenced_reads"] if lib["sequenced_reads"] is not None else "",
                1 if lib["in_analysis"] else 0,
                lib["old_id"],
                lib["notes"],
            ]
        )
    return buf.getvalue()


def export_project_block_summary_csv(project_slug: str, cohort: str | None = None) -> str:
    summary = get_project_rnaseq_summary(project_slug=project_slug, cohort=cohort)
    comps = summary["compartments"]
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(
        [
            "project_slug",
            "block_id",
            "cohort",
            "block_year",
            "dissection_complete",
            "prepared",
            "sequenced",
            "unsequenced",
            "in_analysis",
            *[f"{c}_in_analysis" for c in comps],
            *[f"{c}_prepared" for c in comps],
            "remark",
        ]
    )
    for blk in summary["lcm_blocks"]:
        cmap = {c["compartment"]: c for c in blk["compartments"]}
        writer.writerow(
            [
                summary["project_slug"],
                blk["block_id"],
                blk["cohort"],
                blk["block_year"] if blk["block_year"] is not None else "",
                "complete" if blk["dissection_complete"] else "incomplete",
                blk["prepared"],
                blk["sequenced"],
                blk["unsequenced"],
                blk["in_analysis"],
                *[cmap.get(c, {}).get("in_analysis", 0) for c in comps],
                *[cmap.get(c, {}).get("prepared", 0) for c in comps],
                blk["remark"],
            ]
        )
    return buf.getvalue()
