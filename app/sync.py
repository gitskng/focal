from __future__ import annotations

import csv
import io
import json
import re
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


def _parse_readme_summary(readme_path: Path) -> tuple[str, str]:
    _assert_not_restricted(readme_path)
    if not readme_path.is_file():
        return "", ""
    lines = readme_path.read_text(encoding="utf-8", errors="replace").splitlines()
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
    return title, summary


def _parse_changelog(changelog_path: Path, max_entries: int = 5) -> list[dict[str, Any]]:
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
            if len(current["bullets"]) < 3:
                bullet = s[2:].strip()
                if len(bullet) > 220:
                    bullet = bullet[:217].rstrip() + "..."
                current["bullets"].append(bullet)
    if current and len(entries) < max_entries:
        entries.append(current)
    return entries


def _infer_default_compartments(slug: str, readme_text: str) -> list[str]:
    low = f"{slug} {readme_text}".lower()
    if "gland" in low or "polyp" in low or "papilloma" in low:
        return ["EPITHELIAL", "STROMA", "GLAND", "IMMUNE"]
    return ["TUMOR", "STROMA", "EPITHELIAL", "IMMUNE"]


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

            readme_title, readme_summary = _parse_readme_summary(entry / "README.md")
            changelog = _parse_changelog(entry / "CHANGELOG.md")
            display_name = name.replace("_", " ")
            if readme_title and " - " in readme_title:
                # Keep clean project folder name while preserving subtitle in summary if helpful
                subtitle = readme_title.split(" - ", 1)[1].strip()
                if subtitle and not readme_summary.startswith(subtitle):
                    readme_summary = f"{subtitle}. {readme_summary}".strip()

            existing = conn.execute("SELECT slug FROM projects WHERE slug = ?", (name,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE projects
                    SET folder_path = ?, readme_summary = ?, changelog_json = ?, synced_at = ?
                    WHERE slug = ?
                    """,
                    (str(entry), readme_summary, json.dumps(changelog), ts, name),
                )
            else:
                comps = _infer_default_compartments(name, readme_summary)
                conn.execute(
                    """
                    INSERT INTO projects (
                        slug, name, folder_path, archived, compartments_json,
                        readme_summary, changelog_json, synced_at, updated_at
                    ) VALUES (?, ?, ?, 0, ?, ?, ?, ?, ?)
                    """,
                    (name, display_name, str(entry), json.dumps(comps), readme_summary, json.dumps(changelog), ts, ts),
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
    """
    Import blocks and/or compartment targets from CSV text.
    Supports two modes via mapping["mode"]:
      - "targets" (default): one row per target/library (e.g. metadata_draft.csv or exported Focal CSV)
      - "blocks": one row per block inventory (e.g. he_inventory.csv)
    """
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
        if not bid:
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
