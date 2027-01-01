from __future__ import annotations

import base64
import io
import os
import subprocess
import tarfile
import zipfile
from contextlib import asynccontextmanager
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from fastapi import FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import auth, cloud_sync, db, markdown_sop, sync, wsi

APP_VERSION = "0.9.1"
SHELL_VERSION = 3
SESSION_COOKIE = "focal_session"


def _ics_escape(val: str) -> str:
    return (
        (val or "")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def build_ics(
    tasks: list[dict[str, Any]],
    cal_name: str = "Focal",
    events: list[dict[str, Any]] | None = None,
) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//Focal Lab PA//EN",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_escape(cal_name)}",
    ]
    for t in tasks:
        if t.get("status") == "skipped":
            continue
        d_str = t.get("effective_date") or t["scheduled_date"]
        ev_date = date.fromisoformat(d_str)
        prefix = f"[{t['project_slug']}] " if t.get("project_slug") else ""
        done_mark = "✓ " if t.get("status") == "done" else ""
        summary = f"{done_mark}{prefix}{t['title']}"
        desc_parts = []
        if t.get("experiment_title"):
            exp_line = f"Experiment: {t['experiment_title']}"
            if t.get("experiment_batch"):
                exp_line += f" (Batch: {t['experiment_batch']})"
            desc_parts.append(exp_line)
        if t.get("protocol_slug"):
            desc_parts.append(f"Protocol: {t['protocol_slug']}")
        if t.get("rolled_over"):
            desc_parts.append(f"Carried over from {t['scheduled_date']}")
        if t.get("notes"):
            desc_parts.append(t["notes"])

        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:focal-task-{t['id']}@focal.local")
        lines.append(f"DTSTAMP:{stamp}")

        stime = (t.get("start_time") or "").strip()
        parsed_time: time | None = None
        if stime:
            try:
                parts = [int(x) for x in stime.split(":")]
                parsed_time = time(parts[0], parts[1] if len(parts) > 1 else 0)
            except (ValueError, IndexError):
                parsed_time = None

        if parsed_time is not None:
            dt_start = datetime.combine(ev_date, parsed_time)
            dt_end = dt_start + timedelta(minutes=max(5, int(t.get("duration_min") or 60)))
            lines.append(f"DTSTART:{dt_start.strftime('%Y%m%dT%H%M%S')}")
            lines.append(f"DTEND:{dt_end.strftime('%Y%m%dT%H%M%S')}")
        else:
            next_day = ev_date + timedelta(days=1)
            lines.append(f"DTSTART;VALUE=DATE:{ev_date.strftime('%Y%m%d')}")
            lines.append(f"DTEND;VALUE=DATE:{next_day.strftime('%Y%m%d')}")

        lines.append(f"SUMMARY:{_ics_escape(summary)}")
        if desc_parts:
            lines.append(f"DESCRIPTION:{_ics_escape(chr(10).join(desc_parts))}")
        lines.append("STATUS:CONFIRMED")
        lines.append("END:VEVENT")

    for ev in events or []:
        ev_start = date.fromisoformat(ev["start_date"])
        ev_end_excl = date.fromisoformat(ev["end_date"]) + timedelta(days=1)
        lines.append("BEGIN:VEVENT")
        lines.append(f"UID:focal-event-{ev['id']}@focal.local")
        lines.append(f"DTSTAMP:{stamp}")
        lines.append(f"DTSTART;VALUE=DATE:{ev_start.strftime('%Y%m%d')}")
        lines.append(f"DTEND;VALUE=DATE:{ev_end_excl.strftime('%Y%m%d')}")
        lines.append(f"SUMMARY:{_ics_escape('Blocked: ' + ev['title'])}")
        ev_desc = [f"Category: {ev.get('category') or 'event'}"]
        if ev.get("notes"):
            ev_desc.append(ev["notes"])
        lines.append(f"DESCRIPTION:{_ics_escape(chr(10).join(ev_desc))}")
        lines.append("TRANSP:OPAQUE")
        lines.append("STATUS:CONFIRMED")
        lines.append("END:VEVENT")

    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Touch auth table on startup without exposing or scanning any user workspace
    auth.user_count()
    cloud_sync.start_background_sync()
    try:
        yield
    finally:
        cloud_sync.stop_background_sync()


app = FastAPI(title="Focal", version=APP_VERSION, lifespan=lifespan)

STATIC_DIR = db.APP_ROOT / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


def _extract_request_user(request: Request) -> dict[str, Any] | None:
    raw_tok = request.cookies.get(SESSION_COOKIE, "")
    if not raw_tok:
        auth_hdr = request.headers.get("Authorization", "")
        if auth_hdr.lower().startswith("bearer "):
            raw_tok = auth_hdr[7:].strip()
    if raw_tok:
        user = auth.get_user_by_session(raw_tok)
        if user:
            return user
    if request.url.path.endswith((".ics", ".csv")):
        ics_tok = request.query_params.get("token", "").strip()
        if ics_tok:
            return auth.get_user_by_ics_token(ics_tok)
    return None


@app.middleware("http")
async def auth_and_cache_middleware(request: Request, call_next):
    path = request.url.path
    if not path.startswith("/api/"):
        resp = await call_next(request)
        if path == "/" or path.endswith((".js", ".css", ".html", ".json")):
            resp.headers["Cache-Control"] = "no-cache"
        return resp

    if path in ("/api/auth/status", "/api/auth/login", "/api/auth/setup", "/api/auth/logout"):
        return await call_next(request)

    user = _extract_request_user(request)
    if not user:
        return JSONResponse({"detail": "Sign in required"}, status_code=401)

    with db.user_scope(user):
        db.init_db()
        resp = await call_next(request)
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and resp.status_code < 400:
            cloud_sync.poke()
        return resp


def _handle_err(exc: Exception) -> HTTPException:
    if isinstance(exc, (KeyError, FileNotFoundError)):
        return HTTPException(status_code=404, detail=str(exc))
    if isinstance(exc, FileExistsError):
        return HTTPException(status_code=409, detail=str(exc))
    if isinstance(exc, PermissionError):
        return HTTPException(status_code=403, detail=str(exc))
    return HTTPException(status_code=400, detail=str(exc))


def _require_admin() -> dict[str, Any]:
    u = db.current_user()
    if not u or not u.get("is_admin"):
        raise HTTPException(status_code=403, detail="Administrator account required")
    return u


def _set_session_cookie(response: Response, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 30,
    )


@app.get("/")
def serve_index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})


@app.get("/mac-applet.tar.gz")
def serve_mac_applet_bundle():
    mac_dir = db.APP_ROOT / "desktop" / "mac"
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for fname in ("Info.plist", "Focal.swift", "build.sh", "icon_1024.png"):
            fpath = mac_dir / fname
            if fpath.is_file():
                tf.add(fpath, arcname=f"focal-mac/{fname}")
    return Response(
        content=buf.getvalue(),
        media_type="application/gzip",
        headers={"Content-Disposition": 'attachment; filename="focal-mac.tar.gz"'},
    )


@app.get("/mac-install.sh")
def serve_mac_installer(request: Request):
    base = str(request.base_url).rstrip("/")
    script = f"""#!/usr/bin/env bash
set -euo pipefail
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
echo "Downloading Focal macOS applet from {base}..."
curl -fsSL "{base}/mac-applet.tar.gz" | tar -xz -C "$TMP"
defaults write local.lab.focal FocalServerURL "{base}" || true
bash "$TMP/focal-mac/build.sh"
"""
    return PlainTextResponse(content=script, media_type="text/x-shellscript; charset=utf-8")


@app.get("/win-applet.zip")
def serve_win_applet_bundle():
    win_dir = db.APP_ROOT / "desktop" / "windows"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        for fname in ("Focal.cs", "Focal.manifest", "focal.ico", "build.ps1"):
            fpath = win_dir / fname
            if fpath.is_file():
                zf.write(fpath, arcname=fname)
    return Response(
        content=buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="focal-win.zip"'},
    )


@app.get("/win-install.ps1")
def serve_win_installer(request: Request):
    base = str(request.base_url).rstrip("/")
    build_body = (db.APP_ROOT / "desktop" / "windows" / "build.ps1").read_text(encoding="utf-8")
    idx = build_body.find("$ErrorActionPreference")
    core_body = build_body[idx:] if idx != -1 else build_body
    core_body = core_body.replace(
        "$srcDir = if ($PSScriptRoot) { $PSScriptRoot } else { (Get-Location).Path }",
        "$srcDir = $srcExtract",
    )
    script = f"""& {{
  $ErrorActionPreference = 'Stop'
  $ProgressPreference = 'SilentlyContinue'
  Add-Type -AssemblyName System.IO.Compression.FileSystem
  $cfgDir = Join-Path $env:LOCALAPPDATA 'Focal'
  [void](New-Item -ItemType Directory -Path $cfgDir -Force)
  $cfgFile = Join-Path $cfgDir 'connection.cfg'
  if (-not (Test-Path -LiteralPath $cfgFile)) {{
    [IO.File]::WriteAllLines($cfgFile, @('mode=url', 'url={base}', 'port=8765'))
  }}
  $tmp = Join-Path ([IO.Path]::GetTempPath()) ('focal-install-' + [Guid]::NewGuid().ToString('N'))
  $srcExtract = Join-Path $tmp 'src'
  [void][IO.Directory]::CreateDirectory($srcExtract)
  try {{
    $zip = Join-Path $tmp 'focal-win.zip'
    Write-Host 'Downloading Focal Windows applet from {base}...'
    Invoke-WebRequest -UseBasicParsing -Uri '{base}/win-applet.zip' -OutFile $zip
    [System.IO.Compression.ZipFile]::ExtractToDirectory($zip, $srcExtract)
    $OutputDir = Join-Path $env:LOCALAPPDATA 'Programs\\Focal'
    $NoShortcut = $false
    $Launch = $true
    {core_body}
  }} finally {{
    Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
  }}
}}
"""
    return PlainTextResponse(content=script, media_type="text/plain; charset=utf-8")


# --- Authentication & Account Endpoints ---


@app.get("/api/auth/status")
def api_auth_status(request: Request):
    total_users = auth.user_count()
    user = _extract_request_user(request)
    if not user:
        # Zero server/project/IP leakage when unauthenticated
        return {
            "authenticated": False,
            "setup_required": total_users == 0,
            "app_version": APP_VERSION,
            "shell_version": SHELL_VERSION,
        }
    cloud_cfg = cloud_sync.get_cloud_config()
    return {
        "authenticated": True,
        "setup_required": False,
        "cloud_lite": False,
        "cloud_url": cloud_cfg["url"],
        "app_version": APP_VERSION,
        "shell_version": SHELL_VERSION,
        "user": {
            "username": user["username"],
            "display_name": user["display_name"],
            "is_admin": user["is_admin"],
            "projects_dir": user["projects_dir"],
            "ics_token": user["ics_token"],
        },
    }


@app.post("/api/auth/setup")
async def api_auth_setup(request: Request, response: Response):
    body = await request.json()
    try:
        user = auth.register_initial_admin(
            username=str(body.get("username") or ""),
            password=str(body.get("password") or ""),
            projects_dir=str(body.get("projects_dir") or ""),
        )
        with db.user_scope(user):
            db.init_db()
            sync.sync_workspace_projects()
        tok = auth.create_session(user["id"])
        _set_session_cookie(response, tok)
        return {"authenticated": True, "user": user}
    except Exception as exc:
        raise _handle_err(exc)


@app.post("/api/auth/login")
async def api_auth_login(request: Request, response: Response):
    body = await request.json()
    try:
        user, tok = auth.authenticate(
            username=str(body.get("username") or ""),
            password=str(body.get("password") or ""),
        )
    except PermissionError as exc:
        raise HTTPException(status_code=401, detail=str(exc))
    except Exception as exc:
        raise _handle_err(exc)
    with db.user_scope(user):
        db.init_db()
        if not db.list_projects(include_archived=True):
            sync.sync_workspace_projects()
    _set_session_cookie(response, tok)
    return {"authenticated": True, "user": user}


@app.post("/api/auth/logout")
def api_auth_logout(request: Request, response: Response):
    auth.logout_session(request.cookies.get(SESSION_COOKIE, ""))
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


@app.get("/api/account/users")
def api_list_users():
    _require_admin()
    return [
        {k: v for k, v in u.items() if k != "ics_token"}
        for u in auth.list_users()
    ]


@app.post("/api/account/users")
async def api_admin_create_user(request: Request):
    _require_admin()
    body = await request.json()
    try:
        u = auth.create_user(
            username=str(body.get("username") or ""),
            password=str(body.get("password") or ""),
            projects_dir=str(body.get("projects_dir") or ""),
            is_admin=bool(body.get("is_admin", False)),
        )
        with db.user_scope(u):
            db.init_db()
            sync.sync_workspace_projects()
        return {k: v for k, v in u.items() if k != "ics_token"}
    except Exception as exc:
        raise _handle_err(exc)


@app.post("/api/account/password")
async def api_change_password(request: Request):
    u = db.current_user()
    assert u is not None
    body = await request.json()
    try:
        auth.authenticate(u["username"], str(body.get("current_password") or ""))
        auth.set_password(u["username"], str(body.get("new_password") or ""))
        return {"ok": True}
    except PermissionError:
        raise HTTPException(status_code=401, detail="Current password is incorrect")
    except Exception as exc:
        raise _handle_err(exc)


@app.patch("/api/account/settings")
async def api_update_account_settings(request: Request):
    u = db.current_user()
    assert u is not None
    body = await request.json()
    try:
        updated = auth.update_user_projects_dir(u["id"], str(body.get("projects_dir") or ""))
        with db.user_scope(updated):
            sync.sync_workspace_projects()
        return {"user": updated}
    except Exception as exc:
        raise _handle_err(exc)


# --- One-Click In-App Update System ---


def _git(*args: str, timeout: int = 12) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            ["git", *args],
            cwd=str(db.APP_ROOT),
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        return proc.returncode, (proc.stdout or proc.stderr or "").strip()
    except Exception as exc:
        return 1, str(exc)


@app.get("/api/system/update-status")
def api_update_status(check: bool = False):
    rc_head, local_sha = _git("rev-parse", "--short", "HEAD")
    if rc_head != 0:
        return {
            "app_version": APP_VERSION,
            "shell_version": SHELL_VERSION,
            "git_enabled": False,
            "local_commit": "",
            "remote_commit": "",
            "behind_count": 0,
            "update_available": False,
            "latest_message": "Not a git checkout",
        }

    rc_rem, remote_url = _git("config", "--get", "remote.origin.url")
    if check and rc_rem == 0 and remote_url:
        _git("fetch", "--quiet", "origin", "main", timeout=15)

    rc_orig, remote_sha = _git("rev-parse", "--short", "origin/main")
    behind = 0
    latest_msg = ""
    if rc_orig == 0 and remote_sha:
        rc_cnt, cnt_str = _git("rev-list", "--count", "HEAD..origin/main")
        if rc_cnt == 0 and cnt_str.isdigit():
            behind = int(cnt_str)
        _, latest_msg = _git("log", "-1", "--pretty=%s", "origin/main")
    else:
        remote_sha = local_sha

    return {
        "app_version": APP_VERSION,
        "shell_version": SHELL_VERSION,
        "git_enabled": True,
        "has_remote": bool(rc_rem == 0 and remote_url),
        "local_commit": local_sha,
        "remote_commit": remote_sha,
        "behind_count": behind,
        "update_available": behind > 0,
        "latest_message": latest_msg,
    }


@app.post("/api/system/update")
def api_apply_update():
    _require_admin()
    rc, out = _git("pull", "--ff-only", "origin", "main", timeout=25)
    if rc != 0:
        raise HTTPException(status_code=400, detail=f"git pull failed: {out}")

    _, new_sha = _git("rev-parse", "--short", "HEAD")
    # Also refresh Cloudflare Cloud Lite bundle automatically if configured
    if cloud_sync.is_configured():
        try:
            cloud_sync.deploy_cloud_worker()
        except Exception:
            pass
    # Check if managed by systemd user service; if so, restart gracefully after returning response
    svc_active = (
        subprocess.run(
            ["systemctl", "--user", "is-active", "focal.service"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        == "active"
    )
    if svc_active:
        subprocess.Popen(
            ["sh", "-c", "sleep 0.7 && systemctl --user restart focal.service"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    return {
        "ok": True,
        "updated_to": new_sha,
        "output": out,
        "restarting": svc_active,
    }


# --- Briefing & Projects ---


@app.get("/api/briefing")
def api_briefing():
    return db.get_briefing()


@app.get("/api/projects")
def api_list_projects(include_archived: bool = False):
    return db.list_projects(include_archived=include_archived)


@app.post("/api/projects/sync")
def api_sync_projects():
    return sync.sync_workspace_projects()


@app.post("/api/projects")
async def api_create_project(request: Request):
    body = await request.json()
    try:
        return db.upsert_project_manual(
            slug=str(body.get("slug") or body.get("name") or "").replace(" ", "_"),
            name=str(body.get("name") or body.get("slug") or ""),
            compartments=body.get("compartments"),
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.patch("/api/projects/{slug}")
async def api_update_project(slug: str, request: Request):
    body = await request.json()
    try:
        return db.update_project(slug, body)
    except Exception as exc:
        raise _handle_err(exc)


@app.patch("/api/projects/{slug}/reports")
async def api_update_project_reports(slug: str, request: Request):
    body = await request.json()
    try:
        return db.update_project_report_pref(
            slug=slug,
            action=str(body.get("action") or ""),
            rel_path=str(body.get("rel_path") or ""),
            title=str(body.get("title") or ""),
        )
    except Exception as exc:
        raise _handle_err(exc)


ALLOWED_REPORT_EXTS = {
    ".html", ".htm", ".pdf", ".md", ".txt",
    ".png", ".jpg", ".jpeg", ".svg", ".webp", ".gif", ".css",
}


@app.get("/api/projects/{slug}/files/{rel_path:path}")
def api_serve_project_report_file(slug: str, rel_path: str):
    proj = db.get_project(slug)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    try:
        target = sync.resolve_project_report_file(proj["folder_path"], rel_path)
    except Exception as exc:
        raise _handle_err(exc)
    if target.suffix.lower() not in ALLOWED_REPORT_EXTS:
        raise HTTPException(status_code=403, detail="File type is not a viewable report asset")
    if target.suffix.lower() == ".md":
        return PlainTextResponse(
            content=target.read_text(encoding="utf-8", errors="replace"),
            media_type="text/plain; charset=utf-8",
        )
    return FileResponse(target)


# --- LCM Tracker ---


@app.get("/api/lcm")
def api_get_lcm(
    project_slug: str | None = None,
    status_filter: str | None = None,
    batch_id: str | None = None,
    assay: str | None = None,
    search: str | None = None,
):
    return db.get_lcm_matrix(
        project_slug=project_slug or None,
        status_filter=status_filter or None,
        batch_id=batch_id or None,
        assay=assay or None,
        search=search or None,
    )


@app.post("/api/lcm/blocks")
async def api_create_lcm_block(request: Request):
    body = await request.json()
    try:
        return db.upsert_lcm_block(
            project_slug=str(body.get("project_slug") or ""),
            block_id=str(body.get("block_id") or ""),
            slide_id=str(body.get("slide_id") or ""),
            subgroup=str(body.get("subgroup") or ""),
            default_assay=str(body.get("default_assay") or "RNA"),
            notes=str(body.get("notes") or ""),
            init_compartments=body.get("init_compartments"),
            init_status=str(body.get("init_status") or "need"),
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.patch("/api/lcm/blocks/{block_ref_id}")
async def api_update_lcm_block(block_ref_id: int, request: Request):
    body = await request.json()
    try:
        return db.update_lcm_block(block_ref_id, body)
    except Exception as exc:
        raise _handle_err(exc)


@app.delete("/api/lcm/blocks/{block_ref_id}")
def api_delete_lcm_block(block_ref_id: int):
    db.delete_lcm_block(block_ref_id)
    return {"ok": True}


@app.put("/api/lcm/targets")
async def api_upsert_lcm_target(request: Request):
    body = await request.json()
    try:
        res = db.upsert_lcm_target(
            project_slug=str(body.get("project_slug") or ""),
            block_id=str(body.get("block_id") or ""),
            compartment=str(body.get("compartment") or ""),
            fields=body,
        )
        return {"target": res}
    except Exception as exc:
        raise _handle_err(exc)


@app.post("/api/lcm/csv-preview")
async def api_csv_preview(request: Request):
    body = await request.json()
    return sync.preview_csv(str(body.get("csv_text") or ""))


@app.post("/api/lcm/csv-import")
async def api_csv_import(request: Request):
    body = await request.json()
    try:
        return sync.import_lcm_csv(
            project_slug=str(body.get("project_slug") or ""),
            csv_text=str(body.get("csv_text") or ""),
            mapping=body.get("mapping") or {},
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/lcm/export.csv")
def api_csv_export(
    project_slug: str | None = None,
    status_filter: str | None = None,
    batch_id: str | None = None,
    assay: str | None = None,
    search: str | None = None,
):
    csv_data = sync.export_lcm_csv(
        project_slug=project_slug or None,
        status_filter=status_filter or None,
        batch_id=batch_id or None,
        assay=assay or None,
        search=search or None,
    )
    fname = f"focal_lcm_{project_slug or 'all'}_{db.today_iso()}.csv"
    return PlainTextResponse(
        content=csv_data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# --- RNA-Seq Libraries (LCM & BULK) ---


@app.get("/api/rnaseq")
def api_get_rnaseq(
    project_slug: str | None = None,
    lib_type: str | None = None,
    cohort: str | None = None,
    status_filter: str | None = None,
    compartment: str | None = None,
    batch_no: str | None = None,
    search: str | None = None,
    scope_project: str | None = None,
):
    return db.get_rnaseq_view(
        project_slug=project_slug or None,
        lib_type=lib_type or None,
        cohort=cohort or None,
        status_filter=status_filter or None,
        compartment=compartment or None,
        batch_no=batch_no or None,
        search=search or None,
        scope_project=scope_project or None,
    )


@app.post("/api/rnaseq/libraries")
async def api_create_rnaseq_library(request: Request):
    body = await request.json()
    try:
        return db.upsert_rnaseq_library(body)
    except Exception as exc:
        raise _handle_err(exc)


@app.patch("/api/rnaseq/libraries/{lib_id}")
async def api_update_rnaseq_library(lib_id: int, request: Request):
    body = await request.json()
    try:
        return db.update_rnaseq_library(lib_id, body)
    except Exception as exc:
        raise _handle_err(exc)


@app.delete("/api/rnaseq/libraries/{lib_id}")
def api_delete_rnaseq_library(lib_id: int):
    db.delete_rnaseq_library(lib_id)
    return {"ok": True}


@app.post("/api/rnaseq/import")
async def api_import_rnaseq(
    request: Request,
    filename: str = "",
    project_slug: str = "",
):
    ct = (request.headers.get("content-type") or "").lower()
    try:
        if "application/json" in ct:
            body = await request.json()
            fname = str(body.get("filename") or filename or "")
            pslug = str(body.get("project_slug") or project_slug or "")
            if body.get("data_b64"):
                raw = base64.b64decode(str(body["data_b64"]))
            else:
                raw = str(body.get("csv_text") or "").encode("utf-8")
        else:
            fname = filename or request.headers.get("x-filename", "")
            pslug = project_slug
            raw = await request.body()
        return sync.import_rnaseq_data(
            data=raw,
            filename=fname,
            default_project_slug=pslug,
            auto_create_projects=True,
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/rnaseq/export.csv")
def api_export_rnaseq_csv(
    project_slug: str | None = None,
    lib_type: str | None = None,
    cohort: str | None = None,
    status_filter: str | None = None,
    compartment: str | None = None,
    batch_no: str | None = None,
    search: str | None = None,
):
    csv_data = sync.export_rnaseq_csv(
        project_slug=project_slug or None,
        lib_type=lib_type or None,
        cohort=cohort or None,
        status_filter=status_filter or None,
        compartment=compartment or None,
        batch_no=batch_no or None,
        search=search or None,
    )
    parts = ["focal_rnaseq"]
    if lib_type:
        parts.append(lib_type.lower())
    if project_slug:
        parts.append(project_slug)
    parts.append(db.today_iso())
    fname = "_".join(parts) + ".csv"
    return PlainTextResponse(
        content=csv_data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


@app.get("/api/projects/{slug}/rnaseq-summary")
def api_get_project_rnaseq_summary(slug: str, cohort: str | None = None):
    try:
        res = db.get_project_rnaseq_summary(project_slug=slug, cohort=cohort or None)
        try:
            res["histo"] = wsi.get_public_project_histo_summary(slug)
        except Exception:
            res["histo"] = {"available": False, "patient_summary": {}}
        return res
    except Exception as exc:
        raise _handle_err(exc)


# --- Whole-Slide H&E, LMD Capture Gallery & GeoJSON Overlays (Peek Engine) ---


@app.get("/api/projects/{slug}/histo")
def api_get_project_histo(slug: str, refresh: bool = False):
    try:
        if refresh:
            wsi.invalidate_index_cache(slug)
        return wsi.get_public_project_histo_summary(slug)
    except Exception as exc:
        raise _handle_err(exc)


@app.put("/api/projects/{slug}/histo/config")
async def api_save_project_histo_config(slug: str, request: Request):
    body = await request.json()
    try:
        wsi.save_project_histo_config(slug, body)
        return wsi.get_public_project_histo_summary(slug)
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/projects/{slug}/histo/patients/{block_id}")
def api_get_patient_histo_slides(slug: str, block_id: str):
    try:
        return wsi.get_patient_slides_detail(slug, block_id)
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/projects/{slug}/histo/slides/{slide_id}/info")
def api_get_histo_slide_info(slug: str, slide_id: str):
    try:
        return wsi.get_slide_info(slug, slide_id)
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/projects/{slug}/histo/slides/{slide_id}/thumb.jpg")
def api_get_histo_slide_thumb(slug: str, slide_id: str, size: int = 320):
    try:
        jpg = wsi.get_slide_thumbnail_bytes(slug, slide_id, size=size)
        return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/projects/{slug}/histo/slides/{slide_id}/tiles/{level}/{col}_{row}.jpg")
def api_get_histo_slide_tile(slug: str, slide_id: str, level: int, col: int, row: int):
    try:
        jpg = wsi.get_slide_tile_bytes(slug, slide_id, level=level, col=col, row=row)
        if jpg is None:
            raise HTTPException(status_code=404, detail="Tile out of bounds")
        return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
    except HTTPException:
        raise
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/projects/{slug}/histo/overlays/{overlay_id}")
def api_get_histo_overlay_meta(slug: str, overlay_id: str):
    try:
        return wsi.get_overlay_metadata(slug, overlay_id)
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/projects/{slug}/histo/slides/{slide_id}/overlay-tiles/{level}/{col}_{row}.png")
def api_get_histo_overlay_tile(slug: str, slide_id: str, level: int, col: int, row: int, s: str = ""):
    try:
        png = wsi.render_overlay_tile_png(slug, slide_id, level=level, col=col, row=row, style_b64=s)
        return Response(content=png, media_type="image/png", headers={"Cache-Control": "private, max-age=600"})
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/projects/{slug}/histo/slides/{slide_id}/overlay-hit")
def api_hit_histo_overlay(slug: str, slide_id: str, x: float, y: float, tol: float = 8.0, s: str = ""):
    try:
        return wsi.hit_test_overlay(slug, slide_id, x=x, y=y, tol=tol, style_b64=s) or {"hit": False}
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/projects/{slug}/histo/slides/{slide_id}/annotations")
def api_get_histo_annotations(slug: str, slide_id: str):
    try:
        return wsi.get_slide_annotations(slug, slide_id)
    except Exception as exc:
        raise _handle_err(exc)


@app.put("/api/projects/{slug}/histo/slides/{slide_id}/annotations")
async def api_save_histo_annotations(slug: str, slide_id: str, request: Request):
    body = await request.json()
    try:
        if not isinstance(body, dict) or not isinstance(body.get("items"), list):
            raise ValueError("Payload must include an 'items' list")
        return wsi.save_slide_annotations(slug, slide_id, body["items"])
    except Exception as exc:
        raise _handle_err(exc)


# --- Dedicated Dissection Workspace (Registered WSI Polygons + Mapped LMD Images) ---


@app.get("/api/dissection/overview")
def api_get_dissection_overview(refresh: bool = False):
    try:
        return wsi.get_dissection_overview(refresh=refresh)
    except Exception as exc:
        raise _handle_err(exc)


@app.put("/api/dissection/config")
async def api_save_dissection_config(request: Request):
    body = await request.json()
    try:
        wsi.save_dissection_workspace_config(body if isinstance(body, dict) else {})
        return wsi.get_dissection_overview(refresh=True)
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/dissection/blocks/{block_key:path}/annotations")
def api_get_dissection_block_annotations(block_key: str):
    try:
        return wsi.get_dissection_block_detail(block_key)
    except Exception as exc:
        raise _handle_err(exc)


@app.put("/api/dissection/blocks/{block_key:path}/annotations")
async def api_save_dissection_block_annotations(block_key: str, request: Request):
    body = await request.json()
    try:
        if not isinstance(body, dict):
            raise ValueError("Invalid JSON payload")
        action = str(body.get("action") or "").strip()
        items = body.get("items")
        return wsi.save_dissection_block_annotations(block_key, items=items, action=action)
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/dissection/blocks/{block_key:path}")
def api_get_dissection_block_detail(block_key: str):
    try:
        return wsi.get_dissection_block_detail(block_key)
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/dissection/media/mapped/{rel_path:path}")
def api_get_dissection_mapped_image(rel_path: str, max_dim: int = 1500):
    try:
        jpg = wsi.render_dissection_mapped_image_jpeg(rel_path, max_dim=max_dim)
        return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/dissection/media/qc/{rel_path:path}")
def api_get_dissection_qc_image(rel_path: str):
    try:
        jpg = wsi.read_dissection_qc_image_bytes(rel_path)
        return Response(content=jpg, media_type="image/jpeg", headers={"Cache-Control": "private, max-age=3600"})
    except Exception as exc:
        raise _handle_err(exc)


@app.put("/api/rnaseq/blocks")
async def api_upsert_rnaseq_block_status(request: Request):
    body = await request.json()
    try:
        res = db.upsert_rnaseq_block_status(
            project_slug=str(body.get("project_slug") or ""),
            block_id=str(body.get("block_id") or ""),
            dissection_complete=body.get("dissection_complete") if "dissection_complete" in body else None,
            remark=body.get("remark") if "remark" in body else None,
            dissection_queue=body.get("dissection_queue") if "dissection_queue" in body else None,
            dissection_priority=body.get("dissection_priority") if "dissection_priority" in body else None,
        )
        res["collated_queue"] = db.list_dissection_queue()
        return res
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/projects/{slug}/rnaseq-blocks.csv")
def api_export_project_block_summary_csv(slug: str, cohort: str | None = None):
    try:
        csv_data = sync.export_project_block_summary_csv(project_slug=slug, cohort=cohort or None)
    except Exception as exc:
        raise _handle_err(exc)
    suffix = f"_{cohort.lower()}" if cohort else ""
    fname = f"focal_rnaseq_blocks_{slug}{suffix}_{db.today_iso()}.csv"
    return PlainTextResponse(
        content=csv_data,
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{fname}"'},
    )


# --- Templates, Experiments, Tasks & Calendar ---


@app.get("/api/templates")
def api_list_templates():
    return db.list_templates()


@app.post("/api/templates")
async def api_create_template(request: Request):
    body = await request.json()
    try:
        return db.save_template(
            name=str(body.get("name") or ""),
            description=str(body.get("description") or ""),
            steps=body.get("steps") or [],
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.put("/api/templates/{template_id}")
async def api_update_template(template_id: int, request: Request):
    body = await request.json()
    try:
        return db.save_template(
            name=str(body.get("name") or ""),
            description=str(body.get("description") or ""),
            steps=body.get("steps") or [],
            template_id=template_id,
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.delete("/api/templates/{template_id}")
def api_delete_template(template_id: int):
    db.delete_template(template_id)
    return {"ok": True}


@app.get("/api/experiments")
def api_list_experiments(include_completed: bool = False):
    return db.list_experiments(include_completed=include_completed)


@app.post("/api/experiments")
async def api_create_experiment(request: Request):
    body = await request.json()
    try:
        return db.create_experiment(
            title=str(body.get("title") or ""),
            start_date=str(body.get("start_date") or db.today_iso()),
            project_slug=body.get("project_slug") or None,
            batch_id=str(body.get("batch_id") or ""),
            notes=str(body.get("notes") or ""),
            template_id=int(body["template_id"]) if body.get("template_id") else None,
            custom_steps=body.get("steps"),
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.patch("/api/experiments/{exp_id}")
async def api_update_experiment(exp_id: int, request: Request):
    body = await request.json()
    try:
        return db.update_experiment(exp_id, body)
    except Exception as exc:
        raise _handle_err(exc)


@app.post("/api/experiments/{exp_id}/shift")
async def api_shift_experiment(exp_id: int, request: Request):
    body = await request.json()
    try:
        return db.shift_experiment(exp_id, int(body.get("delta_days", 1)))
    except Exception as exc:
        raise _handle_err(exc)


@app.delete("/api/experiments/{exp_id}")
def api_delete_experiment(exp_id: int):
    db.delete_experiment(exp_id)
    return {"ok": True}


@app.get("/api/tasks")
def api_list_tasks(scope: str = Query("week", pattern="^(today|week|all)$")):
    return db.list_tasks(scope=scope)


@app.post("/api/tasks")
async def api_create_task(request: Request):
    body = await request.json()
    try:
        return db.create_task(
            title=str(body.get("title") or ""),
            scheduled_date=body.get("scheduled_date") or db.today_iso(),
            start_time=str(body.get("start_time") or ""),
            duration_min=int(body.get("duration_min") or 60),
            project_slug=body.get("project_slug") or None,
            protocol_slug=str(body.get("protocol_slug") or ""),
            experiment_id=int(body["experiment_id"]) if body.get("experiment_id") else None,
            notes=str(body.get("notes") or ""),
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.patch("/api/tasks/{task_id}")
async def api_update_task(task_id: int, request: Request):
    body = await request.json()
    try:
        return db.update_task(task_id, body)
    except Exception as exc:
        raise _handle_err(exc)


@app.delete("/api/tasks/{task_id}")
def api_delete_task(task_id: int):
    db.delete_task(task_id)
    return {"ok": True}


@app.post("/api/dissection-records/parse")
async def api_parse_dissection_record(request: Request, filename: str = ""):
    ct = (request.headers.get("content-type") or "").lower()
    try:
        if "application/json" in ct:
            body = await request.json()
            fname = str(body.get("filename") or filename or "")
            raw = (
                base64.b64decode(str(body["data_b64"]))
                if body.get("data_b64")
                else str(body.get("csv_text") or "").encode("utf-8")
            )
        else:
            fname = filename or request.headers.get("x-filename", "")
            raw = await request.body()
        return sync.parse_dissection_record(data=raw, filename=fname)
    except Exception as exc:
        raise _handle_err(exc)


@app.post("/api/dissection-records/import")
async def api_import_dissection_record(request: Request):
    body = await request.json()
    try:
        fname = str(body.get("filename") or "")
        raw = (
            base64.b64decode(str(body["data_b64"]))
            if body.get("data_b64")
            else str(body.get("csv_text") or "").encode("utf-8")
        )
        return sync.import_dissection_record_task(
            data=raw,
            filename=fname,
            scheduled_date=body.get("scheduled_date") or db.today_iso(),
            start_time=str(body.get("start_time") or ""),
            duration_min=int(body.get("duration_min") or 180),
            title=str(body.get("title") or ""),
            project_slug=body.get("project_slug") if "project_slug" in body else None,
            protocol_slug=body.get("protocol_slug") if "protocol_slug" in body else None,
            notes=body.get("notes") if "notes" in body else None,
            deduct_dissection_queue=bool(body.get("deduct_dissection_queue", False)),
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/events")
def api_list_events():
    return db.list_events()


@app.post("/api/events")
async def api_create_event(request: Request):
    body = await request.json()
    try:
        sdate = body.get("start_date") or db.today_iso()
        return db.create_event(
            title=str(body.get("title") or ""),
            start_date=sdate,
            end_date=body.get("end_date") or sdate,
            start_time=str(body.get("start_time") or ""),
            end_time=str(body.get("end_time") or ""),
            category=str(body.get("category") or "event"),
            notes=str(body.get("notes") or ""),
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.patch("/api/events/{event_id}")
async def api_update_event(event_id: int, request: Request):
    body = await request.json()
    try:
        return db.update_event(event_id, body)
    except Exception as exc:
        raise _handle_err(exc)


@app.delete("/api/events/{event_id}")
def api_delete_event(event_id: int):
    db.delete_event(event_id)
    return {"ok": True}


@app.get("/api/sidebar-prefs")
def api_get_sidebar_prefs():
    return db.get_sidebar_prefs()


@app.put("/api/sidebar-prefs")
async def api_put_sidebar_prefs(request: Request):
    body = await request.json()
    try:
        return db.update_sidebar_prefs(
            scratchpad=body.get("scratchpad") if "scratchpad" in body else None,
            pinned_protocols=body.get("pinned_protocols") if "pinned_protocols" in body else None,
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/calendar.ics")
def api_full_calendar_ics():
    u = db.current_user()
    cname = f"Focal ({u['display_name']})" if u else "Focal"
    ics_text = build_ics(db.list_tasks(scope="all"), cal_name=cname, events=db.list_events())
    return PlainTextResponse(
        content=ics_text,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": 'inline; filename="focal_calendar.ics"'},
    )


@app.get("/api/experiments/{exp_id}/calendar.ics")
def api_experiment_ics(exp_id: int):
    exp = db.get_experiment(exp_id)
    if not exp:
        raise HTTPException(status_code=404, detail="Experiment not found")
    tasks = [
        {**t, "experiment_title": exp["title"], "experiment_batch": exp["batch_id"], "rolled_over": False, "effective_date": t["scheduled_date"]}
        for t in exp["tasks"]
    ]
    ics_text = build_ics(tasks, cal_name=f"Focal: {exp['title']}")
    return PlainTextResponse(
        content=ics_text,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="focal_experiment_{exp_id}.ics"'},
    )


@app.get("/api/tasks/{task_id}/calendar.ics")
def api_task_ics(task_id: int):
    task = db.get_task(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    ics_text = build_ics([task], cal_name=f"Focal: {task['title']}")
    return PlainTextResponse(
        content=ics_text,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="focal_task_{task_id}.ics"'},
    )


# --- Protocols & Bench Runs ---


@app.get("/api/protocols")
def api_list_protocols():
    return markdown_sop.list_protocols()


@app.get("/api/protocols/{slug}")
def api_get_protocol(slug: str):
    try:
        p = markdown_sop.get_protocol(slug)
    except Exception as exc:
        raise _handle_err(exc)
    if not p:
        raise HTTPException(status_code=404, detail=f"Protocol '{slug}' not found")
    return p


@app.get("/api/protocols/{slug}/raw")
def api_get_protocol_raw(slug: str):
    try:
        fpath = markdown_sop.get_protocol_file_path(slug)
    except Exception as exc:
        raise _handle_err(exc)
    if not fpath:
        raise HTTPException(status_code=404, detail=f"Protocol '{slug}' not found")
    media = "text/html; charset=utf-8" if fpath.suffix.lower() == ".html" else "text/plain; charset=utf-8"
    return PlainTextResponse(content=fpath.read_text(encoding="utf-8", errors="replace"), media_type=media)


@app.post("/api/protocols")
async def api_create_protocol(request: Request):
    body = await request.json()
    try:
        return markdown_sop.save_protocol(
            slug_or_title=str(body.get("slug") or body.get("title") or ""),
            content=str(body.get("content") or ""),
            is_new=True,
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.put("/api/protocols/{slug}")
async def api_update_protocol(slug: str, request: Request):
    body = await request.json()
    try:
        return markdown_sop.save_protocol(slug_or_title=slug, content=str(body.get("content") or ""), is_new=False)
    except Exception as exc:
        raise _handle_err(exc)


@app.delete("/api/protocols/{slug}")
def api_delete_protocol(slug: str):
    try:
        markdown_sop.delete_protocol(slug)
        db.cleanup_deleted_protocol(slug)
        return {"ok": True}
    except Exception as exc:
        raise _handle_err(exc)


@app.get("/api/runs")
def api_list_runs(protocol_slug: str | None = None, active_only: bool = False):
    return db.list_protocol_runs(protocol_slug=protocol_slug or None, active_only=active_only)


@app.get("/api/runs/{run_id}")
def api_get_run(run_id: int):
    r = db.get_protocol_run(run_id)
    if not r:
        raise HTTPException(status_code=404, detail="Run not found")
    return r


@app.post("/api/runs")
async def api_create_run(request: Request):
    body = await request.json()
    try:
        slug = str(body.get("protocol_slug") or "").strip()
        prot = markdown_sop.get_protocol(slug)
        if not prot:
            raise KeyError(f"Unknown protocol: {slug}")
        return db.create_protocol_run(
            protocol_slug=slug,
            protocol_title=prot["title"],
            sample_count=int(body.get("sample_count") or 8),
            overage_pct=float(body.get("overage_pct") if body.get("overage_pct") is not None else prot["default_overage_pct"]),
            project_slug=body.get("project_slug") or None,
            experiment_id=int(body["experiment_id"]) if body.get("experiment_id") else None,
            task_id=int(body["task_id"]) if body.get("task_id") else None,
            batch_id=str(body.get("batch_id") or ""),
        )
    except Exception as exc:
        raise _handle_err(exc)


@app.patch("/api/runs/{run_id}")
async def api_update_run(run_id: int, request: Request):
    body = await request.json()
    try:
        return db.update_protocol_run(run_id, body)
    except Exception as exc:
        raise _handle_err(exc)
