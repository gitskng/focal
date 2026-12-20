from __future__ import annotations

import json
import os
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
    category TEXT NOT NULL DEFAULT 'event',
    notes TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_date_status ON tasks(scheduled_date, status);
CREATE INDEX IF NOT EXISTS idx_blocked_events_dates ON blocked_events(start_date, end_date);
CREATE INDEX IF NOT EXISTS idx_lcm_blocks_project ON lcm_blocks(project_slug);
CREATE INDEX IF NOT EXISTS idx_lcm_targets_status ON lcm_targets(status);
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
            ("inputs_json", "TEXT NOT NULL DEFAULT '{}'"),
        ):
            if col_name not in existing_cols:
                conn.execute(f"ALTER TABLE projects ADD COLUMN {col_name} {col_def}")

        count = conn.execute("SELECT COUNT(*) FROM experiment_templates").fetchone()[0]
        if count == 0:
            ts = now_iso()
            for tpl in DEFAULT_TEMPLATES:
                conn.execute(
                    "INSERT INTO experiment_templates (name, description, steps_json, created_at) VALUES (?, ?, ?, ?)",
                    (tpl["name"], tpl["description"], json.dumps(tpl["steps"]), ts),
                )


def _row_to_project(row: sqlite3.Row, funnel_live: dict[str, int] | None = None) -> dict[str, Any]:
    d = dict(row)
    d["archived"] = bool(d["archived"])
    d["compartments"] = json.loads(d.pop("compartments_json") or "[]")
    overrides = json.loads(d.pop("funnel_overrides_json") or "{}")
    d["changelog"] = json.loads(d.pop("changelog_json") or "[]")
    d["reports"] = json.loads(d.pop("reports_json", "[]") or "[]")
    d["inputs"] = json.loads(d.pop("inputs_json", "{}") or "{}")
    live = funnel_live or {"blocks": 0, "dissected": 0, "qc_passed": 0, "sequenced": 0, "need_targets": 0, "queued_targets": 0}
    d["funnel_overrides"] = overrides
    d["funnel_live"] = live
    d["funnel"] = {
        "cases": overrides.get("cases") if overrides.get("cases") is not None else live["blocks"],
        "dissected": overrides.get("dissected") if overrides.get("dissected") is not None else live["dissected"],
        "qc_passed": overrides.get("qc_passed") if overrides.get("qc_passed") is not None else live["qc_passed"],
        "sequenced": overrides.get("sequenced") if overrides.get("sequenced") is not None else live["sequenced"],
        "analyzed": overrides.get("analyzed") if overrides.get("analyzed") is not None else 0,
        "need_targets": live["need_targets"],
        "queued_targets": live["queued_targets"],
    }
    return d


def compute_project_funnels(conn: sqlite3.Connection) -> dict[str, dict[str, int]]:
    out: dict[str, dict[str, int]] = {}
    for row in conn.execute("SELECT project_slug, COUNT(*) AS c FROM lcm_blocks GROUP BY project_slug"):
        out[row["project_slug"]] = {
            "blocks": row["c"],
            "dissected": 0,
            "qc_passed": 0,
            "sequenced": 0,
            "need_targets": 0,
            "queued_targets": 0,
        }
    sql = """
        SELECT b.project_slug, b.id AS block_id, t.status
        FROM lcm_blocks b
        JOIN lcm_targets t ON t.block_ref_id = b.id
    """
    per_block: dict[tuple[str, int], set[str]] = {}
    for r in conn.execute(sql):
        ps = r["project_slug"]
        st = r["status"]
        info = out.setdefault(ps, {"blocks": 0, "dissected": 0, "qc_passed": 0, "sequenced": 0, "need_targets": 0, "queued_targets": 0})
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


def create_event(
    title: str,
    start_date: str | None = None,
    end_date: str | None = None,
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
    cat = (category or "event").strip().lower()
    if cat not in EVENT_CATEGORIES:
        raise ValueError(f"Invalid event category: {cat}")
    with connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO blocked_events (title, start_date, end_date, category, notes, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (clean_title, sdate, edate, cat, notes.strip(), now_iso()),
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
        if "start_date" in fields and fields["start_date"]:
            updates["start_date"] = new_start
        if "end_date" in fields and fields["end_date"]:
            updates["end_date"] = new_end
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
    today = today_iso()
    active_runs = list_protocol_runs(active_only=True)
    today_events = [e for e in list_events() if e["start_date"] <= today <= e["end_date"]]
    return {
        "date": today,
        "today_tasks": today_tasks,
        "today_events": today_events,
        "rolled_over_count": sum(1 for t in today_tasks if t["rolled_over"]),
        "blockers": blockers,
        "lcm_counts": counts,
        "lcm_priority": queued_lcm,
        "active_runs": active_runs,
    }
