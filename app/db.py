from __future__ import annotations

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import date, datetime, timedelta
from pathlib import Path
import shutil
from typing import Any, Iterator

APP_ROOT = Path(__file__).resolve().parent.parent

LCM_STATUSES = ("need", "queued", "redo", "hold", "dissected", "qc_passed", "sequenced")
NEED_STATUSES = ("need", "queued", "redo")
HAVE_STATUSES = ("dissected", "qc_passed", "sequenced")
RNASEQ_STATUSES = ("sequenced", "prepped", "hold")
RNASEQ_TYPES = ("LCM", "BULK")
TASK_STATUSES = ("planned", "in_progress", "done", "skipped")
EVENT_CATEGORIES = ("event", "leave", "conference", "maintenance", "holiday")

_CURRENT_USER: ContextVar[dict[str, Any] | None] = ContextVar("focal_current_user", default=None)


def load_local_env() -> None:
    env_file = Path.home() / ".config" / "focal.env"
    if not env_file.is_file():
        return
    for raw in env_file.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        v = v.strip().strip('"').strip("'")
        if k and k not in os.environ:
            os.environ[k] = v


load_local_env()


@contextmanager
def user_scope(user: dict[str, Any] | None) -> Iterator[None]:
    tok = _CURRENT_USER.set(user)
    try:
        yield
    finally:
        _CURRENT_USER.reset(tok)


def current_user() -> dict[str, Any] | None:
    return _CURRENT_USER.get()


def default_projects_dir() -> Path:
    raw = (
        os.environ.get("FOCAL_PROJECTS_DIR", "").strip()
        or os.environ.get("FOCAL_DEFAULT_PROJECTS_DIR", "").strip()
    )
    return Path(raw).expanduser() if raw else (Path.home() / "Projects")


def get_paths() -> dict[str, Path]:
    data_dir = Path(os.environ.get("FOCAL_DATA_DIR", APP_ROOT / "data"))
    base_protocols_dir = Path(os.environ.get("FOCAL_PROTOCOLS_DIR", APP_ROOT / "protocols"))
    user = _CURRENT_USER.get()
    if user:
        uname = user["username"]
        users_db_dir = data_dir / "users"
        users_db_dir.mkdir(parents=True, exist_ok=True)
        db_path = users_db_dir / f"{uname}.db"
        protocols_dir = base_protocols_dir / "users" / uname
        is_new_pdir = not protocols_dir.exists()
        protocols_dir.mkdir(parents=True, exist_ok=True)
        starter = base_protocols_dir / "_example_sop.md"
        if is_new_pdir and starter.is_file():
            shutil.copy2(starter, protocols_dir / "_example_sop.md")
        pdir_str = (user.get("projects_dir") or "").strip()
        projects_dir = Path(pdir_str).expanduser() if pdir_str else default_projects_dir()
    else:
        data_dir.mkdir(parents=True, exist_ok=True)
        base_protocols_dir.mkdir(parents=True, exist_ok=True)
        db_path = data_dir / "focal.db"
        protocols_dir = base_protocols_dir
        projects_dir = default_projects_dir()
    return {
        "data_dir": data_dir,
        "db_path": db_path,
        "protocols_dir": protocols_dir,
        "projects_dir": projects_dir,
    }


def now_iso() -> str:
    return datetime.now().replace(microsecond=0).isoformat()


def today_iso() -> str:
    return date.today().isoformat()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    db_path = get_paths()["db_path"]
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS projects (
    slug TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    folder_path TEXT NOT NULL DEFAULT '',
    archived INTEGER NOT NULL DEFAULT 0,
    compartments_json TEXT NOT NULL DEFAULT '["EPITHELIAL","STROMA","TUMOR","IMMUNE"]',
    milestone TEXT NOT NULL DEFAULT '',
    blocker TEXT NOT NULL DEFAULT '',
    next_action TEXT NOT NULL DEFAULT '',
    funnel_overrides_json TEXT NOT NULL DEFAULT '{}',
    readme_summary TEXT NOT NULL DEFAULT '',
    readme_full TEXT NOT NULL DEFAULT '',
    last_updated TEXT NOT NULL DEFAULT '',
    changelog_json TEXT NOT NULL DEFAULT '[]',
    reports_json TEXT NOT NULL DEFAULT '[]',
    report_prefs_json TEXT NOT NULL DEFAULT '{}',
    inputs_json TEXT NOT NULL DEFAULT '{}',
    synced_at TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS lcm_blocks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_slug TEXT NOT NULL REFERENCES projects(slug) ON DELETE CASCADE,
    block_id TEXT NOT NULL,
    slide_id TEXT NOT NULL DEFAULT '',
    subgroup TEXT NOT NULL DEFAULT '',
    default_assay TEXT NOT NULL DEFAULT 'RNA',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(project_slug, block_id)
);

CREATE TABLE IF NOT EXISTS lcm_targets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    block_ref_id INTEGER NOT NULL REFERENCES lcm_blocks(id) ON DELETE CASCADE,
    compartment TEXT NOT NULL,
    assay TEXT NOT NULL DEFAULT 'RNA',
    status TEXT NOT NULL DEFAULT 'need',
    slide_id TEXT NOT NULL DEFAULT '',
    target_amount REAL,
    collected_amount REAL,
    unit TEXT NOT NULL DEFAULT 'cells',
    cap_tube_id TEXT NOT NULL DEFAULT '',
    batch_id TEXT NOT NULL DEFAULT '',
    rin REAL,
    qubit REAL,
    library_id TEXT NOT NULL DEFAULT '',
    library_status TEXT NOT NULL DEFAULT '',
    dissected_at TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(block_ref_id, compartment)
);

CREATE TABLE IF NOT EXISTS experiment_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    steps_json TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS experiments (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_slug TEXT REFERENCES projects(slug) ON DELETE SET NULL,
    title TEXT NOT NULL,
    batch_id TEXT NOT NULL DEFAULT '',
    start_date TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id INTEGER REFERENCES experiments(id) ON DELETE CASCADE,
    project_slug TEXT REFERENCES projects(slug) ON DELETE SET NULL,
    protocol_slug TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    scheduled_date TEXT NOT NULL,
    start_time TEXT NOT NULL DEFAULT '',
    duration_min INTEGER NOT NULL DEFAULT 60,
    status TEXT NOT NULL DEFAULT 'planned',
    completed_at TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS protocol_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    protocol_slug TEXT NOT NULL,
    protocol_title TEXT NOT NULL DEFAULT '',
    experiment_id INTEGER REFERENCES experiments(id) ON DELETE SET NULL,
    task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    project_slug TEXT REFERENCES projects(slug) ON DELETE SET NULL,
    batch_id TEXT NOT NULL DEFAULT '',
    sample_count INTEGER NOT NULL DEFAULT 8,
    overage_pct REAL NOT NULL DEFAULT 10.0,
    checked_steps_json TEXT NOT NULL DEFAULT '[]',
    deviation_notes TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active',
    started_at TEXT NOT NULL,
    completed_at TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS blocked_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    start_date TEXT NOT NULL,
    end_date TEXT NOT NULL,
    start_time TEXT NOT NULL DEFAULT '',
    end_time TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'event',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_date_status ON tasks(scheduled_date, status);
CREATE INDEX IF NOT EXISTS idx_blocked_events_dates ON blocked_events(start_date, end_date);
CREATE INDEX IF NOT EXISTS idx_lcm_blocks_project ON lcm_blocks(project_slug);
CREATE INDEX IF NOT EXISTS idx_lcm_targets_status ON lcm_targets(status);

CREATE TABLE IF NOT EXISTS rnaseq_libraries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_slug TEXT NOT NULL REFERENCES projects(slug) ON DELETE CASCADE,
    cohort TEXT NOT NULL DEFAULT '',
    stt INTEGER,
    sample_id TEXT NOT NULL UNIQUE,
    lib_type TEXT NOT NULL DEFAULT 'LCM',
    input_type TEXT NOT NULL DEFAULT 'FFPE_tissue_block_sections',
    block_id TEXT NOT NULL,
    block_year INTEGER,
    compartment TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'prepped',
    prep_date TEXT NOT NULL DEFAULT '',
    protocol_version TEXT NOT NULL DEFAULT '',
    batch_no TEXT NOT NULL DEFAULT '',
    area REAL,
    pcr_index TEXT NOT NULL DEFAULT '',
    ts4200_pct REAL,
    fragment_bp REAL,
    qpcr_nm REAL,
    pooling_date TEXT NOT NULL DEFAULT '',
    sequenced_reads INTEGER,
    mapped_reads INTEGER,
    transcripts_detected INTEGER,
    in_analysis INTEGER NOT NULL DEFAULT 0,
    old_id TEXT NOT NULL DEFAULT '',
    notes TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rnaseq_proj_type ON rnaseq_libraries(project_slug, lib_type, block_id);
CREATE INDEX IF NOT EXISTS idx_rnaseq_status ON rnaseq_libraries(status);

CREATE TABLE IF NOT EXISTS rnaseq_block_status (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_slug TEXT NOT NULL REFERENCES projects(slug) ON DELETE CASCADE,
    block_id TEXT NOT NULL,
    dissection_complete INTEGER NOT NULL DEFAULT 0,
    dissection_queue_json TEXT NOT NULL DEFAULT '{}',
    dissection_priority INTEGER NOT NULL DEFAULT 0,
    remark TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL,
    UNIQUE(project_slug, block_id)
);

CREATE INDEX IF NOT EXISTS idx_rnaseq_block_status_proj ON rnaseq_block_status(project_slug);

CREATE TABLE IF NOT EXISTS user_kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL DEFAULT '',
    updated_at TEXT NOT NULL DEFAULT ''
);
"""

DEFAULT_TEMPLATES = [
    {
        "name": "FFPE LCM -> SMART-3SEQ",
        "description": "4-day FFPE PEN-membrane sectioning, staining, laser capture, and SMART-3SEQ library workflow",
        "steps": [
            {"day_offset": 0, "title": "Section FFPE blocks onto PEN membrane slides & bake", "duration_min": 90, "start_time": "09:30", "protocol_slug": "_example_sop"},
            {"day_offset": 1, "title": "Deparaffinize, rapid stain & LCM capture session", "duration_min": 180, "start_time": "09:30", "protocol_slug": "_example_sop"},
            {"day_offset": 2, "title": "FFPE lysis & SMART-3SEQ library preparation", "duration_min": 240, "start_time": "10:00", "protocol_slug": ""},
            {"day_offset": 3, "title": "Qubit / TapeStation library QC & pooling", "duration_min": 90, "start_time": "14:00", "protocol_slug": ""},
        ],
    },
    {
        "name": "Fresh Tissue RNA + Protein Split",
        "description": "Paired RNA extraction + protein lysate / Western / Olink prep from fresh tissue",
        "steps": [
            {"day_offset": 0, "title": "Homogenize tissue; split paired RNA & protein lysate aliquots", "duration_min": 120, "start_time": "10:00", "protocol_slug": ""},
            {"day_offset": 1, "title": "RNA QC + BCA protein quantification & Western/Olink staging", "duration_min": 150, "start_time": "10:00", "protocol_slug": ""},
        ],
    },
    {
        "name": "IHC / H&E Validation Batch",
        "description": "2-day staining + slide scanning run",
        "steps": [
            {"day_offset": 0, "title": "Deparaffinize, antigen retrieval & overnight primary antibody", "duration_min": 150, "start_time": "13:30", "protocol_slug": ""},
            {"day_offset": 1, "title": "Secondary detection, counterstain, coverslip & scan", "duration_min": 180, "start_time": "09:30", "protocol_slug": ""},
        ],
    },
]


def init_db() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA_SQL)
        existing_cols = {r["name"] for r in conn.execute("PRAGMA table_info(projects)").fetchall()}
        for col_name, col_def in (
            ("readme_full", "TEXT NOT NULL DEFAULT ''"),
            ("last_updated", "TEXT NOT NULL DEFAULT ''"),
            ("reports_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("report_prefs_json", "TEXT NOT NULL DEFAULT '{}'"),
            ("inputs_json", "TEXT NOT NULL DEFAULT '{}'"),
        ):
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE projects ADD COLUMN {col_name} {col_def}")

        bstat_cols = {r["name"] for r in conn.execute("PRAGMA table_info(rnaseq_block_status)").fetchall()}
        if "dissection_queue_json" not in bstat_cols:
            conn.execute("ALTER TABLE rnaseq_block_status ADD COLUMN dissection_queue_json TEXT NOT NULL DEFAULT '{}'")
        if "dissection_priority" not in bstat_cols:
            conn.execute("ALTER TABLE rnaseq_block_status ADD COLUMN dissection_priority INTEGER NOT NULL DEFAULT 0")

        ev_cols = {r["name"] for r in conn.execute("PRAGMA table_info(blocked_events)").fetchall()}
        for col_name in ("start_time", "end_time"):
            if col_name not in ev_cols:
                conn.execute(f"ALTER TABLE blocked_events ADD COLUMN {col_name} TEXT NOT NULL DEFAULT ''")

        rlib_cols = {r["name"] for r in conn.execute("PRAGMA table_info(rnaseq_libraries)").fetchall()}
        for col_name, col_def in (
            ("mapped_reads", "INTEGER"),
            ("transcripts_detected", "INTEGER"),
        ):
            if col_name not in rlib_cols:
                conn.execute(f"ALTER TABLE rnaseq_libraries ADD COLUMN {col_name} {col_def}")

        count = conn.execute("SELECT COUNT(*) FROM experiment_templates").fetchone()[0]
        if count == 0:
            ts = now_iso()
            for tpl in DEFAULT_TEMPLATES:
                conn.execute(
                    "INSERT INTO experiment_templates (name, description, steps_json, created_at) VALUES (?, ?, ?, ?)",
                    (tpl["name"], tpl["description"], json.dumps(tpl["steps"]), ts),
                )


def natural_sort_key(val: str) -> list[tuple[int, int | str, int]]:
    parts = [p for p in re.split(r"(\d+)", (val or "").strip()) if p != ""]
    return [(0, int(p), len(p)) if p.isdigit() else (1, p.lower(), 0) for p in parts]


def _row_to_project(row: sqlite3.Row, funnel_live: dict[str, int] | None = None) -> dict[str, Any]:
    d = dict(row)
    d["archived"] = bool(d["archived"])
    d["compartments"] = json.loads(d.pop("compartments_json") or "[]")
    overrides = json.loads(d.pop("funnel_overrides_json") or "{}")
    d["changelog"] = json.loads(d.pop("changelog_json") or "[]")
    raw_reports = json.loads(d.pop("reports_json", "[]") or "[]")
    rep_prefs = json.loads(d.pop("report_prefs_json", "{}") or "{}")
    hidden_rels = set(rep_prefs.get("hidden") or [])
    custom_titles = rep_prefs.get("titles") or {}
    visible_reports: list[dict[str, Any]] = []
    hidden_reports: list[dict[str, Any]] = []
    for r in raw_reports:
        rc = dict(r)
        rel = rc.get("rel_path") or ""
        if rel in custom_titles and str(custom_titles[rel]).strip():
            rc["original_title"] = rc.get("title") or ""
            rc["title"] = str(custom_titles[rel]).strip()
        if rel in hidden_rels:
            hidden_reports.append(rc)
        else:
            visible_reports.append(rc)
    d["reports"] = visible_reports
    d["hidden_reports"] = hidden_reports
    d["inputs"] = json.loads(d.pop("inputs_json", "{}") or "{}")
    default_live = {
        "blocks": 0,
        "dissected": 0,
        "qc_passed": 0,
        "sequenced": 0,
        "analyzed": 0,
        "need_targets": 0,
        "queued_targets": 0,
        "libraries_total": 0,
        "libraries_lcm": 0,
        "libraries_bulk": 0,
        "libraries_sequenced": 0,
        "libraries_prepped": 0,
        "libraries_hold": 0,
        "libraries_analyzed": 0,
    }
    live = {**default_live, **(funnel_live or {})}
    d["funnel_overrides"] = overrides
    d["funnel_live"] = live
    d["funnel"] = {
        "cases": overrides.get("cases") if overrides.get("cases") is not None else live["blocks"],
        "dissected": overrides.get("dissected") if overrides.get("dissected") is not None else live["dissected"],
        "qc_passed": overrides.get("qc_passed") if overrides.get("qc_passed") is not None else live["qc_passed"],
        "sequenced": overrides.get("sequenced") if overrides.get("sequenced") is not None else live["sequenced"],
        "analyzed": overrides.get("analyzed") if overrides.get("analyzed") is not None else live["analyzed"],
        "need_targets": live["need_targets"],
        "queued_targets": live["queued_targets"],
        "libraries_total": live["libraries_total"],
        "libraries_lcm": live["libraries_lcm"],
        "libraries_bulk": live["libraries_bulk"],
        "libraries_sequenced": live["libraries_sequenced"],
        "libraries_prepped": live["libraries_prepped"],
        "libraries_hold": live["libraries_hold"],
        "libraries_analyzed": live["libraries_analyzed"],
    }
    return d


def compute_project_funnels(conn: sqlite3.Connection) -> dict[str, dict[str, int]]:
    def _empty() -> dict[str, int]:
        return {
            "blocks": 0,
            "dissected": 0,
            "qc_passed": 0,
            "sequenced": 0,
            "analyzed": 0,
            "need_targets": 0,
            "queued_targets": 0,
            "libraries_total": 0,
            "libraries_lcm": 0,
            "libraries_bulk": 0,
            "libraries_sequenced": 0,
            "libraries_prepped": 0,
            "libraries_hold": 0,
            "libraries_analyzed": 0,
        }

    out: dict[str, dict[str, int]] = {}
    for row in conn.execute("SELECT project_slug, COUNT(*) AS c FROM lcm_blocks GROUP BY project_slug"):
        info = _empty()
        info["blocks"] = row["c"]
        out[row["project_slug"]] = info

    sql = """
        SELECT b.project_slug, b.id AS block_id, t.status
        FROM lcm_blocks b
        JOIN lcm_targets t ON t.block_ref_id = b.id
    """
    per_block: dict[tuple[str, int], set[str]] = {}
    for r in conn.execute(sql):
        ps = r["project_slug"]
        st = r["status"]
        info = out.setdefault(ps, _empty())
        if st in NEED_STATUSES:
            info["need_targets"] += 1
        if st in ("queued", "redo"):
            info["queued_targets"] += 1
        per_block.setdefault((ps, r["block_id"]), set()).add(st)

    for (ps, _bid), statuses in per_block.items():
        info = out[ps]
        if statuses & {"dissected", "qc_passed", "sequenced"}:
            info["dissected"] += 1
        if statuses & {"qc_passed", "sequenced"}:
            info["qc_passed"] += 1
        if "sequenced" in statuses:
            info["sequenced"] += 1

    # Fold in rnaseq_libraries counts (and drive block funnel when project tracks RNA-Seq libraries)
    rna_blocks: dict[str, dict[str, dict[str, bool]]] = {}
    for r in conn.execute(
        """
        SELECT project_slug, block_id, lib_type, status,
               ts4200_pct, fragment_bp, qpcr_nm, in_analysis
        FROM rnaseq_libraries
        """
    ):
        ps = r["project_slug"]
        info = out.setdefault(ps, _empty())
        st = r["status"]
        lt = r["lib_type"]
        ana = bool(r["in_analysis"])
        has_qc = (
            st == "sequenced"
            or r["ts4200_pct"] is not None
            or r["fragment_bp"] is not None
            or r["qpcr_nm"] is not None
        )
        info["libraries_total"] += 1
        if lt == "BULK":
            info["libraries_bulk"] += 1
        else:
            info["libraries_lcm"] += 1
        if st == "sequenced":
            info["libraries_sequenced"] += 1
        elif st == "prepped":
            info["libraries_prepped"] += 1
        elif st == "hold":
            info["libraries_hold"] += 1
        if ana:
            info["libraries_analyzed"] += 1

        bstate = rna_blocks.setdefault(ps, {}).setdefault(
            r["block_id"],
            {"prepped": False, "qc": False, "seq": False, "ana": False},
        )
        bstate["prepped"] = True
        if has_qc and st != "hold":
            bstate["qc"] = True
        if st == "sequenced":
            bstate["seq"] = True
            bstate["qc"] = True
        if ana:
            bstate["ana"] = True

    for ps, bmap in rna_blocks.items():
        info = out[ps]
        if info["blocks"] == 0:
            info["blocks"] = len(bmap)
            info["dissected"] = sum(1 for v in bmap.values() if v["prepped"])
            info["qc_passed"] = sum(1 for v in bmap.values() if v["qc"])
            info["sequenced"] = sum(1 for v in bmap.values() if v["seq"])
        info["analyzed"] = max(info["analyzed"], sum(1 for v in bmap.values() if v["ana"]))

    return out


def list_projects(include_archived: bool = False) -> list[dict[str, Any]]:
    with connect() as conn:
        funnels = compute_project_funnels(conn)
        where = "" if include_archived else "WHERE archived = 0"
        rows = conn.execute(f"SELECT * FROM projects {where} ORDER BY archived ASC, name ASC").fetchall()
        return [_row_to_project(r, funnels.get(r["slug"])) for r in rows]


def get_project(slug: str) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if not row:
            return None
        funnels = compute_project_funnels(conn)
        return _row_to_project(row, funnels.get(slug))


def upsert_project_manual(slug: str, name: str, compartments: list[str] | None = None) -> dict[str, Any]:
    clean_slug = slug.strip()
    if not clean_slug:
        raise ValueError("Project slug is required")
    comps = [c.strip().upper() for c in (compartments or ["EPITHELIAL", "STROMA", "TUMOR", "IMMUNE"]) if c.strip()]
    ts = now_iso()
    with connect() as conn:
        conn.execute(
            """
            INSERT INTO projects (slug, name, compartments_json, updated_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(slug) DO UPDATE SET name=excluded.name, updated_at=excluded.updated_at
            """,
            (clean_slug, name.strip() or clean_slug, json.dumps(comps), ts),
        )
    proj = get_project(clean_slug)
    assert proj is not None
    return proj


def update_project(slug: str, fields: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        existing = conn.execute("SELECT * FROM projects WHERE slug = ?", (slug,)).fetchone()
        if not existing:
            raise KeyError(f"Unknown project: {slug}")
        updates: dict[str, Any] = {"updated_at": now_iso()}
        for key in ("name", "milestone", "blocker", "next_action"):
            if key in fields and fields[key] is not None:
                updates[key] = str(fields[key]).strip()
        if "archived" in fields and fields["archived"] is not None:
            updates["archived"] = 1 if bool(fields["archived"]) else 0
        if "compartments" in fields and fields["compartments"] is not None:
            comps = fields["compartments"]
            if isinstance(comps, str):
                comps = [c.strip().upper() for c in comps.split(",") if c.strip()]
            else:
                comps = [str(c).strip().upper() for c in comps if str(c).strip()]
            updates["compartments_json"] = json.dumps(dict.fromkeys(comps) and list(dict.fromkeys(comps)) or ["ROI"])
        if "funnel_overrides" in fields and isinstance(fields["funnel_overrides"], dict):
            cleaned: dict[str, int] = {}
            for stage in ("cases", "dissected", "qc_passed", "sequenced", "analyzed"):
                val = fields["funnel_overrides"].get(stage)
                if val not in (None, ""):
                    cleaned[stage] = max(0, int(val))
            updates["funnel_overrides_json"] = json.dumps(cleaned)

        set_clause = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE projects SET {set_clause} WHERE slug = ?", (*updates.values(), slug))
    proj = get_project(slug)
    assert proj is not None
    return proj


def update_project_report_pref(
    slug: str,
    action: str,
    rel_path: str = "",
    title: str = "",
) -> dict[str, Any]:
    act = (action or "").strip().lower()
    rel = (rel_path or "").strip()
    if act not in ("rename", "remove", "restore"):
        raise ValueError(f"Invalid report action: {action}")
    if act in ("rename", "remove") and not rel:
        raise ValueError("rel_path is required")
    with connect() as conn:
        row = conn.execute("SELECT report_prefs_json FROM projects WHERE slug = ?", (slug,)).fetchone()
        if not row:
            raise KeyError(f"Unknown project: {slug}")
        prefs = json.loads(row["report_prefs_json"] or "{}")
        hidden = list(dict.fromkeys(prefs.get("hidden") or []))
        titles = dict(prefs.get("titles") or {})

        if act == "rename":
            clean_t = (title or "").strip()
            if clean_t:
                titles[rel] = clean_t
            else:
                titles.pop(rel, None)
        elif act == "remove":
            if rel not in hidden:
                hidden.append(rel)
        elif act == "restore":
            if rel in ("", "*"):
                hidden = []
            else:
                hidden = [x for x in hidden if x != rel]

        new_prefs = {"hidden": hidden, "titles": titles}
        conn.execute(
            "UPDATE projects SET report_prefs_json = ?, updated_at = ? WHERE slug = ?",
            (json.dumps(new_prefs), now_iso(), slug),
        )
    proj = get_project(slug)
    assert proj is not None
    return proj


# --- LCM Matrix & Targets ---


def upsert_lcm_block(
    project_slug: str,
    block_id: str,
    slide_id: str = "",
    subgroup: str = "",
    default_assay: str = "RNA",
    notes: str = "",
    init_compartments: list[str] | None = None,
    init_status: str = "need",
) -> dict[str, Any]:
    bid = block_id.strip()
    if not bid or "/" in bid or "\\" in bid:
        raise ValueError("Valid de-identified block_id is required")
    if init_status not in LCM_STATUSES:
        raise ValueError(f"Invalid LCM status: {init_status}")
    ts = now_iso()
    with connect() as conn:
        proj = conn.execute("SELECT slug FROM projects WHERE slug = ?", (project_slug,)).fetchone()
        if not proj:
            raise KeyError(f"Unknown project: {project_slug}")
        conn.execute(
            """
            INSERT INTO lcm_blocks (project_slug, block_id, slide_id, subgroup, default_assay, notes, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_slug, block_id) DO UPDATE SET
                slide_id = CASE WHEN excluded.slide_id != '' THEN excluded.slide_id ELSE lcm_blocks.slide_id END,
                subgroup = CASE WHEN excluded.subgroup != '' THEN excluded.subgroup ELSE lcm_blocks.subgroup END,
                default_assay = CASE WHEN excluded.default_assay != '' THEN excluded.default_assay ELSE lcm_blocks.default_assay END,
                notes = CASE WHEN excluded.notes != '' THEN excluded.notes ELSE lcm_blocks.notes END,
                updated_at = excluded.updated_at
            """,
            (project_slug, bid, slide_id.strip(), subgroup.strip(), default_assay.strip() or "RNA", notes.strip(), ts, ts),
        )
        block_row = conn.execute(
            "SELECT * FROM lcm_blocks WHERE project_slug = ? AND block_id = ?", (project_slug, bid)
        ).fetchone()
        assert block_row is not None
        if init_compartments:
            for comp in init_compartments:
                c = comp.strip().upper()
                if not c:
                    continue
                conn.execute(
                    """
                    INSERT INTO lcm_targets (block_ref_id, compartment, assay, status, slide_id, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(block_ref_id, compartment) DO NOTHING
                    """,
                    (block_row["id"], c, default_assay.strip() or "RNA", init_status, slide_id.strip(), ts),
                )
        return dict(block_row)


def update_lcm_block(block_ref_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM lcm_blocks WHERE id = ?", (block_ref_id,)).fetchone()
        if not row:
            raise KeyError(f"Unknown block id: {block_ref_id}")
        updates: dict[str, Any] = {"updated_at": now_iso()}
        for k in ("block_id", "slide_id", "subgroup", "default_assay", "notes"):
            if k in fields and fields[k] is not None:
                val = str(fields[k]).strip()
                if k == "block_id" and (not val or "/" in val or "\\" in val):
                    raise ValueError("Invalid block_id")
                updates[k] = val
        set_clause = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE lcm_blocks SET {set_clause} WHERE id = ?", (*updates.values(), block_ref_id))
        return dict(conn.execute("SELECT * FROM lcm_blocks WHERE id = ?", (block_ref_id,)).fetchone())


def delete_lcm_block(block_ref_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM lcm_blocks WHERE id = ?", (block_ref_id,))


def upsert_lcm_target(
    project_slug: str,
    block_id: str,
    compartment: str,
    fields: dict[str, Any],
) -> dict[str, Any] | None:
    comp = compartment.strip().upper()
    if not comp:
        raise ValueError("Compartment is required")
    status = str(fields.get("status", "need")).strip().lower()
    if status in ("none", "clear", "delete", ""):
        with connect() as conn:
            brow = conn.execute(
                "SELECT id FROM lcm_blocks WHERE project_slug = ? AND block_id = ?",
                (project_slug, block_id.strip()),
            ).fetchone()
            if brow:
                conn.execute(
                    "DELETE FROM lcm_targets WHERE block_ref_id = ? AND compartment = ?",
                    (brow["id"], comp),
                )
        return None
    if status not in LCM_STATUSES:
        raise ValueError(f"Status must be one of {', '.join(LCM_STATUSES)} (or 'clear')")

    block = upsert_lcm_block(project_slug, block_id)
    ts = now_iso()

    def _num(v: Any) -> float | None:
        if v in (None, ""):
            return None
        return float(v)

    with connect() as conn:
        existing = conn.execute(
            "SELECT * FROM lcm_targets WHERE block_ref_id = ? AND compartment = ?",
            (block["id"], comp),
        ).fetchone()

        def pick_str(key: str, default: str = "") -> str:
            if key in fields and fields[key] is not None:
                return str(fields[key]).strip()
            return existing[key] if existing else default

        def pick_num(key: str) -> float | None:
            if key in fields:
                return _num(fields[key])
            return existing[key] if existing else None

        dissected_at = pick_str("dissected_at", "")
        if status in HAVE_STATUSES and not dissected_at:
            dissected_at = today_iso()

        vals = (
            block["id"],
            comp,
            pick_str("assay", block.get("default_assay") or "RNA"),
            status,
            pick_str("slide_id", block.get("slide_id") or ""),
            pick_num("target_amount"),
            pick_num("collected_amount"),
            pick_str("unit", "cells"),
            pick_str("cap_tube_id"),
            pick_str("batch_id"),
            pick_num("rin"),
            pick_num("qubit"),
            pick_str("library_id"),
            pick_str("library_status"),
            dissected_at,
            pick_str("notes"),
            ts,
        )
        conn.execute(
            """
            INSERT INTO lcm_targets (
                block_ref_id, compartment, assay, status, slide_id,
                target_amount, collected_amount, unit, cap_tube_id, batch_id,
                rin, qubit, library_id, library_status, dissected_at, notes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(block_ref_id, compartment) DO UPDATE SET
                assay=excluded.assay,
                status=excluded.status,
                slide_id=excluded.slide_id,
                target_amount=excluded.target_amount,
                collected_amount=excluded.collected_amount,
                unit=excluded.unit,
                cap_tube_id=excluded.cap_tube_id,
                batch_id=excluded.batch_id,
                rin=excluded.rin,
                qubit=excluded.qubit,
                library_id=excluded.library_id,
                library_status=excluded.library_status,
                dissected_at=excluded.dissected_at,
                notes=excluded.notes,
                updated_at=excluded.updated_at
            """,
            vals,
        )
        out = conn.execute(
            "SELECT * FROM lcm_targets WHERE block_ref_id = ? AND compartment = ?",
            (block["id"], comp),
        ).fetchone()
        return dict(out) if out else None


def get_lcm_matrix(
    project_slug: str | None = None,
    status_filter: str | None = None,
    batch_id: str | None = None,
    assay: str | None = None,
    search: str | None = None,
) -> dict[str, Any]:
    with connect() as conn:
        params: list[Any] = []
        where_clauses: list[str] = []
        if project_slug:
            where_clauses.append("b.project_slug = ?")
            params.append(project_slug)
        where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""

        blocks = [
            dict(r)
            for r in conn.execute(
                f"SELECT b.*, p.name AS project_name FROM lcm_blocks b JOIN projects p ON p.slug = b.project_slug {where_sql} ORDER BY b.project_slug, b.block_id",
                params,
            ).fetchall()
        ]
        block_ids = [b["id"] for b in blocks]
        targets_by_block: dict[int, dict[str, dict[str, Any]]] = {bid: {} for bid in block_ids}
        extra_compartments: list[str] = []
        summary = {s: 0 for s in LCM_STATUSES}
        summary["blocks"] = len(blocks)

        if block_ids:
            placeholders = ",".join("?" for _ in block_ids)
            trows = conn.execute(
                f"SELECT * FROM lcm_targets WHERE block_ref_id IN ({placeholders}) ORDER BY id ASC",
                block_ids,
            ).fetchall()
            for tr in trows:
                td = dict(tr)
                st = td["status"]
                if st in summary:
                    summary[st] += 1
                targets_by_block[td["block_ref_id"]][td["compartment"]] = td
                if td["compartment"] not in extra_compartments:
                    extra_compartments.append(td["compartment"])

        base_compartments: list[str] = []
        if project_slug:
            prow = conn.execute("SELECT compartments_json FROM projects WHERE slug = ?", (project_slug,)).fetchone()
            if prow:
                base_compartments = json.loads(prow["compartments_json"] or "[]")
        else:
            for prow in conn.execute("SELECT compartments_json FROM projects WHERE archived = 0").fetchall():
                for c in json.loads(prow["compartments_json"] or "[]"):
                    if c not in base_compartments:
                        base_compartments.append(c)

        compartments = list(dict.fromkeys([*base_compartments, *extra_compartments]))

        q = (search or "").strip().lower()
        filtered_blocks: list[dict[str, Any]] = []
        for b in blocks:
            tmap = targets_by_block.get(b["id"], {})
            b["targets"] = tmap

            if assay:
                if not any(t.get("assay", "").lower() == assay.lower() for t in tmap.values()) and b.get("default_assay", "").lower() != assay.lower():
                    continue
            if batch_id:
                if not any(t.get("batch_id", "").lower() == batch_id.lower() for t in tmap.values()):
                    continue
            if status_filter:
                sf = status_filter.lower()
                statuses = {t["status"] for t in tmap.values()}
                if sf == "action_needed" and not (statuses & set(NEED_STATUSES)):
                    continue
                elif sf == "queue_only" and not (statuses & {"queued", "redo"}):
                    continue
                elif sf == "have" and not (statuses & set(HAVE_STATUSES)):
                    continue
                elif sf in LCM_STATUSES and sf not in statuses:
                    continue
            if q:
                hay = " ".join(
                    [
                        b["block_id"],
                        b["slide_id"],
                        b["subgroup"],
                        b["notes"],
                        *[
                            f"{t['compartment']} {t['cap_tube_id']} {t['batch_id']} {t['library_id']} {t['notes']}"
                            for t in tmap.values()
                        ],
                    ]
                ).lower()
                if q not in hay:
                    continue
            filtered_blocks.append(b)

        return {
            "compartments": compartments,
            "blocks": filtered_blocks,
            "summary": summary,
        }


# --- RNA-Seq Libraries (LCM & BULK) ---


def _clean_opt_float(val: Any) -> float | None:
    if val in (None, ""):
        return None
    s = str(val).strip()
    if not s or s.upper() in ("NA", "N/A", "#N/A", "BULK", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _clean_opt_int(val: Any) -> int | None:
    if val in (None, ""):
        return None
    s = str(val).strip()
    if not s or s.upper() in ("NA", "N/A", "#N/A", "-"):
        return None
    try:
        return int(round(float(s)))
    except ValueError:
        return None


def _row_to_rnaseq_lib(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["in_analysis"] = bool(d.get("in_analysis"))
    return d


def upsert_rnaseq_library(fields: dict[str, Any]) -> dict[str, Any]:
    project_slug = str(fields.get("project_slug") or "").strip()
    sample_id = str(fields.get("sample_id") or "").strip()
    block_id = str(fields.get("block_id") or "").strip()
    if not project_slug:
        raise ValueError("project_slug is required")
    if not sample_id:
        raise ValueError("sample_id is required")
    if not block_id or "/" in block_id or "\\" in block_id:
        raise ValueError("Valid de-identified block_id is required")

    raw_type = str(fields.get("lib_type") or "").strip().upper()
    input_type = str(fields.get("input_type") or "").strip()
    if raw_type not in RNASEQ_TYPES:
        raw_type = "BULK" if input_type == "pre_isolated_RNA" else "LCM"
    if not input_type:
        input_type = "pre_isolated_RNA" if raw_type == "BULK" else "FFPE_tissue_block_sections"

    raw_comp = str(fields.get("compartment") or "").strip().upper()
    if raw_type == "BULK" and raw_comp in ("", "NA"):
        compartment = "BULK"
    else:
        compartment = raw_comp or ("BULK" if raw_type == "BULK" else "ROI")

    status = str(fields.get("status") or "").strip().lower()
    pooling_date = str(fields.get("pooling_date") or "").strip()
    if pooling_date.upper() == "NA":
        pooling_date = ""
        if not status:
            status = "hold"
    if not status:
        status = "sequenced" if pooling_date else "prepped"
    if status not in RNASEQ_STATUSES:
        raise ValueError(f"status must be one of {', '.join(RNASEQ_STATUSES)}")

    cohort = str(fields.get("cohort") or "").strip().upper()
    stt = _clean_opt_int(fields.get("stt"))
    if stt is None and len(sample_id) >= 6 and sample_id[:6].isdigit():
        stt = int(sample_id[:6])

    ts = now_iso()
    with connect() as conn:
        proj = conn.execute("SELECT slug FROM projects WHERE slug = ?", (project_slug,)).fetchone()
        if not proj:
            raise KeyError(f"Unknown project: {project_slug}")

        conn.execute(
            """
            INSERT INTO rnaseq_libraries (
                project_slug, cohort, stt, sample_id, lib_type, input_type,
                block_id, block_year, compartment, status, prep_date,
                protocol_version, batch_no, area, pcr_index, ts4200_pct,
                fragment_bp, qpcr_nm, pooling_date, sequenced_reads,
                mapped_reads, transcripts_detected,
                in_analysis, old_id, notes, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                mapped_reads=COALESCE(excluded.mapped_reads, rnaseq_libraries.mapped_reads),
                transcripts_detected=COALESCE(excluded.transcripts_detected, rnaseq_libraries.transcripts_detected),
                in_analysis=excluded.in_analysis,
                old_id=CASE WHEN excluded.old_id != '' THEN excluded.old_id ELSE rnaseq_libraries.old_id END,
                notes=CASE WHEN excluded.notes != '' THEN excluded.notes ELSE rnaseq_libraries.notes END,
                updated_at=excluded.updated_at
            """,
            (
                project_slug,
                cohort,
                stt,
                sample_id,
                raw_type,
                input_type,
                block_id,
                _clean_opt_int(fields.get("block_year")),
                compartment,
                status,
                str(fields.get("prep_date") or "").strip(),
                str(fields.get("protocol_version") or "").strip(),
                str(fields.get("batch_no") or "").strip(),
                _clean_opt_float(fields.get("area")),
                str(fields.get("pcr_index") or "").strip(),
                _clean_opt_float(fields.get("ts4200_pct")),
                _clean_opt_float(fields.get("fragment_bp")),
                _clean_opt_float(fields.get("qpcr_nm")),
                pooling_date,
                _clean_opt_int(fields.get("sequenced_reads")),
                _clean_opt_int(fields.get("mapped_reads")),
                _clean_opt_int(fields.get("transcripts_detected")),
                1 if fields.get("in_analysis") else 0,
                str(fields.get("old_id") or "").strip(),
                str(fields.get("notes") or "").strip(),
                ts,
            ),
        )
        row = conn.execute(
            """
            SELECT l.*, p.name AS project_name
            FROM rnaseq_libraries l
            JOIN projects p ON p.slug = l.project_slug
            WHERE l.sample_id = ?
            """,
            (sample_id,),
        ).fetchone()
        assert row is not None
        return _row_to_rnaseq_lib(row)


def update_rnaseq_library(lib_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        existing = conn.execute("SELECT * FROM rnaseq_libraries WHERE id = ?", (lib_id,)).fetchone()
        if not existing:
            raise KeyError(f"Unknown library id: {lib_id}")
        updates: dict[str, Any] = {"updated_at": now_iso()}

        if "project_slug" in fields and fields["project_slug"]:
            ps = str(fields["project_slug"]).strip()
            if not conn.execute("SELECT slug FROM projects WHERE slug = ?", (ps,)).fetchone():
                raise KeyError(f"Unknown project: {ps}")
            updates["project_slug"] = ps
        if "sample_id" in fields and fields["sample_id"] is not None:
            sid = str(fields["sample_id"]).strip()
            if not sid:
                raise ValueError("sample_id cannot be empty")
            updates["sample_id"] = sid
        if "block_id" in fields and fields["block_id"] is not None:
            bid = str(fields["block_id"]).strip()
            if not bid or "/" in bid or "\\" in bid:
                raise ValueError("Valid de-identified block_id is required")
            updates["block_id"] = bid
        if "lib_type" in fields and fields["lib_type"]:
            lt = str(fields["lib_type"]).strip().upper()
            if lt not in RNASEQ_TYPES:
                raise ValueError(f"lib_type must be one of {', '.join(RNASEQ_TYPES)}")
            updates["lib_type"] = lt
            updates["input_type"] = "pre_isolated_RNA" if lt == "BULK" else "FFPE_tissue_block_sections"
        if "compartment" in fields and fields["compartment"] is not None:
            comp = str(fields["compartment"]).strip().upper()
            eff_lt = updates.get("lib_type", existing["lib_type"])
            updates["compartment"] = "BULK" if (eff_lt == "BULK" and comp in ("", "NA")) else (comp or "ROI")
        if "status" in fields and fields["status"]:
            st = str(fields["status"]).strip().lower()
            if st not in RNASEQ_STATUSES:
                raise ValueError(f"status must be one of {', '.join(RNASEQ_STATUSES)}")
            updates["status"] = st
        for str_key in ("cohort", "prep_date", "protocol_version", "batch_no", "pcr_index", "pooling_date", "old_id", "notes"):
            if str_key in fields and fields[str_key] is not None:
                val = str(fields[str_key]).strip()
                if str_key == "cohort":
                    updates[str_key] = "Prospective" if val.lower() == "prospective" else val.upper()
                else:
                    updates[str_key] = val
        for int_key in ("stt", "block_year", "sequenced_reads", "mapped_reads", "transcripts_detected"):
            if int_key in fields:
                updates[int_key] = _clean_opt_int(fields[int_key])
        for flt_key in ("area", "ts4200_pct", "fragment_bp", "qpcr_nm"):
            if flt_key in fields:
                updates[flt_key] = _clean_opt_float(fields[flt_key])
        if "in_analysis" in fields and fields["in_analysis"] is not None:
            updates["in_analysis"] = 1 if bool(fields["in_analysis"]) else 0

        set_clause = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE rnaseq_libraries SET {set_clause} WHERE id = ?", (*updates.values(), lib_id))
        row = conn.execute(
            """
            SELECT l.*, p.name AS project_name
            FROM rnaseq_libraries l
            JOIN projects p ON p.slug = l.project_slug
            WHERE l.id = ?
            """,
            (lib_id,),
        ).fetchone()
        assert row is not None
        return _row_to_rnaseq_lib(row)


def delete_rnaseq_library(lib_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM rnaseq_libraries WHERE id = ?", (lib_id,))


def get_rnaseq_view(
    project_slug: str | None = None,
    lib_type: str | None = None,
    cohort: str | None = None,
    status_filter: str | None = None,
    compartment: str | None = None,
    batch_no: str | None = None,
    search: str | None = None,
    scope_project: str | None = None,
) -> dict[str, Any]:
    norm_type = (lib_type or "").strip().upper()
    if norm_type not in ("LCM", "BULK", "ALL"):
        norm_type = ""
    norm_proj = (scope_project or project_slug or "").strip()
    norm_cohort = (cohort or "").strip().upper()
    norm_status = (status_filter or "").strip().lower()
    norm_comp = (compartment or "").strip().upper()
    norm_batch = (batch_no or "").strip().lower()
    q = (search or "").strip().lower()

    with connect() as conn:
        # Base rows: when embedded in a project (scope_project set), restrict universe to that project;
        # otherwise include all non-archived projects (or the explicitly selected project even if archived).
        if scope_project:
            rows = conn.execute(
                """
                SELECT l.*, p.name AS project_name
                FROM rnaseq_libraries l
                JOIN projects p ON p.slug = l.project_slug
                WHERE l.project_slug = ?
                """,
                (scope_project,),
            ).fetchall()
            proj_meta = conn.execute(
                "SELECT slug, name FROM projects WHERE slug = ?",
                (scope_project,),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT l.*, p.name AS project_name
                FROM rnaseq_libraries l
                JOIN projects p ON p.slug = l.project_slug
                WHERE p.archived = 0 OR l.project_slug = ?
                """,
                (norm_proj,),
            ).fetchall()
            proj_meta = conn.execute(
                "SELECT slug, name FROM projects WHERE archived = 0 ORDER BY name ASC"
            ).fetchall()

    all_libs = [_row_to_rnaseq_lib(r) for r in rows]

    # 1. Level-1 Type counts (LCM vs BULK)
    type_counts = {"LCM": 0, "BULK": 0, "ALL": len(all_libs)}
    for item in all_libs:
        if item["lib_type"] in ("LCM", "BULK"):
            type_counts[item["lib_type"]] += 1

    active_type = norm_type if norm_type in ("LCM", "BULK") else ""
    after_type = [x for x in all_libs if not active_type or x["lib_type"] == active_type]

    # 2. Level-2 Project counts (for the active type)
    total_by_proj_all_types: dict[str, int] = {}
    for item in all_libs:
        total_by_proj_all_types[item["project_slug"]] = total_by_proj_all_types.get(item["project_slug"], 0) + 1

    type_by_proj: dict[str, int] = {}
    for item in after_type:
        type_by_proj[item["project_slug"]] = type_by_proj.get(item["project_slug"], 0) + 1

    project_counts: list[dict[str, Any]] = []
    for pm in proj_meta:
        ps = pm["slug"]
        tot_all = total_by_proj_all_types.get(ps, 0)
        cnt_t = type_by_proj.get(ps, 0)
        if tot_all > 0 or ps == norm_proj:
            project_counts.append(
                {
                    "slug": ps,
                    "name": pm["name"],
                    "count": cnt_t,
                    "total_all_types": tot_all,
                }
            )
    # Order projects with libraries descending by count for active type, then alphabetically
    project_counts.sort(key=lambda x: (-x["count"], -x["total_all_types"], x["name"].lower()))

    after_proj = [x for x in after_type if not norm_proj or x["project_slug"] == norm_proj]

    # 3. Level-2b Cohort counts (e.g. Unknown_Primary -> HNSCCUP vs TONSIL)
    cohort_map: dict[str, int] = {}
    for item in after_proj:
        c = item["cohort"]
        if c:
            cohort_map[c] = cohort_map.get(c, 0) + 1
    cohort_counts = (
        [{"cohort": k, "count": v} for k, v in sorted(cohort_map.items(), key=lambda kv: (-kv[1], kv[0]))]
        if len(cohort_map) > 1
        else []
    )
    valid_cohorts = {c["cohort"].upper(): c["cohort"] for c in cohort_counts}
    eff_cohort = valid_cohorts.get(norm_cohort, "")
    after_cohort = [x for x in after_proj if not eff_cohort or x["cohort"] == eff_cohort]

    # 4. Status counts (sequenced / unsequenced / prepped / hold)
    status_counts = {
        "all": len(after_cohort),
        "sequenced": 0,
        "unsequenced": 0,
        "prepped": 0,
        "hold": 0,
        "in_analysis": 0,
    }
    for item in after_cohort:
        st = item["status"]
        if st in status_counts:
            status_counts[st] += 1
        if st != "sequenced":
            status_counts["unsequenced"] += 1
        if item["in_analysis"]:
            status_counts["in_analysis"] += 1

    if norm_status == "unsequenced":
        after_status = [x for x in after_cohort if x["status"] != "sequenced"]
    elif norm_status == "in_analysis":
        after_status = [x for x in after_cohort if x["in_analysis"]]
    elif norm_status in RNASEQ_STATUSES:
        after_status = [x for x in after_cohort if x["status"] == norm_status]
    else:
        after_status = after_cohort

    # 5. Compartment breakdown (before compartment chip filter so legend stays visible)
    comp_map: dict[str, int] = {}
    for item in after_status:
        comp = item["compartment"] or ("BULK" if item["lib_type"] == "BULK" else "ROI")
        comp_map[comp] = comp_map.get(comp, 0) + 1
    compartment_counts = [
        {"compartment": k, "count": v}
        for k, v in sorted(comp_map.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    filtered: list[dict[str, Any]] = []
    for item in after_status:
        if norm_comp and item["compartment"].upper() != norm_comp:
            continue
        if norm_batch and item["batch_no"].lower() != norm_batch:
            continue
        if q:
            hay = " ".join(
                [
                    item["sample_id"],
                    str(item["stt"] or ""),
                    item["block_id"],
                    item["compartment"],
                    item["cohort"],
                    item["project_slug"],
                    item.get("project_name") or "",
                    f"b{item['batch_no']}" if item["batch_no"] else "",
                    item["batch_no"],
                    item["pooling_date"],
                    item["prep_date"],
                    item["old_id"],
                    item["notes"],
                ]
            ).lower()
            if q not in hay:
                continue
        filtered.append(item)

    # Natural sort by block_id within each project (or project_name -> block_id when viewing All Projects)
    if norm_proj:
        filtered.sort(
            key=lambda x: (
                natural_sort_key(x["block_id"]),
                x["compartment"],
                x["stt"] if x["stt"] is not None else 0,
                x["sample_id"],
            )
        )
    else:
        filtered.sort(
            key=lambda x: (
                (x.get("project_name") or x["project_slug"]).lower(),
                natural_sort_key(x["block_id"]),
                x["compartment"],
                x["stt"] if x["stt"] is not None else 0,
                x["sample_id"],
            )
        )

    distinct_blocks = len({(x["project_slug"], x["block_id"]) for x in filtered})

    return {
        "libraries": filtered,
        "total_matching": len(filtered),
        "block_count": distinct_blocks,
        "type_counts": type_counts,
        "project_counts": project_counts,
        "cohort_counts": cohort_counts,
        "status_counts": status_counts,
        "compartment_counts": compartment_counts,
    }


def _clean_dissection_queue(raw: Any) -> dict[str, int]:
    if not isinstance(raw, dict):
        return {}
    out: dict[str, int] = {}
    for k, v in raw.items():
        area = str(k or "").strip().upper()
        if not area:
            continue
        try:
            cnt = int(v)
        except (TypeError, ValueError):
            continue
        if cnt > 0:
            out[area] = min(99, cnt)
    return out


def _parse_dissection_queue(raw_json: str | None) -> dict[str, int]:
    if not raw_json:
        return {}
    try:
        return _clean_dissection_queue(json.loads(raw_json))
    except Exception:
        return {}


def upsert_rnaseq_block_status(
    project_slug: str,
    block_id: str,
    dissection_complete: bool | None = None,
    remark: str | None = None,
    dissection_queue: dict[str, Any] | None = None,
    dissection_priority: bool | None = None,
) -> dict[str, Any]:
    ps = (project_slug or "").strip()
    bid = (block_id or "").strip()
    if not ps:
        raise ValueError("project_slug is required")
    if not bid or "/" in bid or "\\" in bid:
        raise ValueError("Valid de-identified block_id is required")

    ts = now_iso()
    with connect() as conn:
        if not conn.execute("SELECT slug FROM projects WHERE slug = ?", (ps,)).fetchone():
            raise KeyError(f"Unknown project: {ps}")
        existing = conn.execute(
            "SELECT * FROM rnaseq_block_status WHERE project_slug = ? AND block_id = ?",
            (ps, bid),
        ).fetchone()
        comp_val = (
            (1 if bool(dissection_complete) else 0)
            if dissection_complete is not None
            else (existing["dissection_complete"] if existing else 0)
        )
        rem_val = (
            str(remark).strip()
            if remark is not None
            else (existing["remark"] if existing else "")
        )
        cleaned_q = _clean_dissection_queue(dissection_queue) if dissection_queue is not None else None
        queue_json = (
            json.dumps(cleaned_q)
            if cleaned_q is not None
            else (existing["dissection_queue_json"] if existing and existing["dissection_queue_json"] else "{}")
        )
        if dissection_priority is not None:
            prio_val = 1 if bool(dissection_priority) else 0
        elif cleaned_q is not None and not cleaned_q:
            prio_val = 0
        else:
            prio_val = int(existing["dissection_priority"]) if existing and existing["dissection_priority"] else 0

        conn.execute(
            """
            INSERT INTO rnaseq_block_status (
                project_slug, block_id, dissection_complete, dissection_queue_json, dissection_priority, remark, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(project_slug, block_id) DO UPDATE SET
                dissection_complete = excluded.dissection_complete,
                dissection_queue_json = excluded.dissection_queue_json,
                dissection_priority = excluded.dissection_priority,
                remark = excluded.remark,
                updated_at = excluded.updated_at
            """,
            (ps, bid, comp_val, queue_json, prio_val, rem_val, ts),
        )
        row = conn.execute(
            "SELECT * FROM rnaseq_block_status WHERE project_slug = ? AND block_id = ?",
            (ps, bid),
        ).fetchone()
        assert row is not None
        d = dict(row)
        d["dissection_complete"] = bool(d["dissection_complete"])
        d["dissection_priority"] = bool(d.get("dissection_priority", 0))
        d["dissection_queue"] = _parse_dissection_queue(d.pop("dissection_queue_json", "{}"))
        return d


def list_dissection_queue() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            """
            SELECT bs.project_slug, p.name AS project_name, p.compartments_json,
                   bs.block_id, bs.dissection_queue_json, bs.dissection_priority, bs.remark
            FROM rnaseq_block_status bs
            JOIN projects p ON p.slug = bs.project_slug
            WHERE p.archived = 0
              AND bs.dissection_queue_json != ''
              AND bs.dissection_queue_json != '{}'
            """
        ).fetchall()

    by_proj: dict[str, dict[str, Any]] = {}
    for r in rows:
        q = _parse_dissection_queue(r["dissection_queue_json"])
        if not q:
            continue
        ps = r["project_slug"]
        if ps not in by_proj:
            try:
                pcomps = [str(c).upper() for c in json.loads(r["compartments_json"] or "[]")]
            except Exception:
                pcomps = []
            if ps == "Nasal_Polyp":
                pcomps = ["STROMAL", "EPITHELIAL", "SEROMUCOGLAND"] + [c for c in pcomps if c not in ("STROMAL", "EPITHELIAL", "SEROMUCOGLAND", "IMMUNE")]
            by_proj[ps] = {
                "project_slug": ps,
                "project_name": r["project_name"],
                "comp_order": pcomps,
                "items": [],
            }
        by_proj[ps]["items"].append(
            {
                "block_id": r["block_id"],
                "queue": q,
                "priority": bool(r["dissection_priority"]),
                "remark": r["remark"] or "",
            }
        )

    out: list[dict[str, Any]] = []
    for ps, pdata in sorted(by_proj.items(), key=lambda kv: kv[1]["project_name"].lower()):
        order_idx = {c: i for i, c in enumerate(pdata["comp_order"])}
        items_sorted = sorted(
            pdata["items"],
            key=lambda it: (0 if it["priority"] else 1, natural_sort_key(it["block_id"])),
        )
        area_totals_map: dict[str, int] = {}
        norm_items = []
        for it in items_sorted:
            ordered_q = dict(
                sorted(
                    it["queue"].items(),
                    key=lambda kv: (order_idx.get(kv[0], 999), kv[0]),
                )
            )
            for area, cnt in ordered_q.items():
                area_totals_map[area] = area_totals_map.get(area, 0) + cnt
            norm_items.append(
                {
                    "block_id": it["block_id"],
                    "queue": ordered_q,
                    "priority": it["priority"],
                    "remark": it["remark"],
                }
            )
        area_totals = [
            {"area": a, "count": c}
            for a, c in sorted(area_totals_map.items(), key=lambda kv: (order_idx.get(kv[0], 999), kv[0]))
        ]
        out.append(
            {
                "project_slug": ps,
                "project_name": pdata["project_name"],
                "patient_count": len(norm_items),
                "priority_count": sum(1 for x in norm_items if x["priority"]),
                "total_captures": sum(x["count"] for x in area_totals),
                "area_totals": area_totals,
                "items": norm_items,
            }
        )
    return out


def get_project_rnaseq_summary(project_slug: str, cohort: str | None = None) -> dict[str, Any]:
    ps = (project_slug or "").strip()
    norm_cohort = (cohort or "").strip().upper()
    with connect() as conn:
        prow = conn.execute("SELECT slug, name FROM projects WHERE slug = ?", (ps,)).fetchone()
        if not prow:
            raise KeyError(f"Unknown project: {ps}")
        lib_rows = conn.execute(
            "SELECT * FROM rnaseq_libraries WHERE project_slug = ?",
            (ps,),
        ).fetchall()
        bstat_rows = conn.execute(
            "SELECT block_id, dissection_complete, dissection_queue_json, dissection_priority, remark, updated_at FROM rnaseq_block_status WHERE project_slug = ?",
            (ps,),
        ).fetchall()

    all_libs = [_row_to_rnaseq_lib(r) for r in lib_rows]
    block_notes: dict[str, dict[str, Any]] = {
        r["block_id"]: {
            "dissection_complete": bool(r["dissection_complete"]),
            "dissection_queue": _parse_dissection_queue(r["dissection_queue_json"]),
            "dissection_priority": bool(r["dissection_priority"]),
            "remark": r["remark"] or "",
            "updated_at": r["updated_at"] or "",
        }
        for r in bstat_rows
    }

    # Cohort breakdown across the whole project (e.g. HNSCCUP vs TONSIL in Unknown_Primary)
    cohort_map: dict[str, int] = {}
    for lib in all_libs:
        if lib["cohort"]:
            cohort_map[lib["cohort"]] = cohort_map.get(lib["cohort"], 0) + 1
    cohort_counts = (
        [{"cohort": k, "count": v} for k, v in sorted(cohort_map.items(), key=lambda kv: (-kv[1], kv[0]))]
        if len(cohort_map) > 1
        else []
    )
    valid_cohorts = {c["cohort"].upper(): c["cohort"] for c in cohort_counts}
    eff_cohort = valid_cohorts.get(norm_cohort, "")
    scoped_libs = [x for x in all_libs if not eff_cohort or x["cohort"] == eff_cohort]

    def _lib_comp_col(x: dict[str, Any]) -> str:
        if x["lib_type"] == "BULK":
            return "BULK"
        c = (x["compartment"] or "ROI").strip().upper()
        if ps == "Nasal_Polyp" and c == "IMMUNE":
            return "STROMAL"
        return c or "ROI"

    def _summarize_slice(items: list[dict[str, Any]]) -> dict[str, int]:
        blocks = {x["block_id"] for x in items}
        prep = len(items)
        seq = sum(1 for x in items if x["status"] == "sequenced")
        pend = sum(1 for x in items if x["status"] == "prepped")
        hld = sum(1 for x in items if x["status"] == "hold")
        ana = sum(1 for x in items if x["in_analysis"])
        return {
            "blocks": len(blocks),
            "prepared": prep,
            "sequenced": seq,
            "unsequenced": prep - seq,
            "pending_pool": pend,
            "hold": hld,
            "in_analysis": ana,
        }

    lcm_libs = [x for x in scoped_libs if x["lib_type"] == "LCM"]
    bulk_libs = [x for x in scoped_libs if x["lib_type"] == "BULK"]

    tot_ov = _summarize_slice(scoped_libs)
    lcm_ov = _summarize_slice(lcm_libs)
    bulk_ov = _summarize_slice(bulk_libs)

    # Order LCM compartments (STROMAL, EPITHELIAL, SEROMUCOGLAND for Nasal_Polyp; frequency order otherwise)
    comp_freq: dict[str, int] = {}
    for x in lcm_libs:
        c = _lib_comp_col(x)
        comp_freq[c] = comp_freq.get(c, 0) + 1
    freq_ordered = [k for k, _ in sorted(comp_freq.items(), key=lambda kv: (-kv[1], kv[0]))]
    if ps == "Nasal_Polyp":
        np_pref = ["STROMAL", "EPITHELIAL", "SEROMUCOGLAND"]
        ordered_compartments = (
            np_pref + [c for c in freq_ordered if c not in np_pref]
            if scoped_libs
            else []
        )
    else:
        ordered_compartments = freq_ordered

    compartment_columns = [*ordered_compartments, "BULK"] if scoped_libs else []
    col_order_idx = {c: i for i, c in enumerate(compartment_columns)}

    # Group ALL libraries (LCM + BULK) by patient / block_id
    by_block: dict[str, list[dict[str, Any]]] = {}
    for x in scoped_libs:
        by_block.setdefault(x["block_id"], []).append(x)

    patients_out: list[dict[str, Any]] = []
    complete_patients = 0
    complete_lcm_blocks = 0
    lcm_block_ids = {x["block_id"] for x in lcm_libs}

    for bid in sorted(by_block.keys(), key=natural_sort_key):
        blibs = sorted(
            by_block[bid],
            key=lambda x: (
                col_order_idx.get(_lib_comp_col(x), 999),
                _lib_comp_col(x),
                x["stt"] if x["stt"] is not None else 0,
                x["sample_id"],
            ),
        )
        bmeta = block_notes.get(
            bid,
            {"dissection_complete": False, "dissection_queue": {}, "dissection_priority": False, "remark": "", "updated_at": ""},
        )
        is_comp = bool(bmeta["dissection_complete"])
        if is_comp:
            complete_patients += 1
            if bid in lcm_block_ids:
                complete_lcm_blocks += 1

        comp_map: dict[str, dict[str, Any]] = {
            c: {"compartment": c, "prepared": 0, "sequenced": 0, "in_analysis": 0}
            for c in compartment_columns
        }
        for x in blibs:
            c = _lib_comp_col(x)
            entry = comp_map.setdefault(c, {"compartment": c, "prepared": 0, "sequenced": 0, "in_analysis": 0})
            entry["prepared"] += 1
            if x["status"] == "sequenced":
                entry["sequenced"] += 1
            if x["in_analysis"]:
                entry["in_analysis"] += 1

        comp_list = [e for e in comp_map.values() if e["prepared"] > 0]
        prep_n = len(blibs)
        seq_n = sum(1 for x in blibs if x["status"] == "sequenced")
        pend_n = sum(1 for x in blibs if x["status"] == "prepped")
        hold_n = sum(1 for x in blibs if x["status"] == "hold")
        ana_n = sum(1 for x in blibs if x["in_analysis"])
        cohorts_here = sorted({x["cohort"] for x in blibs if x["cohort"]})
        years_here = [x["block_year"] for x in blibs if x["block_year"] is not None]

        patients_out.append(
            {
                "block_id": bid,
                "cohort": "/".join(cohorts_here),
                "block_year": years_here[0] if years_here else None,
                "dissection_complete": is_comp,
                "dissection_queue": bmeta["dissection_queue"],
                "dissection_priority": bool(bmeta.get("dissection_priority", False)),
                "remark": bmeta["remark"],
                "prepared": prep_n,
                "sequenced": seq_n,
                "unsequenced": prep_n - seq_n,
                "pending_pool": pend_n,
                "hold": hold_n,
                "in_analysis": ana_n,
                "compartments": comp_list,
                "compartment_map": comp_map,
                "libraries": blibs,
            }
        )

    patients_out.sort(
        key=lambda p: (
            0 if (p["dissection_priority"] and p["dissection_queue"]) else 1,
            natural_sort_key(p["block_id"]),
        )
    )

    tot_ov["complete_blocks"] = complete_patients
    tot_ov["incomplete_blocks"] = len(patients_out) - complete_patients
    lcm_ov["complete_blocks"] = complete_lcm_blocks
    lcm_ov["incomplete_blocks"] = len(lcm_block_ids) - complete_lcm_blocks

    bulk_libs_sorted = sorted(
        bulk_libs,
        key=lambda x: (
            natural_sort_key(x["block_id"]),
            x["stt"] if x["stt"] is not None else 0,
            x["sample_id"],
        ),
    )

    return {
        "project_slug": ps,
        "project_name": prow["name"],
        "active_cohort": eff_cohort,
        "cohort_counts": cohort_counts,
        "overview": {
            "total": tot_ov,
            "lcm": lcm_ov,
            "bulk": bulk_ov,
        },
        "compartments": ordered_compartments,
        "compartment_columns": compartment_columns,
        "patients": patients_out,
        "lcm_blocks": patients_out,
        "bulk_libraries": bulk_libs_sorted,
    }


# --- Templates, Experiments & Tasks ---


def list_templates() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute("SELECT * FROM experiment_templates ORDER BY id ASC").fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["steps"] = json.loads(d.pop("steps_json") or "[]")
            out.append(d)
        return out


def save_template(name: str, description: str, steps: list[dict[str, Any]], template_id: int | None = None) -> dict[str, Any]:
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Template name is required")
    clean_steps = []
    for s in steps:
        title = str(s.get("title", "")).strip()
        if not title:
            continue
        clean_steps.append(
            {
                "day_offset": int(s.get("day_offset", 0)),
                "title": title,
                "duration_min": max(5, int(s.get("duration_min") or 60)),
                "start_time": str(s.get("start_time") or "").strip(),
                "protocol_slug": str(s.get("protocol_slug") or "").strip(),
            }
        )
    if not clean_steps:
        raise ValueError("Template needs at least one step")
    with connect() as conn:
        if template_id:
            conn.execute(
                "UPDATE experiment_templates SET name=?, description=?, steps_json=? WHERE id=?",
                (clean_name, description.strip(), json.dumps(clean_steps), template_id),
            )
            tid = template_id
        else:
            cur = conn.execute(
                "INSERT INTO experiment_templates (name, description, steps_json, created_at) VALUES (?, ?, ?, ?)",
                (clean_name, description.strip(), json.dumps(clean_steps), now_iso()),
            )
            tid = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM experiment_templates WHERE id = ?", (tid,)).fetchone()
        d = dict(row)
        d["steps"] = json.loads(d.pop("steps_json"))
        return d


def delete_template(template_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM experiment_templates WHERE id = ?", (template_id,))


def create_experiment(
    title: str,
    start_date: str,
    project_slug: str | None = None,
    batch_id: str = "",
    notes: str = "",
    template_id: int | None = None,
    custom_steps: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Experiment title is required")
    base_date = date.fromisoformat(start_date)
    ts = now_iso()
    with connect() as conn:
        steps = custom_steps
        if steps is None and template_id:
            trow = conn.execute("SELECT steps_json FROM experiment_templates WHERE id = ?", (template_id,)).fetchone()
            if not trow:
                raise KeyError(f"Unknown template: {template_id}")
            steps = json.loads(trow["steps_json"])
        cur = conn.execute(
            """
            INSERT INTO experiments (project_slug, title, batch_id, start_date, status, notes, created_at)
            VALUES (?, ?, ?, ?, 'active', ?, ?)
            """,
            (project_slug or None, clean_title, batch_id.strip(), base_date.isoformat(), notes.strip(), ts),
        )
        exp_id = int(cur.lastrowid)
        for s in steps or []:
            offset = int(s.get("day_offset", 0))
            sdate = (base_date + timedelta(days=offset)).isoformat()
            stitle = str(s.get("title", "")).strip()
            if not stitle:
                continue
            conn.execute(
                """
                INSERT INTO tasks (
                    experiment_id, project_slug, protocol_slug, title,
                    scheduled_date, start_time, duration_min, status, notes, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)
                """,
                (
                    exp_id,
                    project_slug or None,
                    str(s.get("protocol_slug") or "").strip(),
                    stitle,
                    sdate,
                    str(s.get("start_time") or "").strip(),
                    max(5, int(s.get("duration_min") or 60)),
                    str(s.get("notes") or "").strip(),
                    ts,
                ),
            )
    exp = get_experiment(exp_id)
    assert exp is not None
    return exp


def get_experiment(exp_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
        if not row:
            return None
        d = dict(row)
        d["tasks"] = [
            dict(t)
            for t in conn.execute(
                "SELECT * FROM tasks WHERE experiment_id = ? ORDER BY scheduled_date ASC, start_time ASC, id ASC",
                (exp_id,),
            ).fetchall()
        ]
        return d


def list_experiments(include_completed: bool = False) -> list[dict[str, Any]]:
    with connect() as conn:
        where = "" if include_completed else "WHERE status != 'completed'"
        exps = [dict(r) for r in conn.execute(f"SELECT * FROM experiments {where} ORDER BY start_date ASC, id DESC").fetchall()]
        for e in exps:
            e["tasks"] = [
                dict(t)
                for t in conn.execute(
                    "SELECT * FROM tasks WHERE experiment_id = ? ORDER BY scheduled_date ASC, start_time ASC, id ASC",
                    (e["id"],),
                ).fetchall()
            ]
        return exps


def shift_experiment(exp_id: int, delta_days: int) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
        if not row:
            raise KeyError(f"Unknown experiment: {exp_id}")
        tasks = conn.execute(
            "SELECT id, scheduled_date FROM tasks WHERE experiment_id = ? AND status IN ('planned', 'in_progress')",
            (exp_id,),
        ).fetchall()
        for t in tasks:
            nd = (date.fromisoformat(t["scheduled_date"]) + timedelta(days=delta_days)).isoformat()
            conn.execute("UPDATE tasks SET scheduled_date = ? WHERE id = ?", (nd, t["id"]))
    exp = get_experiment(exp_id)
    assert exp is not None
    return exp


def update_experiment(exp_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM experiments WHERE id = ?", (exp_id,)).fetchone()
        if not row:
            raise KeyError(f"Unknown experiment: {exp_id}")
        updates: dict[str, Any] = {}
        for k in ("title", "batch_id", "status", "notes", "project_slug"):
            if k in fields:
                val = fields[k]
                updates[k] = (str(val).strip() or None) if k == "project_slug" else str(val or "").strip()
        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE experiments SET {set_clause} WHERE id = ?", (*updates.values(), exp_id))
    exp = get_experiment(exp_id)
    assert exp is not None
    return exp


def delete_experiment(exp_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM experiments WHERE id = ?", (exp_id,))


def create_task(
    title: str,
    scheduled_date: str | None = None,
    start_time: str = "",
    duration_min: int = 60,
    project_slug: str | None = None,
    protocol_slug: str = "",
    experiment_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Task title is required")
    sdate = date.fromisoformat(scheduled_date or today_iso()).isoformat()
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO tasks (
                experiment_id, project_slug, protocol_slug, title,
                scheduled_date, start_time, duration_min, status, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 'planned', ?, ?)
            """,
            (
                experiment_id,
                project_slug or None,
                protocol_slug.strip(),
                clean_title,
                sdate,
                start_time.strip(),
                max(5, int(duration_min or 60)),
                notes.strip(),
                now_iso(),
            ),
        )
        tid = int(cur.lastrowid)
        row = conn.execute(
            "SELECT t.*, e.title AS experiment_title, e.batch_id AS experiment_batch FROM tasks t LEFT JOIN experiments e ON e.id = t.experiment_id WHERE t.id = ?",
            (tid,),
        ).fetchone()
        return _decorate_task(dict(row), today_iso())


def _decorate_task(d: dict[str, Any], ref_today: str) -> dict[str, Any]:
    d["rolled_over"] = d["status"] in ("planned", "in_progress") and d["scheduled_date"] < ref_today
    d["effective_date"] = ref_today if d["rolled_over"] else d["scheduled_date"]
    return d


def list_tasks(scope: str = "week", ref_date: str | None = None) -> list[dict[str, Any]]:
    ref = date.fromisoformat(ref_date or today_iso())
    ref_iso = ref.isoformat()
    week_end = (ref + timedelta(days=6)).isoformat()
    with connect() as conn:
        base_sql = """
            SELECT t.*, e.title AS experiment_title, e.batch_id AS experiment_batch
            FROM tasks t
            LEFT JOIN experiments e ON e.id = t.experiment_id
        """
        if scope == "today":
            rows = conn.execute(
                base_sql
                + " WHERE t.scheduled_date = ? OR (t.scheduled_date < ? AND t.status IN ('planned', 'in_progress'))"
                + " ORDER BY t.scheduled_date ASC, CASE WHEN t.start_time = '' THEN '99:99' ELSE t.start_time END ASC, t.id ASC",
                (ref_iso, ref_iso),
            ).fetchall()
        elif scope == "week":
            rows = conn.execute(
                base_sql
                + " WHERE (t.scheduled_date BETWEEN ? AND ?) OR (t.scheduled_date < ? AND t.status IN ('planned', 'in_progress'))"
                + " ORDER BY t.scheduled_date ASC, CASE WHEN t.start_time = '' THEN '99:99' ELSE t.start_time END ASC, t.id ASC",
                (ref_iso, week_end, ref_iso),
            ).fetchall()
        else:
            rows = conn.execute(
                base_sql + " ORDER BY t.scheduled_date ASC, CASE WHEN t.start_time = '' THEN '99:99' ELSE t.start_time END ASC, t.id ASC"
            ).fetchall()
        return [_decorate_task(dict(r), ref_iso) for r in rows]


def get_task(task_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute(
            "SELECT t.*, e.title AS experiment_title, e.batch_id AS experiment_batch FROM tasks t LEFT JOIN experiments e ON e.id = t.experiment_id WHERE t.id = ?",
            (task_id,),
        ).fetchone()
        return _decorate_task(dict(row), today_iso()) if row else None


def update_task(task_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if not row:
            raise KeyError(f"Unknown task: {task_id}")
        updates: dict[str, Any] = {}
        for k in ("title", "start_time", "protocol_slug", "notes"):
            if k in fields and fields[k] is not None:
                val = str(fields[k]).strip()
                if k == "title" and not val:
                    raise ValueError("Task title cannot be empty")
                updates[k] = val
        if "project_slug" in fields:
            updates["project_slug"] = str(fields["project_slug"] or "").strip() or None
        if "scheduled_date" in fields and fields["scheduled_date"]:
            updates["scheduled_date"] = date.fromisoformat(str(fields["scheduled_date"])).isoformat()
        if "duration_min" in fields and fields["duration_min"] is not None:
            updates["duration_min"] = max(5, int(fields["duration_min"]))
        if "status" in fields and fields["status"]:
            st = str(fields["status"]).strip()
            if st not in TASK_STATUSES:
                raise ValueError(f"Invalid task status: {st}")
            updates["status"] = st
            updates["completed_at"] = now_iso() if st == "done" else ""
        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE tasks SET {set_clause} WHERE id = ?", (*updates.values(), task_id))
            if row["experiment_id"]:
                rem = conn.execute(
                    "SELECT COUNT(*) FROM tasks WHERE experiment_id = ? AND status IN ('planned', 'in_progress')",
                    (row["experiment_id"],),
                ).fetchone()[0]
                if rem == 0:
                    conn.execute("UPDATE experiments SET status = 'completed' WHERE id = ?", (row["experiment_id"],))
    t = get_task(task_id)
    assert t is not None
    return t


def delete_task(task_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))


# --- Blocked Dates / Events ---

_TIME_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")
_TIME_RANGE_END_RE = re.compile(
    r"\b(?:\d{1,2})(?::[0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)?\s*(?:to|until|till|[-–—~])\s*"
    r"(\d{1,2})(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)?\b",
    re.IGNORECASE,
)
_TIME_UNTIL_RE = re.compile(
    r"\b(?:until|till|ends?\s+at)\s*(\d{1,2})(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)?\b",
    re.IGNORECASE,
)


def _clean_event_time(raw: Any) -> str:
    s = str(raw or "").strip()
    if not s:
        return ""
    m = _TIME_HHMM_RE.match(s)
    if not m:
        raise ValueError(f"Invalid time '{s}' (expected HH:MM)")
    return s


def _to_minutes_12_or_24(hr_s: str, min_s: str | None, ampm_s: str | None, has_colon: bool) -> int | None:
    if not ampm_s and not has_colon:
        return None
    hr = int(hr_s)
    mn = int(min_s) if min_s else 0
    if mn > 59:
        return None
    if ampm_s:
        if hr < 1 or hr > 12:
            return None
        is_pm = ampm_s.lower().startswith("p")
        if is_pm and hr != 12:
            hr += 12
        elif not is_pm and hr == 12:
            hr = 24 if mn == 0 else 0
    else:
        if hr > 24 or (hr == 24 and mn > 0):
            return None
    return hr * 60 + mn


def parse_event_end_minutes(ev: dict[str, Any]) -> int | None:
    et = str(ev.get("end_time") or "").strip()
    m_et = _TIME_HHMM_RE.match(et)
    if m_et:
        return int(m_et.group(1)) * 60 + int(m_et.group(2))

    for text in (str(ev.get("notes") or ""), str(ev.get("title") or "")):
        if not text:
            continue
        for m in _TIME_RANGE_END_RE.finditer(text):
            mins = _to_minutes_12_or_24(m.group(1), m.group(2), m.group(3), m.group(2) is not None)
            if mins is not None:
                return mins
        m2 = _TIME_UNTIL_RE.search(text)
        if m2:
            mins = _to_minutes_12_or_24(m2.group(1), m2.group(2), m2.group(3), m2.group(2) is not None)
            if mins is not None:
                return mins
    return None


def is_event_over(ev: dict[str, Any], now_dt: datetime | None = None) -> bool:
    now = now_dt or datetime.now()
    today_str = now.strftime("%Y-%m-%d")
    edate = str(ev.get("end_date") or "")
    if edate < today_str:
        return True
    if edate > today_str:
        return False
    end_min = parse_event_end_minutes(ev)
    if end_min is not None and (now.hour * 60 + now.minute) >= end_min:
        return True
    return False


def create_event(
    title: str,
    start_date: str | None = None,
    end_date: str | None = None,
    start_time: str = "",
    end_time: str = "",
    category: str = "event",
    notes: str = "",
) -> dict[str, Any]:
    clean_title = title.strip()
    if not clean_title:
        raise ValueError("Event title is required")
    sdate = date.fromisoformat(start_date or today_iso()).isoformat()
    edate = date.fromisoformat(end_date or sdate).isoformat()
    if edate < sdate:
        raise ValueError("End date cannot be earlier than start date")
    stime = _clean_event_time(start_time)
    etime = _clean_event_time(end_time)
    if sdate == edate and stime and etime and etime < stime:
        raise ValueError("End time cannot be earlier than start time")
    cat = (category or "event").strip().lower()
    if cat not in EVENT_CATEGORIES:
        raise ValueError(f"Invalid event category: {cat}")
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO blocked_events (title, start_date, end_date, start_time, end_time, category, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (clean_title, sdate, edate, stime, etime, cat, notes.strip(), now_iso()),
        )
        eid = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM blocked_events WHERE id = ?", (eid,)).fetchone()
        return dict(row)


def list_events() -> list[dict[str, Any]]:
    with connect() as conn:
        rows = conn.execute(
            "SELECT * FROM blocked_events ORDER BY start_date ASC, end_date ASC, id ASC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_event(event_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM blocked_events WHERE id = ?", (event_id,)).fetchone()
        return dict(row) if row else None


def update_event(event_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM blocked_events WHERE id = ?", (event_id,)).fetchone()
        if not row:
            raise KeyError(f"Unknown event: {event_id}")
        updates: dict[str, Any] = {}
        if "title" in fields and fields["title"] is not None:
            val = str(fields["title"]).strip()
            if not val:
                raise ValueError("Event title cannot be empty")
            updates["title"] = val
        if "notes" in fields and fields["notes"] is not None:
            updates["notes"] = str(fields["notes"]).strip()
        if "category" in fields and fields["category"]:
            cat = str(fields["category"]).strip().lower()
            if cat not in EVENT_CATEGORIES:
                raise ValueError(f"Invalid event category: {cat}")
            updates["category"] = cat
        new_start = (
            date.fromisoformat(str(fields["start_date"])).isoformat()
            if fields.get("start_date")
            else row["start_date"]
        )
        new_end = (
            date.fromisoformat(str(fields["end_date"])).isoformat()
            if fields.get("end_date")
            else row["end_date"]
        )
        if new_end < new_start:
            raise ValueError("End date cannot be earlier than start date")
        new_stime = (
            _clean_event_time(fields["start_time"])
            if "start_time" in fields and fields["start_time"] is not None
            else (row["start_time"] or "")
        )
        new_etime = (
            _clean_event_time(fields["end_time"])
            if "end_time" in fields and fields["end_time"] is not None
            else (row["end_time"] or "")
        )
        if new_start == new_end and new_stime and new_etime and new_etime < new_stime:
            raise ValueError("End time cannot be earlier than start time")
        if "start_date" in fields and fields["start_date"]:
            updates["start_date"] = new_start
        if "end_date" in fields and fields["end_date"]:
            updates["end_date"] = new_end
        if "start_time" in fields and fields["start_time"] is not None:
            updates["start_time"] = new_stime
        if "end_time" in fields and fields["end_time"] is not None:
            updates["end_time"] = new_etime
        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE blocked_events SET {set_clause} WHERE id = ?", (*updates.values(), event_id))
    ev = get_event(event_id)
    assert ev is not None
    return ev


def delete_event(event_id: int) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM blocked_events WHERE id = ?", (event_id,))


# --- Protocol Runs ---


def create_protocol_run(
    protocol_slug: str,
    protocol_title: str = "",
    sample_count: int = 8,
    overage_pct: float = 10.0,
    project_slug: str | None = None,
    experiment_id: int | None = None,
    task_id: int | None = None,
    batch_id: str = "",
) -> dict[str, Any]:
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO protocol_runs (
                protocol_slug, protocol_title, experiment_id, task_id, project_slug,
                batch_id, sample_count, overage_pct, checked_steps_json, deviation_notes,
                status, started_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, '[]', '', 'active', ?)
            """,
            (
                protocol_slug.strip(),
                protocol_title.strip() or protocol_slug.strip(),
                experiment_id,
                task_id,
                project_slug or None,
                batch_id.strip(),
                max(1, int(sample_count or 1)),
                max(0.0, float(overage_pct if overage_pct is not None else 10.0)),
                now_iso(),
            ),
        )
        rid = int(cur.lastrowid)
    run = get_protocol_run(rid)
    assert run is not None
    return run


def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
    d = dict(row)
    d["checked_steps"] = json.loads(d.pop("checked_steps_json") or "[]")
    return d


def get_protocol_run(run_id: int) -> dict[str, Any] | None:
    with connect() as conn:
        row = conn.execute("SELECT * FROM protocol_runs WHERE id = ?", (run_id,)).fetchone()
        return _row_to_run(row) if row else None


def list_protocol_runs(protocol_slug: str | None = None, active_only: bool = False) -> list[dict[str, Any]]:
    with connect() as conn:
        clauses = []
        params: list[Any] = []
        if protocol_slug:
            clauses.append("protocol_slug = ?")
            params.append(protocol_slug)
        if active_only:
            clauses.append("status = 'active'")
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(f"SELECT * FROM protocol_runs {where} ORDER BY started_at DESC, id DESC LIMIT 50", params).fetchall()
        return [_row_to_run(r) for r in rows]


def update_protocol_run(run_id: int, fields: dict[str, Any]) -> dict[str, Any]:
    with connect() as conn:
        row = conn.execute("SELECT * FROM protocol_runs WHERE id = ?", (run_id,)).fetchone()
        if not row:
            raise KeyError(f"Unknown protocol run: {run_id}")
        updates: dict[str, Any] = {}
        if "sample_count" in fields and fields["sample_count"] is not None:
            updates["sample_count"] = max(1, int(fields["sample_count"]))
        if "overage_pct" in fields and fields["overage_pct"] is not None:
            updates["overage_pct"] = max(0.0, float(fields["overage_pct"]))
        if "checked_steps" in fields and fields["checked_steps"] is not None:
            updates["checked_steps_json"] = json.dumps([str(x) for x in fields["checked_steps"]])
        if "deviation_notes" in fields and fields["deviation_notes"] is not None:
            updates["deviation_notes"] = str(fields["deviation_notes"])
        if "batch_id" in fields and fields["batch_id"] is not None:
            updates["batch_id"] = str(fields["batch_id"]).strip()
        if "status" in fields and fields["status"]:
            st = str(fields["status"]).strip()
            updates["status"] = st
            if st == "completed":
                updates["completed_at"] = now_iso()
                if row["task_id"]:
                    conn.execute(
                        "UPDATE tasks SET status = 'done', completed_at = ? WHERE id = ? AND status != 'done'",
                        (now_iso(), row["task_id"]),
                    )
        if updates:
            set_clause = ", ".join(f"{k} = ?" for k in updates)
            conn.execute(f"UPDATE protocol_runs SET {set_clause} WHERE id = ?", (*updates.values(), run_id))
    run = get_protocol_run(run_id)
    assert run is not None
    return run


def get_sidebar_prefs() -> dict[str, Any]:
    with connect() as conn:
        rows = {
            r["key"]: r["value"]
            for r in conn.execute(
                "SELECT key, value FROM user_kv WHERE key IN ('scratchpad', 'pinned_protocols')"
            ).fetchall()
        }
    has_pins = "pinned_protocols" in rows
    try:
        pins = json.loads(rows["pinned_protocols"]) if has_pins else []
        if not isinstance(pins, list):
            pins = []
    except Exception:
        pins = []
    return {
        "scratchpad": rows.get("scratchpad", ""),
        "pinned_protocols": [str(x).strip() for x in pins if str(x).strip()],
        "pins_customized": has_pins,
    }


def update_sidebar_prefs(
    scratchpad: str | None = None,
    pinned_protocols: list[str] | None = None,
) -> dict[str, Any]:
    ts = now_iso()
    with connect() as conn:
        if scratchpad is not None:
            conn.execute(
                """
                INSERT INTO user_kv (key, value, updated_at) VALUES ('scratchpad', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (str(scratchpad)[:20000], ts),
            )
        if pinned_protocols is not None:
            seen: set[str] = set()
            clean_pins: list[str] = []
            for p in pinned_protocols:
                s = str(p).strip()
                if s and s not in seen:
                    seen.add(s)
                    clean_pins.append(s)
            conn.execute(
                """
                INSERT INTO user_kv (key, value, updated_at) VALUES ('pinned_protocols', ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (json.dumps(clean_pins), ts),
            )
    return get_sidebar_prefs()


def cleanup_deleted_protocol(slug: str) -> None:
    clean = slug.strip()
    if not clean:
        return
    with connect() as conn:
        conn.execute(
            "UPDATE protocol_runs SET status = 'cancelled', completed_at = ? WHERE protocol_slug = ? AND status = 'active'",
            (now_iso(), clean),
        )
        conn.execute(
            "UPDATE tasks SET protocol_slug = '' WHERE protocol_slug = ?",
            (clean,),
        )
        prow = conn.execute("SELECT value FROM user_kv WHERE key = 'pinned_protocols'").fetchone()
        if prow:
            try:
                cur = [str(x) for x in json.loads(prow["value"]) if str(x) != clean]
                conn.execute(
                    "UPDATE user_kv SET value = ?, updated_at = ? WHERE key = 'pinned_protocols'",
                    (json.dumps(cur), now_iso()),
                )
            except Exception:
                pass


def get_briefing() -> dict[str, Any]:
    today_tasks = list_tasks("today")
    projects = list_projects(include_archived=False)
    blockers = [
        {"slug": p["slug"], "name": p["name"], "blocker": p["blocker"], "next_action": p["next_action"]}
        for p in projects
        if p["blocker"]
    ]
    with connect() as conn:
        queued_lcm = [
            dict(r)
            for r in conn.execute(
                """
                SELECT b.project_slug, b.block_id, b.slide_id, b.subgroup,
                       t.id AS target_id, t.compartment, t.status, t.assay, t.batch_id, t.notes
                FROM lcm_targets t
                JOIN lcm_blocks b ON b.id = t.block_ref_id
                JOIN projects p ON p.slug = b.project_slug
                WHERE p.archived = 0 AND t.status IN ('queued', 'redo', 'need')
                ORDER BY CASE t.status WHEN 'queued' THEN 0 WHEN 'redo' THEN 1 ELSE 2 END, b.project_slug, b.block_id
                LIMIT 40
                """
            ).fetchall()
        ]
        counts = dict(
            conn.execute(
                """
                SELECT
                    COALESCE(SUM(CASE WHEN t.status = 'queued' THEN 1 ELSE 0 END), 0) AS queued,
                    COALESCE(SUM(CASE WHEN t.status = 'redo' THEN 1 ELSE 0 END), 0) AS redo,
                    COALESCE(SUM(CASE WHEN t.status = 'need' THEN 1 ELSE 0 END), 0) AS need,
                    COALESCE(SUM(CASE WHEN t.status IN ('dissected','qc_passed','sequenced') THEN 1 ELSE 0 END), 0) AS have
                FROM lcm_targets t
                JOIN lcm_blocks b ON b.id = t.block_ref_id
                JOIN projects p ON p.slug = b.project_slug
                WHERE p.archived = 0
                """
            ).fetchone()
        )
        rnaseq_counts = dict(
            conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COALESCE(SUM(CASE WHEN l.lib_type = 'LCM' THEN 1 ELSE 0 END), 0) AS lcm,
                    COALESCE(SUM(CASE WHEN l.lib_type = 'BULK' THEN 1 ELSE 0 END), 0) AS bulk,
                    COALESCE(SUM(CASE WHEN l.status = 'sequenced' THEN 1 ELSE 0 END), 0) AS sequenced,
                    COALESCE(SUM(CASE WHEN l.status = 'prepped' THEN 1 ELSE 0 END), 0) AS prepped,
                    COALESCE(SUM(CASE WHEN l.status = 'hold' THEN 1 ELSE 0 END), 0) AS hold,
                    COALESCE(SUM(CASE WHEN l.in_analysis = 1 THEN 1 ELSE 0 END), 0) AS in_analysis
                FROM rnaseq_libraries l
                JOIN projects p ON p.slug = l.project_slug
                WHERE p.archived = 0
                """
            ).fetchone()
        )
    now_dt = datetime.now()
    today = now_dt.strftime("%Y-%m-%d")
    active_runs = list_protocol_runs(active_only=True)
    today_events = [
        e
        for e in list_events()
        if e["start_date"] <= today <= e["end_date"] and not is_event_over(e, now_dt)
    ]
    return {
        "date": today,
        "today_tasks": today_tasks,
        "today_events": today_events,
        "rolled_over_count": sum(1 for t in today_tasks if t["rolled_over"]),
        "blockers": blockers,
        "lcm_counts": counts,
        "lcm_priority": queued_lcm,
        "rnaseq_counts": rnaseq_counts,
        "active_runs": active_runs,
        "sidebar_prefs": get_sidebar_prefs(),
        "dissection_queue": list_dissection_queue(),
    }
