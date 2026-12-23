from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import secrets
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

from . import auth, db, markdown_sop

log = logging.getLogger("focal.cloud_sync")

DEFAULT_WORKER_NAME = "focal-lite"
_WAKE_EVENT = threading.Event()
_STOP_EVENT = threading.Event()
_SYNC_THREAD: threading.Thread | None = None
_ID_REMAP: dict[tuple[str, str, int], int] = {}


def get_cloud_config() -> dict[str, str]:
    db.load_local_env()
    return {
        "url": os.environ.get("FOCAL_CLOUD_URL", "").strip().rstrip("/"),
        "sync_key": os.environ.get("FOCAL_CLOUD_SYNC_KEY", "").strip(),
        "worker_name": os.environ.get("FOCAL_CLOUD_WORKER_NAME", DEFAULT_WORKER_NAME).strip() or DEFAULT_WORKER_NAME,
    }


def is_configured() -> bool:
    cfg = get_cloud_config()
    return bool(cfg["url"] and cfg["sync_key"]) and os.environ.get("FOCAL_DISABLE_CLOUD_SYNC") != "1"


def poke() -> None:
    """Wake the background sync loop immediately after a local mutation."""
    _WAKE_EVENT.set()


def _upsert_env_vars(updates: dict[str, str]) -> Path:
    env_path = Path.home() / ".config" / "focal.env"
    env_path.parent.mkdir(parents=True, exist_ok=True)
    lines = env_path.read_text(encoding="utf-8", errors="replace").splitlines() if env_path.is_file() else []
    remaining = dict(updates)
    new_lines: list[str] = []
    for raw in lines:
        s = raw.strip()
        if s and not s.startswith("#") and "=" in s:
            k = s.split("=", 1)[0].strip()
            if k in remaining:
                new_lines.append(f'{k}="{remaining.pop(k)}"')
                continue
        new_lines.append(raw)
    for k, v in remaining.items():
        new_lines.append(f'{k}="{v}"')
    env_path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
    os.chmod(env_path, 0o600)
    for k, v in updates.items():
        os.environ[k] = v
    return env_path


def _export_auth_users() -> tuple[list[dict[str, Any]], str]:
    with auth._auth_conn() as conn:
        rows = conn.execute(
            "SELECT username, display_name, password_hash, is_admin, ics_token FROM users ORDER BY id ASC"
        ).fetchall()
    users = [
        {
            "username": r["username"],
            "display_name": r["display_name"],
            "password_hash": r["password_hash"],
            "is_admin": bool(r["is_admin"]),
            "ics_token": r["ics_token"],
        }
        for r in rows
    ]
    digest = hashlib.sha256(json.dumps(users, sort_keys=True).encode("utf-8")).hexdigest()
    return users, digest


def build_user_snapshot(user: dict[str, Any]) -> tuple[dict[str, Any], str]:
    """Build sanitized off-VPN user state (strictly excluding Projects, reports, and filesystem paths)."""
    with db.user_scope(user):
        db.init_db()
        with db.connect() as conn:
            tasks = [dict(r) for r in conn.execute("SELECT * FROM tasks ORDER BY id ASC").fetchall()]
            exps = [dict(r) for r in conn.execute("SELECT * FROM experiments ORDER BY id ASC").fetchall()]
            bstat_rows = conn.execute(
                """
                SELECT bs.project_slug, COALESCE(p.name, bs.project_slug) AS project_name,
                       COALESCE(p.compartments_json, '[]') AS compartments_json,
                       bs.block_id, bs.dissection_complete, bs.dissection_queue_json,
                       bs.dissection_priority, bs.remark
                FROM rnaseq_block_status bs
                LEFT JOIN projects p ON p.slug = bs.project_slug
                WHERE COALESCE(p.archived, 0) = 0
                ORDER BY bs.project_slug ASC, bs.block_id ASC
                """
            ).fetchall()
            lib_rows = [
                db._row_to_rnaseq_lib(r)
                for r in conn.execute("SELECT * FROM rnaseq_libraries ORDER BY id ASC").fetchall()
            ]

        block_statuses: list[dict[str, Any]] = []
        for r in bstat_rows:
            dq = db._parse_dissection_queue(r["dissection_queue_json"])
            if not dq and not r["dissection_complete"] and not r["remark"]:
                continue
            try:
                pcomps = [str(c).upper() for c in json.loads(r["compartments_json"] or "[]")]
            except Exception:
                pcomps = []
            if r["project_slug"] == "Nasal_Polyp":
                pcomps = ["STROMAL", "EPITHELIAL", "SEROMUCOGLAND"] + [
                    c for c in pcomps if c not in ("STROMAL", "EPITHELIAL", "SEROMUCOGLAND", "IMMUNE")
                ]
            block_statuses.append(
                {
                    "project_slug": r["project_slug"],
                    "project_name": r["project_name"],
                    "comp_order": pcomps,
                    "block_id": r["block_id"],
                    "dissection_complete": bool(r["dissection_complete"]),
                    "dissection_queue": dq,
                    "dissection_priority": bool(r["dissection_priority"]),
                    "remark": r["remark"] or "",
                }
            )

        protocols_map: dict[str, dict[str, Any]] = {}
        for summary in markdown_sop.list_protocols():
            slug = summary["slug"]
            full = markdown_sop.get_protocol(slug)
            fpath = markdown_sop.get_protocol_file_path(slug)
            if full:
                raw_txt = fpath.read_text(encoding="utf-8", errors="replace") if fpath and fpath.is_file() else ""
                protocols_map[slug] = {**full, "raw": raw_txt}

        data = {
            "tz": os.environ.get("TZ", "Asia/Singapore"),
            "tasks": tasks,
            "events": db.list_events(),
            "templates": db.list_templates(),
            "experiments": exps,
            "block_statuses": block_statuses,
            "rnaseq_libraries": lib_rows,
            "protocols": protocols_map,
            "runs": db.list_protocol_runs(),
            "sidebar_prefs": db.get_sidebar_prefs(),
        }
        digest = hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()
        return data, digest


def _resolve_id(uname: str, kind: str, raw_id: Any) -> int | None:
    if raw_id is None or raw_id == "":
        return None
    val = int(raw_id)
    return _ID_REMAP.get((uname, kind, val), val)


def apply_cloud_op_to_local(user: dict[str, Any], op: dict[str, Any]) -> None:
    uname = user["username"]
    act = str(op.get("action") or "")
    p = op.get("payload") or {}
    assigned = op.get("assigned_id")

    with db.user_scope(user):
        db.init_db()
        if act == "task.create":
            exp_id = _resolve_id(uname, "exp", p.get("experiment_id"))
            created = db.create_task(
                title=str(p.get("title") or ""),
                scheduled_date=p.get("scheduled_date") or db.today_iso(),
                start_time=str(p.get("start_time") or ""),
                duration_min=int(p.get("duration_min") or 60),
                project_slug=p.get("project_slug") or None,
                protocol_slug=str(p.get("protocol_slug") or ""),
                experiment_id=exp_id,
                notes=str(p.get("notes") or ""),
            )
            if assigned:
                _ID_REMAP[(uname, "task", int(assigned))] = int(created["id"])

        elif act == "task.update":
            tid = _resolve_id(uname, "task", op.get("id"))
            if tid:
                db.update_task(tid, p)

        elif act == "task.delete":
            tid = _resolve_id(uname, "task", op.get("id"))
            if tid:
                db.delete_task(tid)

        elif act == "event.create":
            sdate = p.get("start_date") or db.today_iso()
            created = db.create_event(
                title=str(p.get("title") or ""),
                start_date=sdate,
                end_date=p.get("end_date") or sdate,
                start_time=str(p.get("start_time") or ""),
                end_time=str(p.get("end_time") or ""),
                category=str(p.get("category") or "event"),
                notes=str(p.get("notes") or ""),
            )
            if assigned:
                _ID_REMAP[(uname, "event", int(assigned))] = int(created["id"])

        elif act == "event.update":
            eid = _resolve_id(uname, "event", op.get("id"))
            if eid:
                db.update_event(eid, p)

        elif act == "event.delete":
            eid = _resolve_id(uname, "event", op.get("id"))
            if eid:
                db.delete_event(eid)

        elif act == "template.save":
            tid = _resolve_id(uname, "tpl", op.get("id"))
            saved = db.save_template(
                name=str(p.get("name") or ""),
                description=str(p.get("description") or ""),
                steps=p.get("steps") or [],
                template_id=tid,
            )
            if assigned and not tid:
                _ID_REMAP[(uname, "tpl", int(assigned))] = int(saved["id"])

        elif act == "template.delete":
            tid = _resolve_id(uname, "tpl", op.get("id"))
            if tid:
                db.delete_template(tid)

        elif act == "experiment.create":
            tpl_id = _resolve_id(uname, "tpl", p.get("template_id"))
            created = db.create_experiment(
                title=str(p.get("title") or ""),
                start_date=str(p.get("start_date") or db.today_iso()),
                project_slug=p.get("project_slug") or None,
                batch_id=str(p.get("batch_id") or ""),
                notes=str(p.get("notes") or ""),
                template_id=tpl_id,
                custom_steps=p.get("steps"),
            )
            if assigned:
                _ID_REMAP[(uname, "exp", int(assigned))] = int(created["id"])

        elif act == "experiment.update":
            eid = _resolve_id(uname, "exp", op.get("id"))
            if eid:
                db.update_experiment(eid, p)

        elif act == "experiment.shift":
            eid = _resolve_id(uname, "exp", op.get("id"))
            if eid:
                db.shift_experiment(eid, int(p.get("delta_days", 1)))

        elif act == "experiment.delete":
            eid = _resolve_id(uname, "exp", op.get("id"))
            if eid:
                db.delete_experiment(eid)

        elif act == "block.upsert":
            ps = str(p.get("project_slug") or "").strip()
            if ps and not db.get_project(ps):
                db.upsert_project_manual(ps, ps.replace("_", " "))
            db.upsert_rnaseq_block_status(
                project_slug=ps,
                block_id=str(p.get("block_id") or ""),
                dissection_complete=p.get("dissection_complete") if "dissection_complete" in p else None,
                remark=p.get("remark") if "remark" in p else None,
                dissection_queue=p.get("dissection_queue") if "dissection_queue" in p else None,
                dissection_priority=p.get("dissection_priority") if "dissection_priority" in p else None,
            )

        elif act == "prefs.update":
            db.update_sidebar_prefs(
                scratchpad=p.get("scratchpad") if "scratchpad" in p else None,
                pinned_protocols=p.get("pinned_protocols") if "pinned_protocols" in p else None,
            )

        elif act == "protocol.save":
            slug = str(op.get("slug") or p.get("slug") or p.get("title") or "").strip()
            content = str(p.get("content") or "")
            existing = markdown_sop.get_protocol(slug) if slug else None
            markdown_sop.save_protocol(slug_or_title=slug, content=content, is_new=(existing is None))

        elif act == "protocol.delete":
            slug = str(op.get("slug") or "").strip()
            if slug:
                markdown_sop.delete_protocol(slug)
                db.cleanup_deleted_protocol(slug)

        elif act == "run.create":
            slug = str(p.get("protocol_slug") or "").strip()
            prot = markdown_sop.get_protocol(slug)
            if prot:
                created = db.create_protocol_run(
                    protocol_slug=slug,
                    protocol_title=prot["title"],
                    sample_count=int(p.get("sample_count") or 8),
                    overage_pct=float(p["overage_pct"]) if p.get("overage_pct") is not None else prot["default_overage_pct"],
                    project_slug=p.get("project_slug") or None,
                    experiment_id=_resolve_id(uname, "exp", p.get("experiment_id")),
                    task_id=_resolve_id(uname, "task", p.get("task_id")),
                    batch_id=str(p.get("batch_id") or ""),
                )
                if assigned:
                    _ID_REMAP[(uname, "run", int(assigned))] = int(created["id"])

        elif act == "run.update":
            rid = _resolve_id(uname, "run", op.get("id"))
            if rid:
                db.update_protocol_run(rid, p)

        elif act == "rnaseq.create":
            ps = str(p.get("project_slug") or "").strip()
            if ps and not db.get_project(ps):
                db.upsert_project_manual(ps, ps.replace("_", " "))
            created = db.upsert_rnaseq_library(p)
            if assigned:
                _ID_REMAP[(uname, "rna", int(assigned))] = int(created["id"])

        elif act == "rnaseq.update":
            lid = _resolve_id(uname, "rna", op.get("id"))
            if lid:
                db.update_rnaseq_library(lid, p)

        elif act == "rnaseq.delete":
            lid = _resolve_id(uname, "rna", op.get("id"))
            if lid:
                db.delete_rnaseq_library(lid)


def _cloud_req(method: str, path: str, body: dict[str, Any] | None = None, timeout: int = 20) -> dict[str, Any]:
    cfg = get_cloud_config()
    if not cfg["url"] or not cfg["sync_key"]:
        raise RuntimeError("Cloud sync URL / key not configured")
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(
        f"{cfg['url']}{path}",
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {cfg['sync_key']}",
            "Content-Type": "application/json; charset=utf-8",
            "User-Agent": "Focal-Campus-Sync/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def sync_once(force_push: bool = False) -> dict[str, Any]:
    """Pull & replay any pending off-VPN mutations, then push changed user snapshots."""
    pulled = _cloud_req("GET", "/api/_sync/pull")
    ops = pulled.get("ops") or []
    remote_hashes = pulled.get("snapshot_hashes") or {}
    remote_auth_hash = pulled.get("auth_hash") or ""

    users_by_name = {u["username"]: u for u in auth.list_users()}
    max_op_id: int | None = None
    applied_count = 0

    for item in ops:
        oid = int(item["id"])
        max_op_id = oid if max_op_id is None else max(max_op_id, oid)
        u = users_by_name.get(item.get("username") or "")
        if not u:
            continue
        try:
            apply_cloud_op_to_local(u, item.get("op") or {})
            applied_count += 1
        except Exception as exc:
            log.warning("Skipping invalid cloud op #%s (%s): %s", oid, item.get("op", {}).get("action"), exc)

    auth_users, local_auth_hash = _export_auth_users()
    need_auth_push = force_push or (local_auth_hash != remote_auth_hash)

    snapshots_to_push: dict[str, Any] = {}
    for uname, u in users_by_name.items():
        snap, snap_hash = build_user_snapshot(u)
        if force_push or max_op_id is not None or remote_hashes.get(uname) != snap_hash:
            snapshots_to_push[uname] = {"hash": snap_hash, "data": snap}

    pushed_users = list(snapshots_to_push.keys())
    if max_op_id is not None or need_auth_push or snapshots_to_push:
        payload: dict[str, Any] = {}
        if max_op_id is not None:
            payload["acked_op_id"] = max_op_id
        if need_auth_push:
            payload["auth_users"] = auth_users
            payload["auth_hash"] = local_auth_hash
        if snapshots_to_push:
            payload["snapshots"] = snapshots_to_push
        _cloud_req("POST", "/api/_sync/push", payload, timeout=30)

    return {
        "ops_applied": applied_count,
        "users_pushed": pushed_users,
        "auth_pushed": need_auth_push,
    }


def _sync_worker_loop() -> None:
    interval = max(5, int(os.environ.get("FOCAL_CLOUD_SYNC_INTERVAL_SEC", "15") or 15))
    while not _STOP_EVENT.is_set():
        if is_configured():
            try:
                sync_once(force_push=False)
            except Exception as exc:
                log.warning("Cloud Lite sync cycle error: %s", exc)
        _WAKE_EVENT.wait(timeout=interval)
        _WAKE_EVENT.clear()


def start_background_sync() -> None:
    global _SYNC_THREAD
    if not is_configured():
        return
    if _SYNC_THREAD and _SYNC_THREAD.is_alive():
        return
    _STOP_EVENT.clear()
    _SYNC_THREAD = threading.Thread(target=_sync_worker_loop, name="focal-cloud-sync", daemon=True)
    _SYNC_THREAD.start()


def stop_background_sync() -> None:
    _STOP_EVENT.set()
    _WAKE_EVENT.set()


# --- Cloudflare Worker Bundler & Deployer (Zero npm / wrangler needed) ---


def _build_assets_module() -> str:
    static_dir = db.APP_ROOT / "static"
    asset_specs = [
        ("index.html", "text/html; charset=utf-8", False),
        ("styles.css", "text/css; charset=utf-8", False),
        ("app.js", "application/javascript; charset=utf-8", False),
        ("manifest.json", "application/manifest+json; charset=utf-8", False),
        ("icon.svg", "image/svg+xml", False),
        ("icon-192.png", "image/png", True),
        ("icon-512.png", "image/png", True),
        ("apple-touch-icon.png", "image/png", True),
    ]
    assets: dict[str, dict[str, Any]] = {}
    for fname, mime, is_bin in asset_specs:
        fpath = static_dir / fname
        if not fpath.is_file():
            continue
        if is_bin:
            body = base64.b64encode(fpath.read_bytes()).decode("ascii")
        else:
            body = fpath.read_text(encoding="utf-8")
        assets[f"/static/{fname}"] = {"type": mime, "b64": is_bin, "body": body}
    return "export const ASSETS = " + json.dumps(assets, ensure_ascii=False) + ";\n"


def _cf_api(
    method: str,
    path: str,
    token: str,
    body: bytes | None = None,
    content_type: str = "application/json",
) -> dict[str, Any]:
    req = urllib.request.Request(
        f"https://api.cloudflare.com/client/v4/{path}",
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": content_type,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=45) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as err:
        detail = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Cloudflare API {method} {path} failed ({err.code}): {detail[:400]}") from err


def deploy_cloud_worker(worker_name: str | None = None) -> dict[str, Any]:
    """Bundle static UI + cloud/worker.js and deploy directly to the user's Cloudflare account."""
    db.load_local_env()
    token = os.environ.get("CLOUDFLARE_API_TOKEN", "").strip()
    if not token:
        raise RuntimeError("CLOUDFLARE_API_TOKEN is missing from ~/.config/focal.env")

    cfg = get_cloud_config()
    wname = (worker_name or cfg["worker_name"] or DEFAULT_WORKER_NAME).strip()
    sync_key = cfg["sync_key"] or secrets.token_urlsafe(32)

    accts = _cf_api("GET", "accounts", token)
    if not accts.get("result"):
        raise RuntimeError("No Cloudflare account accessible by this API token")
    account_id = accts["result"][0]["id"]

    sub_res = _cf_api("GET", f"accounts/{account_id}/workers/subdomain", token)
    subdomain = (sub_res.get("result") or {}).get("subdomain") or ""
    if not subdomain:
        raise RuntimeError("Cloudflare Workers subdomain is not activated yet; open Workers & Pages in Cloudflare Dashboard once.")

    # Check if the Worker script already has the v1 Durable Object migration applied
    already_migrated = False
    try:
        settings = _cf_api("GET", f"accounts/{account_id}/workers/scripts/{wname}/settings", token)
        bindings = (settings.get("result") or {}).get("bindings") or []
        already_migrated = any(b.get("type") == "durable_object_namespace" and b.get("class_name") == "FocalLiteStore" for b in bindings)
    except RuntimeError:
        already_migrated = False

    worker_js = (db.APP_ROOT / "cloud" / "worker.js").read_text(encoding="utf-8")
    assets_js = _build_assets_module()

    metadata: dict[str, Any] = {
        "main_module": "worker.js",
        "compatibility_date": "2025-01-01",
        "compatibility_flags": ["nodejs_compat"],
        "bindings": [
            {
                "type": "durable_object_namespace",
                "name": "FOCAL_STORE",
                "class_name": "FocalLiteStore",
            },
            {
                "type": "secret_text",
                "name": "FOCAL_SYNC_KEY",
                "text": sync_key,
            },
        ],
    }
    if not already_migrated:
        metadata["migrations"] = {
            "new_tag": "v1",
            "new_sqlite_classes": ["FocalLiteStore"],
        }

    boundary = "----FocalWorkerBoundary" + secrets.token_hex(12)
    parts: list[bytes] = []

    def _add_part(name: str, filename: str, ctype: str, payload: str) -> None:
        parts.append(
            (
                f"--{boundary}\r\n"
                f'Content-Disposition: form-data; name="{name}"; filename="{filename}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n"
                f"{payload}\r\n"
            ).encode("utf-8")
        )

    _add_part("metadata", "metadata.json", "application/json", json.dumps(metadata))
    _add_part("worker.js", "worker.js", "application/javascript+module", worker_js)
    _add_part("assets.js", "assets.js", "application/javascript+module", assets_js)
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    multipart_body = b"".join(parts)

    _cf_api(
        "PUT",
        f"accounts/{account_id}/workers/scripts/{wname}",
        token,
        body=multipart_body,
        content_type=f"multipart/form-data; boundary={boundary}",
    )

    # Enable https://<worker_name>.<subdomain>.workers.dev route
    _cf_api(
        "POST",
        f"accounts/{account_id}/workers/scripts/{wname}/subdomain",
        token,
        body=json.dumps({"enabled": True}).encode("utf-8"),
    )

    cloud_url = f"https://{wname}.{subdomain}.workers.dev"
    _upsert_env_vars(
        {
            "FOCAL_CLOUD_URL": cloud_url,
            "FOCAL_CLOUD_SYNC_KEY": sync_key,
            "FOCAL_CLOUD_WORKER_NAME": wname,
        }
    )

    import time
    initial: dict[str, Any] = {}
    for attempt in range(6):
        try:
            initial = sync_once(force_push=True)
            break
        except urllib.error.HTTPError as err:
            if err.code in (404, 502, 503) and attempt < 5:
                time.sleep(1.5)
                continue
            raise
    return {
        "cloud_url": cloud_url,
        "worker_name": wname,
        "initial_sync": initial,
    }
