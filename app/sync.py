from __future__ import annotations

import csv
import html
import io
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from .db import (
    LCM_STATUSES,
    connect,
    get_lcm_matrix,
    get_paths,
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
