from __future__ import annotations

import io
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import db, main, markdown_sop, sync


@pytest.fixture()
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    data_dir = tmp_path / "data"
    prot_dir = tmp_path / "protocols"
    proj_dir = tmp_path / "Projects"
    proj_dir.mkdir()

    # Synthetic workspace project including a restricted subfolder that must never be touched
    cohort = proj_dir / "Cohort_Alpha"
    cohort.mkdir()
    (cohort / "README.md").write_text(
        "# Cohort_Alpha - Archival LCM + RNA-seq\n\nTranscriptomes of tissue blocks with epithelium, stroma, and gland LCM.\n",
        encoding="utf-8",
    )
    (cohort / "CHANGELOG.md").write_text(
        "# Changelog\n\n## 2026-12-11 - Slide inventory updated\n\n- Re-ran 120 scans (< 5% missing).\n",
        encoding="utf-8",
    )
    restricted = cohort / "restricted"
    restricted.mkdir()
    (restricted / "Master.xlsx").write_text("DO_NOT_READ", encoding="utf-8")
    (proj_dir / "restricted").mkdir()

    monkeypatch.setenv("FOCAL_DATA_DIR", str(data_dir))
    monkeypatch.setenv("FOCAL_PROTOCOLS_DIR", str(prot_dir))
    monkeypatch.setenv("FOCAL_PROJECTS_DIR", str(proj_dir))

    prot_dir.mkdir(parents=True, exist_ok=True)
    sample_sop = Path(__file__).resolve().parent.parent / "protocols" / "_example_sop.md"
    (prot_dir / "_example_sop.md").write_text(sample_sop.read_text(encoding="utf-8"), encoding="utf-8")

    with TestClient(main.app) as client:
        yield client, proj_dir, tmp_path


def _setup_admin(client: TestClient, username: str = "alice", password: str = "secret123"):
    r = client.post("/api/auth/setup", json={"username": username, "password": password})
    assert r.status_code == 200
    return r.json()["user"]


def test_zero_leak_before_login_and_registration_lock(isolated_env):
    client, proj_dir, tmp_path = isolated_env

    # Unauthenticated status leaks zero project/user/host info
    st = client.get("/api/auth/status").json()
    assert st["authenticated"] is False
    assert st["setup_required"] is True
    assert "user" not in st

    # Protected endpoints return 401 before login
    assert client.get("/api/projects").status_code == 401
    assert client.get("/api/briefing").status_code == 401
    assert client.get("/api/protocols").status_code == 401
    assert client.get("/api/calendar.ics").status_code == 401

    # First account succeeds and locks public registration
    admin = _setup_admin(client, "alice", "secret123")
    assert admin["is_admin"] is True

    # Second public setup attempt is blocked (403)
    r_locked = client.post("/api/auth/setup", json={"username": "intruder", "password": "password99"})
    assert r_locked.status_code == 403

    # Admin can add a second isolated account with its own empty projects folder
    bob_proj = tmp_path / "BobProjects"
    bob_proj.mkdir()
    r_bob = client.post(
        "/api/account/users",
        json={"username": "bob", "password": "bobpassword", "projects_dir": str(bob_proj)},
    )
    assert r_bob.status_code == 200

    # Alice sees Cohort_Alpha and creates a task
    alice_projs = client.get("/api/projects").json()
    assert [p["slug"] for p in alice_projs] == ["Cohort_Alpha"]
    client.post("/api/tasks", json={"title": "Alice private bench step"})

    # Sign out Alice -> log in as Bob -> Bob sees zero of Alice's projects or tasks
    client.post("/api/auth/logout")
    assert client.get("/api/projects").status_code == 401

    r_login_bob = client.post("/api/auth/login", json={"username": "bob", "password": "bobpassword"})
    assert r_login_bob.status_code == 200
    assert client.get("/api/projects").json() == []
    assert client.get("/api/tasks?scope=all").json() == []

    # Restricted path guard remains active
    with pytest.raises(PermissionError):
        sync._assert_not_restricted(proj_dir / "Cohort_Alpha" / "restricted" / "Master.xlsx")


def test_lcm_csv_import_export_and_funnel(isolated_env):
    client, _, _ = isolated_env
    _setup_admin(client)

    lib_csv = (
        "library_id,block_id,type,origin,fastq_status\n"
        "LIB_0101_EPITHELIAL,BLK_0101,LCM,Batch_01,ok\n"
        "LIB_0101_IMMUNE,BLK_0101,LCM,Batch_01,ok\n"
        "LIB_0101_BULK,BLK_0101,BULK,Batch_01,ok\n"
    )
    r = client.post(
        "/api/lcm/csv-import",
        json={
            "project_slug": "Cohort_Alpha",
            "csv_text": lib_csv,
            "mapping": {
                "mode": "targets",
                "block_col": "block_id",
                "library_col": "library_id",
                "type_filter_col": "type",
                "type_filter_val": "LCM",
                "status_col": "fastq_status",
                "batch_col": "origin",
            },
        },
    )
    assert r.status_code == 200
    assert r.json() == {"blocks_processed": 2, "targets_upserted": 2, "rows_skipped": 1}

    he_csv = "block_id,grp,grade,has_lcm\nBLK_0102,Ctrl,,FALSE\n"
    r2 = client.post(
        "/api/lcm/csv-import",
        json={
            "project_slug": "Cohort_Alpha",
            "csv_text": he_csv,
            "mapping": {
                "mode": "blocks",
                "block_col": "block_id",
                "subgroup_cols": ["grp", "grade"],
                "init_compartments": ["EPITHELIAL", "STROMA"],
                "has_lcm_col": "has_lcm",
                "have_status": "dissected",
                "need_status": "queued",
            },
        },
    )
    assert r2.status_code == 200
    assert r2.json()["targets_upserted"] == 2

    proj = client.get("/api/projects").json()[0]
    assert proj["funnel"]["cases"] == 2
    assert proj["funnel"]["sequenced"] == 1
    assert proj["funnel"]["queued_targets"] == 2

    csv_out = client.get("/api/lcm/export.csv?project_slug=Cohort_Alpha").text
    assert "BLK_0101" in csv_out
    assert "LIB_0101_EPITHELIAL" in csv_out


def test_experiments_rollover_and_private_ics_token(isolated_env):
    client, _, _ = isolated_env
    admin = _setup_admin(client)
    tpls = client.get("/api/templates").json()
    assert len(tpls) >= 1

    today = db.today_iso()
    exp = client.post(
        "/api/experiments",
        json={
            "template_id": tpls[0]["id"],
            "title": "Batch B09 LCM",
            "start_date": today,
            "project_slug": "Cohort_Alpha",
            "batch_id": "B09",
        },
    ).json()
    assert len(exp["tasks"]) == len(tpls[0]["steps"])

    shifted = client.post(f"/api/experiments/{exp['id']}/shift", json={"delta_days": 1}).json()
    assert shifted["tasks"][0]["scheduled_date"] > today

    past_task = client.post(
        "/api/tasks",
        json={"title": "Section PEN slide", "scheduled_date": "2025-01-05", "project_slug": "Cohort_Alpha"},
    ).json()
    assert past_task["rolled_over"] is True
    assert client.get("/api/briefing").json()["rolled_over_count"] >= 1

    # Private .ics token works without browser session cookie
    ics_tok = admin["ics_token"]
    client.cookies.clear()
    assert client.get("/api/calendar.ics").status_code == 401
    ics_resp = client.get(f"/api/calendar.ics?token={ics_tok}")
    assert ics_resp.status_code == 200
    assert "Batch B09 LCM" in ics_resp.text


def test_protocol_parser_bench_run_and_update_status(isolated_env):
    client, _, _ = isolated_env
    _setup_admin(client)
    sop = client.get("/api/protocols/_example_sop").json()
    assert sop["step_count"] >= 10
    assert sop["calculator_count"] == 1
    assert sop["default_overage_pct"] == 15.0

    with pytest.raises(ValueError):
        markdown_sop.get_protocol("../secret")

    task = client.post("/api/tasks", json={"title": "Run LCM Lysis", "protocol_slug": "_example_sop"}).json()
    run = client.post("/api/runs", json={"protocol_slug": "_example_sop", "task_id": task["id"], "sample_count": 12}).json()
    patched = client.patch(
        f"/api/runs/{run['id']}",
        json={"checked_steps": ["step-1", "step-2"], "deviation_notes": "Lot #99", "status": "completed"},
    ).json()
    assert patched["status"] == "completed"

    tasks_today = client.get("/api/tasks?scope=today").json()
    assert next(t for t in tasks_today if t["id"] == task["id"])["status"] == "done"

    upd = client.get("/api/system/update-status").json()
    assert "app_version" in upd
    assert "shell_version" in upd


def test_pwa_mac_and_windows_applet_endpoints(isolated_env):
    client, _, _ = isolated_env
    assert client.get("/static/manifest.json").status_code == 200
    assert client.get("/static/apple-touch-icon.png").status_code == 200
    sh = client.get("/mac-install.sh")
    assert sh.status_code == 200
    assert "mac-applet.tar.gz" in sh.text
    assert len(client.get("/mac-applet.tar.gz").content) > 1000

    ps1 = client.get("/win-install.ps1")
    assert ps1.status_code == 200
    assert "win-applet.zip" in ps1.text

    wzip = client.get("/win-applet.zip")
    assert wzip.status_code == 200
    with zipfile.ZipFile(io.BytesIO(wzip.content)) as zf:
        assert {"Focal.cs", "Focal.manifest", "focal.ico", "build.ps1"} <= set(zf.namelist())
        cs_src = zf.read("Focal.cs").decode("utf-8")
        assert '$"' not in cs_src
        assert not re.search(r"\?\.", cs_src)
