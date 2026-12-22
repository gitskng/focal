from __future__ import annotations

import argparse
import getpass
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

import uvicorn

from . import auth, cloud_sync, db, markdown_sop, sync


def _print_json(data: Any) -> None:
    print(json.dumps(data, indent=2, ensure_ascii=False))


def cmd_brief(args: argparse.Namespace) -> None:
    db.init_db()
    b = db.get_briefing()
    if args.json:
        _print_json(b)
        return
    print(f"=== Focal Briefing ({b['date']}) ===")
    if b.get("today_events"):
        print(f"\n[Blocked Dates Today] ({len(b['today_events'])})")
        for ev in b["today_events"]:
            span = ev["start_date"] if ev["start_date"] == ev["end_date"] else f"{ev['start_date']}..{ev['end_date']}"
            print(f"  * [{ev['category'].upper()}] {ev['title']} ({span})")
    print(f"\n[Today's Bench Agenda] ({len(b['today_tasks'])} items, {b['rolled_over_count']} rolled over)")
    if not b["today_tasks"]:
        print("  (Nothing scheduled for today)")
    for t in b["today_tasks"]:
        mark = "x" if t["status"] == "done" else ("~" if t["status"] == "in_progress" else " ")
        tstr = f" {t['start_time']}" if t["start_time"] else ""
        proj = f" [{t['project_slug']}]" if t["project_slug"] else ""
        roll = f" (rolled over from {t['scheduled_date']})" if t["rolled_over"] else ""
        print(f"  [{mark}] #{t['id']}{tstr}{proj} {t['title']}{roll}")

    rc = b.get("rnaseq_counts") or {}
    if rc.get("total"):
        print(
            f"\n[RNA-Seq Libraries] Total: {rc['total']} (LCM: {rc['lcm']} | BULK: {rc['bulk']}) — "
            f"Sequenced: {rc['sequenced']} | Prepped (Pending Pool): {rc['prepped']} | Hold: {rc['hold']} | In Analysis: {rc['in_analysis']}"
        )
    else:
        c = b["lcm_counts"]
        print(
            f"\n[RNA-Seq Queue] Queued: {c['queued']} | Redo: {c['redo']} | Need: {c['need']} | Have: {c['have']}"
        )
    for item in b["lcm_priority"][:10]:
        sub = f" ({item['subgroup']})" if item["subgroup"] else ""
        print(f"  - [{item['status'].upper()}] {item['project_slug']} :: {item['block_id']}{sub} -> {item['compartment']} ({item['assay']})")

    if b["active_runs"]:
        print(f"\n[Active Bench Runs] ({len(b['active_runs'])})")
        for r in b["active_runs"]:
            print(f"  - Run #{r['id']}: {r['protocol_title']} (N={r['sample_count']}, {len(r['checked_steps'])} steps checked)")

    if b["blockers"]:
        print(f"\n[Project Blockers] ({len(b['blockers'])})")
        for blk in b["blockers"]:
            print(f"  ! {blk['name']}: {blk['blocker']}")


def cmd_sync(args: argparse.Namespace) -> None:
    db.init_db()
    projs = sync.sync_workspace_projects()
    if args.json:
        _print_json(projs)
        return
    print(f"Synced {len(projs)} projects from {db.get_paths()['projects_dir']}:")
    for p in projs:
        state = "archived" if p["archived"] else "active"
        latest = p["changelog"][0]["date"] + " " + p["changelog"][0]["title"] if p["changelog"] else "no changelog"
        print(f"  - {p['slug']} ({state}) :: latest: {latest}")


def cmd_project(args: argparse.Namespace) -> None:
    db.init_db()
    if args.subcmd == "list":
        projs = db.list_projects(include_archived=args.all)
        if args.json:
            _print_json(projs)
            return
        for p in projs:
            f = p["funnel"]
            arch = " [ARCHIVED]" if p["archived"] else ""
            print(f"* {p['slug']}{arch} — Funnel: {f['cases']} cases -> {f['dissected']} dissected -> {f['qc_passed']} QC -> {f['sequenced']} seq -> {f['analyzed']} analyzed")
            if p["milestone"]:
                print(f"    Milestone: {p['milestone']}")
            if p["blocker"]:
                print(f"    BLOCKER:   {p['blocker']}")
            if p["next_action"]:
                print(f"    Next:      {p['next_action']}")
    elif args.subcmd == "set":
        proj = db.get_project(args.slug)
        if not proj:
            sys.exit(f"Error: project '{args.slug}' not found. Run 'focal sync' first.")
        fields: dict[str, Any] = {}
        if args.milestone is not None:
            fields["milestone"] = args.milestone
        if args.blocker is not None:
            fields["blocker"] = args.blocker
        if args.next_action is not None:
            fields["next_action"] = args.next_action
        if args.compartments is not None:
            fields["compartments"] = args.compartments
        if args.archive:
            fields["archived"] = True
        if args.unarchive:
            fields["archived"] = False

        overrides = dict(proj["funnel_overrides"])
        touched_ov = False
        for k in ("cases", "dissected", "qc_passed", "sequenced", "analyzed"):
            val = getattr(args, k, None)
            if val is not None:
                touched_ov = True
                if val < 0:
                    overrides.pop(k, None)
                else:
                    overrides[k] = val
        if touched_ov:
            fields["funnel_overrides"] = overrides
        updated = db.update_project(args.slug, fields)
        print(f"Updated project {updated['slug']}.")


def cmd_task(args: argparse.Namespace) -> None:
    db.init_db()
    if args.subcmd == "list":
        tasks = db.list_tasks(scope=args.scope)
        if args.json:
            _print_json(tasks)
            return
        for t in tasks:
            mark = "x" if t["status"] == "done" else ("~" if t["status"] == "in_progress" else " ")
            proj = f" [{t['project_slug']}]" if t["project_slug"] else ""
            tstr = f" {t['start_time']} ({t['duration_min']}m)" if t["start_time"] else ""
            roll = " [ROLLED OVER]" if t["rolled_over"] else ""
            print(f"[{mark}] #{t['id']} {t['scheduled_date']}{tstr}{proj} — {t['title']}{roll}")
    elif args.subcmd == "add":
        d = db.today_iso() if args.date in (None, "", "today") else args.date
        t = db.create_task(
            title=args.title,
            scheduled_date=d,
            start_time=args.time or "",
            duration_min=args.duration,
            project_slug=args.project,
            protocol_slug=args.protocol or "",
            notes=args.notes or "",
        )
        print(f"Created task #{t['id']} on {t['scheduled_date']}: {t['title']}")
    elif args.subcmd == "done":
        t = db.update_task(args.id, {"status": "done"})
        print(f"Marked task #{t['id']} done: {t['title']}")
    elif args.subcmd == "status":
        t = db.update_task(args.id, {"status": args.status})
        print(f"Task #{t['id']} status -> {t['status']}")


def cmd_event(args: argparse.Namespace) -> None:
    db.init_db()
    if args.subcmd == "list":
        evs = db.list_events()
        if args.json:
            _print_json(evs)
            return
        for ev in evs:
            span = ev["start_date"] if ev["start_date"] == ev["end_date"] else f"{ev['start_date']} -> {ev['end_date']}"
            note = f" :: {ev['notes']}" if ev["notes"] else ""
            print(f"#{ev['id']} [{ev['category']}] {span} — {ev['title']}{note}")
    elif args.subcmd == "add":
        s = db.today_iso() if args.start in (None, "", "today") else args.start
        e = s if args.end in (None, "") else (db.today_iso() if args.end == "today" else args.end)
        ev = db.create_event(
            title=args.title,
            start_date=s,
            end_date=e,
            category=args.category,
            notes=args.notes or "",
        )
        print(f"Blocked #{ev['id']} ({ev['start_date']} -> {ev['end_date']}): {ev['title']}")
    elif args.subcmd == "rm":
        db.delete_event(args.id)
        print(f"Removed blocked event #{args.id}.")


def cmd_exp(args: argparse.Namespace) -> None:
    db.init_db()
    if args.subcmd == "templates":
        for tpl in db.list_templates():
            print(f"#{tpl['id']} {tpl['name']} — {tpl['description']}")
            for s in tpl["steps"]:
                print(f"    Day +{s['day_offset']}: {s['title']} ({s['duration_min']}m)")
    elif args.subcmd == "stamp":
        exp = db.create_experiment(
            title=args.title,
            start_date=db.today_iso() if args.start in (None, "", "today") else args.start,
            project_slug=args.project,
            batch_id=args.batch or "",
            template_id=args.template_id,
            notes=args.notes or "",
        )
        print(f"Stamped experiment #{exp['id']} '{exp['title']}' ({len(exp['tasks'])} tasks starting {exp['start_date']})")


def cmd_lcm(args: argparse.Namespace) -> None:
    db.init_db()
    if args.subcmd == "list":
        m = db.get_lcm_matrix(
            project_slug=args.project,
            status_filter=args.status,
            batch_id=args.batch,
            search=args.search,
        )
        if args.json:
            _print_json(m)
            return
        print(f"Blocks: {len(m['blocks'])} | Summary: {m['summary']}")
        for b in m["blocks"]:
            sub = f" [{b['subgroup']}]" if b["subgroup"] else ""
            cells = ", ".join(f"{c}:{t['status']}" for c, t in sorted(b["targets"].items())) or "(no targets set)"
            print(f"  {b['project_slug']} :: {b['block_id']}{sub} -> {cells}")
    elif args.subcmd == "set":
        if args.subgroup or args.slide:
            db.upsert_lcm_block(
                project_slug=args.project,
                block_id=args.block_id,
                slide_id=args.slide or "",
                subgroup=args.subgroup or "",
            )
        fields: dict[str, Any] = {"status": args.status}
        for key, val in (
            ("assay", args.assay),
            ("slide_id", args.slide),
            ("cap_tube_id", args.cap),
            ("batch_id", args.batch),
            ("target_amount", args.target),
            ("collected_amount", args.collected),
            ("unit", args.unit),
            ("rin", args.rin),
            ("qubit", args.qubit),
            ("library_id", args.library),
            ("library_status", args.lib_status),
            ("notes", args.notes),
        ):
            if val is not None:
                fields[key] = val
        res = db.upsert_lcm_target(args.project, args.block_id, args.compartment, fields)
        if res is None:
            print(f"Cleared {args.project} :: {args.block_id} [{args.compartment.upper()}]")
        else:
            print(f"Updated {args.project} :: {args.block_id} [{res['compartment']}] -> {res['status']}")


def cmd_rnaseq(args: argparse.Namespace) -> None:
    db.init_db()
    if args.subcmd == "list":
        view = db.get_rnaseq_view(
            project_slug=args.project,
            lib_type=args.type,
            cohort=args.cohort,
            status_filter=args.status,
            compartment=args.compartment,
            batch_no=args.batch,
            search=args.search,
        )
        if args.json:
            _print_json(view)
            return
        sc = view["status_counts"]
        tc = view["type_counts"]
        print(
            f"Showing {view['total_matching']} libraries across {view['block_count']} blocks "
            f"(LCM: {tc['LCM']} | BULK: {tc['BULK']} | Sequenced: {sc['sequenced']} | Prepped: {sc['prepped']} | Hold: {sc['hold']})"
        )
        for lib in view["libraries"][: args.limit]:
            coh = f" [{lib['cohort']}]" if lib["cohort"] else ""
            pool = f" pool={lib['pooling_date']}" if lib["pooling_date"] else ""
            print(
                f"  {lib['project_slug']}{coh} :: {lib['block_id']} | {lib['lib_type']} | "
                f"{lib['compartment']:14s} | {lib['sample_id']:30s} | {lib['status']}{pool}"
            )
        if view["total_matching"] > args.limit:
            print(f"  ... ({view['total_matching'] - args.limit} more; pass --limit to show all)")
    elif args.subcmd == "import":
        fpath = Path(args.file).expanduser().resolve()
        if not fpath.is_file():
            sys.exit(f"Error: file not found: {fpath}")
        res = sync.import_rnaseq_data(
            data=fpath.read_bytes(),
            filename=fpath.name,
            default_project_slug=args.project or "",
            auto_create_projects=True,
        )
        if args.json:
            _print_json(res)
            return
        print(
            f"Imported {res['libraries_upserted']} libraries "
            f"(LCM: {res['lcm_count']}, BULK: {res['bulk_count']} | "
            f"Sequenced: {res['sequenced_count']}, Prepped: {res['prepped_count']}, Hold: {res['hold_count']} | "
            f"Skipped: {res['rows_skipped']}) across {', '.join(res['projects_touched'])}"
        )


def cmd_protocol(args: argparse.Namespace) -> None:
    if args.subcmd == "list":
        items = markdown_sop.list_protocols()
        if args.json:
            _print_json(items)
            return
        for p in items:
            print(f"  {p['slug']} — {p['title']} (v{p['version']}, {p['step_count']} steps, {p['calculator_count']} calculators)")
    elif args.subcmd == "rm":
        db.init_db()
        markdown_sop.delete_protocol(args.slug)
        db.cleanup_deleted_protocol(args.slug)
        print(f"Removed protocol '{args.slug}'.")


def cmd_serve(args: argparse.Namespace) -> None:
    uvicorn.run("app.main:app", host=args.host, port=args.port, reload=args.reload)


def cmd_install_service(args: argparse.Namespace) -> None:
    unit_dir = Path.home() / ".config" / "systemd" / "user"
    unit_dir.mkdir(parents=True, exist_ok=True)
    unit_path = unit_dir / "focal.service"
    bin_dir = Path.home() / ".local" / "bin"
    bin_dir.mkdir(parents=True, exist_ok=True)
    focal_script = db.APP_ROOT / "focal"
    symlink_path = bin_dir / "focal"

    if not symlink_path.exists() or symlink_path.is_symlink():
        symlink_path.unlink(missing_ok=True)
        symlink_path.symlink_to(focal_script)

    unit_content = f"""[Unit]
Description=Focal Lab PA Web Server
After=network.target

[Service]
Type=simple
WorkingDirectory={db.APP_ROOT}
EnvironmentFile=-%h/.config/focal.env
ExecStart="{db.APP_ROOT}/.venv/bin/uvicorn" app.main:app --host {args.host} --port {args.port}
Restart=on-failure
RestartSec=3

[Install]
WantedBy=default.target
"""
    unit_path.write_text(unit_content, encoding="utf-8")
    print(f"Wrote systemd user service: {unit_path}")
    print(f"Linked CLI binary:          {symlink_path} -> {focal_script}")
    if args.enable:
        subprocess.run(["systemctl", "--user", "daemon-reload"], check=True)
        subprocess.run(["systemctl", "--user", "enable", "--now", "focal.service"], check=True)
        print(f"Focal service enabled and running on http://{args.host}:{args.port}")
    else:
        print("To start & enable on login, run:")
        print("  systemctl --user daemon-reload && systemctl --user enable --now focal.service")


def cmd_user(args: argparse.Namespace) -> None:
    if args.subcmd == "list":
        users = auth.list_users()
        if not users:
            print("No user accounts exist yet. Open Focal in a browser or run 'focal user add <username> --admin'.")
            return
        for u in users:
            role = "admin" if u["is_admin"] else "member"
            pdir = u["projects_dir"] or str(db.default_projects_dir())
            print(f"  - {u['username']} ({role}) :: projects_dir={pdir}")
    elif args.subcmd == "add":
        pw = args.password or getpass.getpass(f"Password for {args.username}: ")
        is_first = auth.user_count() == 0
        if is_first:
            u = auth.register_initial_admin(args.username, pw, projects_dir=args.projects_dir or "")
        else:
            u = auth.create_user(args.username, pw, projects_dir=args.projects_dir or "", is_admin=args.admin)
        with db.user_scope(u):
            db.init_db()
            sync.sync_workspace_projects()
        print(f"Created account '{u['username']}' ({'admin' if u['is_admin'] else 'member'}).")
    elif args.subcmd == "passwd":
        pw = args.password or getpass.getpass(f"New password for {args.username}: ")
        auth.set_password(args.username, pw)
        print(f"Updated password for '{args.username}'.")


def cmd_update(_args: argparse.Namespace) -> None:
    subprocess.run(["git", "pull", "--ff-only", "origin", "main"], cwd=str(db.APP_ROOT), check=True)
    svc = subprocess.run(["systemctl", "--user", "is-active", "focal.service"], capture_output=True, text=True)
    if svc.stdout.strip() == "active":
        subprocess.run(["systemctl", "--user", "restart", "focal.service"], check=True)
        print("Updated Focal and restarted focal.service.")
    else:
        print("Updated Focal from origin/main.")


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="focal", description="Focal — Local-first Lab PA CLI")
    p.add_argument("--user", help="Account username to operate on (defaults to primary admin)")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_user = sub.add_parser("user", help="Manage Focal user accounts")
    user_sub = p_user.add_subparsers(dest="subcmd", required=True)
    user_sub.add_parser("list")
    p_ua = user_sub.add_parser("add")
    p_ua.add_argument("username")
    p_ua.add_argument("--password")
    p_ua.add_argument("--projects-dir")
    p_ua.add_argument("--admin", action="store_true")
    p_up = user_sub.add_parser("passwd")
    p_up.add_argument("username")
    p_up.add_argument("--password")
    p_user.set_defaults(func=cmd_user)

    p_upd = sub.add_parser("update", help="Pull latest updates from GitHub and reload focal.service")
    p_upd.set_defaults(func=cmd_update)

    p_brief = sub.add_parser("brief", help="Show today's agenda, RNA-Seq library summary, and project blockers")
    p_brief.add_argument("--json", action="store_true")
    p_brief.set_defaults(func=cmd_brief)

    p_sync = sub.add_parser("sync", help="Re-scan workspace project README.md and CHANGELOG.md files")
    p_sync.add_argument("--json", action="store_true")
    p_sync.set_defaults(func=cmd_sync)

    p_proj = sub.add_parser("project", help="Inspect or update tracked projects")
    proj_sub = p_proj.add_subparsers(dest="subcmd", required=True)
    p_pl = proj_sub.add_parser("list")
    p_pl.add_argument("--all", action="store_true", help="Include archived projects")
    p_pl.add_argument("--json", action="store_true")
    p_ps = proj_sub.add_parser("set")
    p_ps.add_argument("slug")
    p_ps.add_argument("--milestone")
    p_ps.add_argument("--blocker")
    p_ps.add_argument("--next", dest="next_action")
    p_ps.add_argument("--compartments", help="Comma-separated target compartments")
    p_ps.add_argument("--cases", type=int)
    p_ps.add_argument("--dissected", type=int)
    p_ps.add_argument("--qc", dest="qc_passed", type=int)
    p_ps.add_argument("--sequenced", type=int)
    p_ps.add_argument("--analyzed", type=int)
    p_ps.add_argument("--archive", action="store_true")
    p_ps.add_argument("--unarchive", action="store_true")
    p_proj.set_defaults(func=cmd_project)

    p_task = sub.add_parser("task", help="List, add, or complete bench tasks")
    task_sub = p_task.add_subparsers(dest="subcmd", required=True)
    p_tl = task_sub.add_parser("list")
    p_tl.add_argument("--scope", choices=["today", "week", "all"], default="today")
    p_tl.add_argument("--json", action="store_true")
    p_ta = task_sub.add_parser("add")
    p_ta.add_argument("title")
    p_ta.add_argument("--date", default="today")
    p_ta.add_argument("--time")
    p_ta.add_argument("--duration", type=int, default=60)
    p_ta.add_argument("--project")
    p_ta.add_argument("--protocol")
    p_ta.add_argument("--notes")
    p_td = task_sub.add_parser("done")
    p_td.add_argument("id", type=int)
    p_ts = task_sub.add_parser("status")
    p_ts.add_argument("id", type=int)
    p_ts.add_argument("status", choices=list(db.TASK_STATUSES))
    p_task.set_defaults(func=cmd_task)

    p_ev = sub.add_parser("event", help="List, add, or remove blocked-out dates and events")
    ev_sub = p_ev.add_subparsers(dest="subcmd", required=True)
    p_evl = ev_sub.add_parser("list")
    p_evl.add_argument("--json", action="store_true")
    p_eva = ev_sub.add_parser("add")
    p_eva.add_argument("title")
    p_eva.add_argument("--start", default="today")
    p_eva.add_argument("--end")
    p_eva.add_argument("--category", choices=list(db.EVENT_CATEGORIES), default="event")
    p_eva.add_argument("--notes")
    p_evr = ev_sub.add_parser("rm")
    p_evr.add_argument("id", type=int)
    p_ev.set_defaults(func=cmd_event)

    p_exp = sub.add_parser("exp", help="List templates or stamp a multi-day experiment")
    exp_sub = p_exp.add_subparsers(dest="subcmd", required=True)
    exp_sub.add_parser("templates")
    p_es = exp_sub.add_parser("stamp")
    p_es.add_argument("template_id", type=int)
    p_es.add_argument("--title", required=True)
    p_es.add_argument("--start", default="today")
    p_es.add_argument("--project")
    p_es.add_argument("--batch")
    p_es.add_argument("--notes")
    p_exp.set_defaults(func=cmd_exp)

    p_lcm = sub.add_parser("lcm", help="Query or update LCM blocks and compartment targets")
    lcm_sub = p_lcm.add_subparsers(dest="subcmd", required=True)
    p_ll = lcm_sub.add_parser("list")
    p_ll.add_argument("--project")
    p_ll.add_argument("--status")
    p_ll.add_argument("--batch")
    p_ll.add_argument("--search")
    p_ll.add_argument("--json", action="store_true")
    p_ls = lcm_sub.add_parser("set")
    p_ls.add_argument("project")
    p_ls.add_argument("block_id")
    p_ls.add_argument("compartment")
    p_ls.add_argument("--status", required=True)
    p_ls.add_argument("--slide")
    p_ls.add_argument("--subgroup")
    p_ls.add_argument("--assay")
    p_ls.add_argument("--cap")
    p_ls.add_argument("--batch")
    p_ls.add_argument("--target", type=float)
    p_ls.add_argument("--collected", type=float)
    p_ls.add_argument("--unit")
    p_ls.add_argument("--rin", type=float)
    p_ls.add_argument("--qubit", type=float)
    p_ls.add_argument("--library")
    p_ls.add_argument("--lib-status")
    p_ls.add_argument("--notes")
    p_lcm.set_defaults(func=cmd_lcm)

    p_rna = sub.add_parser("rnaseq", help="Query or import RNA-Seq libraries (LCM & BULK)")
    rna_sub = p_rna.add_subparsers(dest="subcmd", required=True)
    p_rl = rna_sub.add_parser("list")
    p_rl.add_argument("--type", choices=["LCM", "BULK", "ALL"])
    p_rl.add_argument("--project")
    p_rl.add_argument("--cohort")
    p_rl.add_argument("--status", choices=["sequenced", "prepped", "hold", "in_analysis"])
    p_rl.add_argument("--compartment")
    p_rl.add_argument("--batch")
    p_rl.add_argument("--search")
    p_rl.add_argument("--limit", type=int, default=60)
    p_rl.add_argument("--json", action="store_true")
    p_ri = rna_sub.add_parser("import")
    p_ri.add_argument("file", help="Path to .xlsx or .csv library prep summary")
    p_ri.add_argument("--project", help="Default project slug when file lacks a project column")
    p_ri.add_argument("--json", action="store_true")
    p_rna.set_defaults(func=cmd_rnaseq)

    p_prot = sub.add_parser("protocol", help="List or remove protocols")
    prot_sub = p_prot.add_subparsers(dest="subcmd", required=True)
    p_prl = prot_sub.add_parser("list")
    p_prl.add_argument("--json", action="store_true")
    p_prr = prot_sub.add_parser("rm")
    p_prr.add_argument("slug")
    p_prot.set_defaults(func=cmd_protocol)

    p_srv = sub.add_parser("serve", help="Run the Focal FastAPI web server")
    p_srv.add_argument("--host", default="0.0.0.0")
    p_srv.add_argument("--port", type=int, default=8765)
    p_srv.add_argument("--reload", action="store_true")
    p_srv.set_defaults(func=cmd_serve)

    p_svc = sub.add_parser("install-service", help="Create systemd user service and ~/.local/bin/focal symlink")
    p_svc.add_argument("--host", default="0.0.0.0")
    p_svc.add_argument("--port", type=int, default=8765)
    p_svc.add_argument("--enable", action="store_true", help="Enable and start focal.service immediately")
    p_svc.set_defaults(func=cmd_install_service)

    p_cld = sub.add_parser("cloud", help="Deploy or sync Off-VPN Cloudflare Cloud Lite mirror")
    cld_sub = p_cld.add_subparsers(dest="subcmd", required=True)
    p_cd = cld_sub.add_parser("deploy", help="Bundle and deploy Focal Cloud Lite Worker")
    p_cd.add_argument("--name", help="Cloudflare Worker name (default: focal-lite)")
    p_cs = cld_sub.add_parser("sync", help="Run one two-way sync cycle immediately")
    p_cs.add_argument("--force", action="store_true")
    p_cld.set_defaults(func=cmd_cloud)

    return p


def cmd_cloud(args: argparse.Namespace) -> None:
    if args.subcmd == "deploy":
        res = cloud_sync.deploy_cloud_worker(worker_name=args.name)
        print(f"Deployed Focal Cloud Lite -> {res['cloud_url']}")
        print(f"Initial sync: pushed users={res['initial_sync']['users_pushed']}")
    elif args.subcmd == "sync":
        res = cloud_sync.sync_once(force_push=args.force)
        print(f"Sync complete: ops_applied={res['ops_applied']}, users_pushed={res['users_pushed']}")


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.cmd in ("user", "serve", "install-service", "update", "cloud"):
        args.func(args)
        return

    target_user = auth.get_user_by_username(args.user) if args.user else auth.get_default_cli_user()
    if args.user and not target_user:
        sys.exit(f"Error: unknown account '{args.user}'.")
    with db.user_scope(target_user):
        args.func(args)


if __name__ == "__main__":
    main()
