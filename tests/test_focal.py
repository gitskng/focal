from __future__ import annotations

import base64
import io
import re
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import auth, cloud_sync, db, main, markdown_sop, sync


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
        "# Cohort_Alpha - Archival LCM + RNA-seq\n\nTranscriptomes of tissue blocks with epithelium, stroma, and gland LCM. External validation in GSE36059 (ignoring barcode TCGA-DX-A1K2).\n",
        encoding="utf-8",
    )
    (cohort / "CHANGELOG.md").write_text(
        "# Changelog\n\n## 2026-12-11 - Slide inventory updated\n\n- Re-ran 120 scans (< 5% missing).\n",
        encoding="utf-8",
    )
    rep_dir = cohort / "2_bioinformatics" / "report"
    rep_dir.mkdir(parents=True)
    (rep_dir / "cohort_analysis.html").write_text(
        "<html><head><title>Cohort Alpha Analysis</title></head><body><h1>Main Results</h1></body></html>",
        encoding="utf-8",
    )
    inp_dir = cohort / "2_bioinformatics" / "input"
    inp_dir.mkdir(parents=True)
    (inp_dir / "sample_meta.csv").write_text(
        "library_id,patient_id,block_id,group\n"
        "L1,PT01,SP99-12345,Case\n"
        "L2,PT02,SP99-67890,Control\n",
        encoding="utf-8",
    )
    restricted = cohort / "restricted"
    restricted.mkdir()
    (restricted / "Master.xlsx").write_text("DO_NOT_READ", encoding="utf-8")
    (proj_dir / "restricted").mkdir()

    monkeypatch.setenv("FOCAL_DISABLE_CLOUD_SYNC", "1")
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
    assert client.get("/api/events").status_code == 401
    assert client.get("/api/calendar.ics").status_code == 401
    assert client.get("/api/rnaseq").status_code == 401
    assert client.get("/api/rnaseq/export.csv").status_code == 401
    assert client.get("/api/projects/Cohort_Alpha/rnaseq-summary").status_code == 401
    assert client.get("/api/projects/Cohort_Alpha/histo").status_code == 401
    assert client.put("/api/rnaseq/blocks", json={"project_slug": "Cohort_Alpha", "block_id": "B1"}).status_code == 401
    assert client.get("/api/projects/Cohort_Alpha/rnaseq-blocks.csv").status_code == 401
    assert client.get("/api/sidebar-prefs").status_code == 401
    assert client.put("/api/sidebar-prefs", json={"scratchpad": "x"}).status_code == 401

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

    # Alice sees Cohort_Alpha, its discovered HTML report, last_updated, and redacted input summary
    alice_projs = client.get("/api/projects").json()
    assert [p["slug"] for p in alice_projs] == ["Cohort_Alpha"]
    p0 = alice_projs[0]
    assert p0["last_updated"] >= "2026-12-11"
    assert len(p0["reports"]) == 1
    assert p0["reports"][0]["title"] == "Cohort Alpha Analysis"
    # External cohort metadata includes paper, composition, and technique (and ignores TCGA-DX barcode prefix)
    ext_list = p0["inputs"]["external_cohorts"]
    assert [e["accession"] for e in ext_list] == ["GSE36059"]
    assert "Halloran" in ext_list[0]["paper"] or "Sellares" in ext_list[0]["paper"]
    assert "411" in ext_list[0]["composition"]
    assert "Microarray" in ext_list[0]["technique"]

    # Non-destructive report rename, remove (hide), sync persistence, and restore (disk file untouched)
    rep_rel = "2_bioinformatics/report/cohort_analysis.html"
    p_ren = client.patch(
        "/api/projects/Cohort_Alpha/reports",
        json={"action": "rename", "rel_path": rep_rel, "title": "Primary Cohort Report"},
    ).json()
    assert p_ren["reports"][0]["title"] == "Primary Cohort Report"
    p_rem = client.patch(
        "/api/projects/Cohort_Alpha/reports",
        json={"action": "remove", "rel_path": rep_rel},
    ).json()
    assert p_rem["reports"] == []
    assert len(p_rem["hidden_reports"]) == 1
    assert (proj_dir / "Cohort_Alpha" / rep_rel).is_file()
    # Preferences survive Sync Workspace
    synced = client.post("/api/projects/sync").json()[0]
    assert synced["reports"] == []
    assert synced["hidden_reports"][0]["title"] == "Primary Cohort Report"
    p_res = client.patch(
        "/api/projects/Cohort_Alpha/reports",
        json={"action": "restore", "rel_path": rep_rel},
    ).json()
    assert len(p_res["reports"]) == 1
    assert p_res["reports"][0]["title"] == "Primary Cohort Report"

    rep_html = client.get("/api/projects/Cohort_Alpha/files/2_bioinformatics/report/cohort_analysis.html")
    assert rep_html.status_code == 200
    assert "Main Results" in rep_html.text
    # Restricted file access via report route is blocked
    assert client.get("/api/projects/Cohort_Alpha/files/restricted/Master.xlsx").status_code == 403
    # Surgical pathology block column (e.g. SP99-*) is stripped from input table column summary
    tbl = p0["inputs"]["tables"][0]
    assert tbl["rows"] == 2
    assert tbl["unique_cases"] == 2
    assert "block_id" not in tbl["columns"]
    client.post("/api/tasks", json={"title": "Alice private bench step"})
    client.post("/api/events", json={"title": "Alice private leave", "start_date": "2026-12-24", "end_date": "2026-12-26"})

    # Sign out Alice -> log in as Bob -> Bob sees zero of Alice's projects, tasks, or blocked events
    client.post("/api/auth/logout")
    assert client.get("/api/projects").status_code == 401

    r_login_bob = client.post("/api/auth/login", json={"username": "bob", "password": "bobpassword"})
    assert r_login_bob.status_code == 200
    assert client.get("/api/projects").json() == []
    assert client.get("/api/tasks?scope=all").json() == []
    assert client.get("/api/events").json() == []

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

    # Blocked date range validation, briefing surface, update, and .ics export
    bad_ev = client.post("/api/events", json={"title": "Invalid Range", "start_date": "2026-12-25", "end_date": "2026-12-20"})
    assert bad_ev.status_code == 400
    ev = client.post(
        "/api/events",
        json={"title": "Symposium Trip", "start_date": today, "end_date": today, "category": "conference"},
    ).json()
    assert client.get("/api/briefing").json()["today_events"][0]["title"] == "Symposium Trip"
    ev_upd = client.patch(f"/api/events/{ev['id']}", json={"notes": "Booth 12"}).json()
    assert ev_upd["notes"] == "Booth 12"

    # Private .ics token works without browser session cookie and includes blocked dates
    ics_tok = admin["ics_token"]
    client.cookies.clear()
    assert client.get("/api/calendar.ics").status_code == 401
    ics_resp = client.get(f"/api/calendar.ics?token={ics_tok}")
    assert ics_resp.status_code == 200
    assert "Batch B09 LCM" in ics_resp.text
    assert "Blocked: Symposium Trip" in ics_resp.text


def test_protocol_parser_bench_run_and_update_status(isolated_env):
    client, _, _ = isolated_env
    _setup_admin(client)
    # Verify PCR cycle calculator block & HTML SOP with spaces in filename
    pdir = db.get_paths()["protocols_dir"] / "users" / "alice"
    (pdir / "Smart Protocol Abridged.html").write_text(
        "<title>Smart Protocol</title><strong>Smart Protocol (abridged)</strong><form><input type='checkbox'></form>",
        encoding="utf-8",
    )
    client.post(
        "/api/protocols",
        json={"slug": "pcr_sop", "content": "# PCR SOP\n\n<!-- calculator: pcr_cycles -->\n\n- [ ] Run PCR (6 min).\n"},
    )
    all_sops = client.get("/api/protocols").json()
    html_sop = next(x for x in all_sops if x["format"] == "html")
    assert html_sop["title"] == "Smart Protocol (abridged)"
    assert "Smart Protocol" in client.get(f"/api/protocols/{html_sop['slug']}/raw").text
    pcr_parsed = client.get("/api/protocols/pcr_sop").json()
    assert any(b["type"] == "pcr_calculator" for b in pcr_parsed["blocks"])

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

    # Sidebar scratchpad + pinned SOPs persist across devices and auto-prune on SOP removal
    sp = client.put(
        "/api/sidebar-prefs",
        json={"scratchpad": "Order TRIzol; Box #14", "pinned_protocols": ["pcr_sop", "_example_sop"]},
    ).json()
    assert sp["scratchpad"] == "Order TRIzol; Box #14"
    assert sp["pinned_protocols"] == ["pcr_sop", "_example_sop"]
    assert sp["pins_customized"] is True
    assert client.get("/api/briefing").json()["sidebar_prefs"]["scratchpad"] == "Order TRIzol; Box #14"

    # Removing HTML (with spaces), custom Markdown, and starter _example_sop protocols permanently deletes them
    active_run = client.post("/api/runs", json={"protocol_slug": "pcr_sop", "sample_count": 4}).json()
    assert active_run["status"] == "active"
    assert client.delete(f"/api/protocols/{html_sop['slug']}").status_code == 200
    assert client.delete("/api/protocols/pcr_sop").status_code == 200
    assert client.get("/api/sidebar-prefs").json()["pinned_protocols"] == ["_example_sop"]
    assert client.delete("/api/protocols/_example_sop").status_code == 200
    assert client.delete("/api/protocols/_example_sop").status_code == 404
    assert client.get("/api/protocols").json() == []
    assert client.get("/api/runs?active_only=true").json() == []
    assert client.get("/api/tasks?scope=today").json()[0]["protocol_slug"] == ""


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


def _build_minimal_xlsx(rows: list[list[tuple[str, str]]]) -> bytes:
    """Build a minimal valid OpenXML .xlsx in memory. Each cell is (kind, value) where kind is 'str', 'num', or 'date_serial'."""
    shared: list[str] = []
    s_index: dict[str, int] = {}

    def _sid(s: str) -> int:
        if s not in s_index:
            s_index[s] = len(shared)
            shared.append(s)
        return s_index[s]

    def _col_let(idx: int) -> str:
        out = ""
        n = idx + 1
        while n > 0:
            n, rem = divmod(n - 1, 26)
            out = chr(65 + rem) + out
        return out

    sheet_rows_xml = []
    for r_i, row in enumerate(rows, start=1):
        cells_xml = []
        for c_i, (kind, val) in enumerate(row):
            ref = f"{_col_let(c_i)}{r_i}"
            if val == "":
                continue
            if kind == "str":
                cells_xml.append(f'<c r="{ref}" t="s"><v>{_sid(val)}</v></c>')
            elif kind == "date_serial":
                cells_xml.append(f'<c r="{ref}" s="1"><v>{val}</v></c>')
            else:
                cells_xml.append(f'<c r="{ref}"><v>{val}</v></c>')
        sheet_rows_xml.append(f'<row r="{r_i}">{"".join(cells_xml)}</row>')

    shared_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        + "".join(f"<si><t>{s}</t></si>" for s in shared)
        + "</sst>"
    )
    styles_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        '<cellXfs count="2">'
        '<xf numFmtId="0" fontId="0" fillId="0" borderId="0"/>'
        '<xf numFmtId="14" fontId="0" fillId="0" borderId="0" applyNumberFormat="1"/>'
        "</cellXfs></styleSheet>"
    )
    sheet_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
        f'<sheetData>{"".join(sheet_rows_xml)}</sheetData></worksheet>'
    )

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("xl/sharedStrings.xml", shared_xml)
        zf.writestr("xl/styles.xml", styles_xml)
        zf.writestr("xl/worksheets/sheet1.xml", sheet_xml)
    return buf.getvalue()


def test_rnaseq_xlsx_import_hierarchy_ordering_and_crud(isolated_env, monkeypatch, tmp_path):
    client, proj_dir, _ = isolated_env
    admin = _setup_admin(client)

    # Simulated external alignment run output (alignment_meta.csv + gene_counts.csv)
    align_out = tmp_path / "pool_out" / "2026-12-19" / "NP"
    align_out.mkdir(parents=True)
    (align_out / "20261221_gene_counts.csv").write_text(",260531_CPB001_CT1\nACTB,1200\n", encoding="utf-8")
    (align_out / "20261221_alignment_meta.csv").write_text(
        ',total,uniquely aligned,transcript_counts,mappability\n260531_CPB001_CT1,9019383,5814905,27331,64.47\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("FOCAL_ALIGNMENT_DIRS", str(tmp_path / "pool_out"))

    # Create Nasal_Polyp + Inverted_Papilloma projects with Deidentified_NP_Clinical Info.xlsx
    np_clin_dir = proj_dir / "Nasal_Polyp" / "2_bioinformatics" / "input" / "clinical"
    np_clin_dir.mkdir(parents=True)
    (proj_dir / "Inverted_Papilloma").mkdir()
    clin_xlsx = _build_minimal_xlsx(
        [
            [("str", "sample_id"), ("str", "group")],
            [("str", "BLK_2"), ("str", "AP")],
            [("str", "BLK_10"), ("str", "IP")],
            [("str", "BLK_99"), ("str", "NP")],
        ]
    )
    (np_clin_dir / "Deidentified_NP_Clinical Info.xlsx").write_bytes(clin_xlsx)
    # Confirmed Histology Finding.xlsx overrides Deidentified_NP_Clinical Info.xlsx discrepancies
    histo_xlsx = _build_minimal_xlsx(
        [
            [("str", "Decoded ID"), ("str", "NP/IP/AP")],
            [("str", "BLK_10"), ("str", "NP")],
            [("str", "BLK_99"), ("str", "IP")],
        ]
    )
    (np_clin_dir / "Histology Finding.xlsx").write_bytes(histo_xlsx)
    client.post("/api/projects/sync")

    headers = [
        ("str", h)
        for h in (
            "date",
            "STT",
            "project",
            "sample_ID",
            "input_type",
            "batch_no",
            "sample_block",
            "dissection_index",
            "qPCR_conc_nM",
            "Pooling#",
        )
    ]
    # 45900 = 2025-08-31 in Excel 1900 date system (1899-12-30 + 45900 days)
    xlsx_bytes = _build_minimal_xlsx(
        [
            headers,
            [("date_serial", "45900"), ("num", "250010"), ("str", "TONSIL"), ("str", "250010_01_10A_EPI"), ("str", "FFPE_tissue_block_sections"), ("num", "90"), ("str", "01_10A"), ("str", "EPI"), ("num", "42.5"), ("date_serial", "45905")],
            [("date_serial", "45900"), ("num", "250002"), ("str", "TONSIL"), ("str", "250002_01_02A_CRYPT"), ("str", "FFPE_tissue_block_sections"), ("num", "90"), ("str", "01_02A"), ("str", "CRYPT"), ("str", "RETRY"), ("str", "")],
            [("date_serial", "45900"), ("num", "250020"), ("str", "HNSCCUP"), ("str", "250020_STF001_A2_TUM"), ("str", "FFPE_tissue_block_sections"), ("num", "91"), ("str", "STF001_A2"), ("str", "TUM"), ("num", "12.1"), ("str", "NA")],
            [("date_serial", "45900"), ("num", "250030"), ("str", "NP"), ("str", "250030_BLK10"), ("str", "pre_isolated_RNA"), ("str", ""), ("str", "BLK_10"), ("str", "NA"), ("str", "NA"), ("str", "2025-09-10")],
            [("date_serial", "45900"), ("num", "250034"), ("str", "NP"), ("str", "250034_BLK10_IMM"), ("str", "FFPE_tissue_block_sections"), ("num", "92"), ("str", "BLK_10"), ("str", "IMMUNE"), ("num", "19.5"), ("str", "2025-09-10")],
            [("date_serial", "45900"), ("num", "250031"), ("str", "NP"), ("str", "250031_BLK2"), ("str", "pre_isolated_RNA"), ("str", ""), ("str", "BLK_2"), ("str", "NA"), ("str", "NA"), ("str", "")],
            # Prospective CPB cohort block must be retained under Nasal_Polyp as Prospective (and CPB015-2 duplicate dropped)
            [("date_serial", "45900"), ("num", "260531"), ("str", "NP"), ("str", "260531_CPB001_CT1"), ("str", "pre_isolated_RNA"), ("str", ""), ("str", "CPB001"), ("str", "NA"), ("num", "15.0"), ("str", "2026-10-01")],
            [("date_serial", "45900"), ("num", "260827"), ("str", "NP"), ("str", "260827_CPB015-2_EPI"), ("str", "FFPE_tissue_block_sections"), ("num", "99"), ("str", "CPB015-2"), ("str", "EPITHELIAL"), ("str", ""), ("str", "")],
            # Legacy *NP suffix block must be removed from Nasal_Polyp
            [("date_serial", "45900"), ("num", "250032"), ("str", "NP"), ("str", "250032_224NP"), ("str", "pre_isolated_RNA"), ("str", ""), ("str", "224NP"), ("str", "NA"), ("str", "NA"), ("str", "")],
            # Misattributed IP block in NP must be re-attributed to Inverted_Papilloma
            [("date_serial", "45900"), ("num", "250033"), ("str", "NP"), ("str", "250033_BLK99"), ("str", "pre_isolated_RNA"), ("str", ""), ("str", "BLK_99"), ("str", "NA"), ("str", "NA"), ("str", "2025-09-10")],
            # Surgical pathology number must be skipped by SURGICAL_BLOCK_RE
            [("date_serial", "45900"), ("num", "259999"), ("str", "NP"), ("str", "259999_RAW"), ("str", "pre_isolated_RNA"), ("str", ""), ("str", "SP99-12345"), ("str", "NA"), ("str", "NA"), ("str", "")],
        ]
    )

    imp = client.post(
        "/api/rnaseq/import?filename=raw_library_prep_summary.xlsx",
        content=xlsx_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert imp.status_code == 200
    res = imp.json()
    assert res["rows_skipped"] == 1

    # Level 1 & 2: LCM -> Unknown_Primary has both HNSCCUP and TONSIL cohorts, naturally ordered by block_id
    up_view = client.get("/api/rnaseq?lib_type=LCM&project_slug=Unknown_Primary").json()
    assert up_view["type_counts"] == {"LCM": 4, "BULK": 4, "ALL": 8}
    assert [lib["block_id"] for lib in up_view["libraries"]] == ["01_02A", "01_10A", "STF001_A2"]
    assert {c["cohort"]: c["count"] for c in up_view["cohort_counts"]} == {"TONSIL": 2, "HNSCCUP": 1}
    # Non-numeric qPCR string 'RETRY' was preserved safely in notes
    crypt_lib = up_view["libraries"][0]
    assert crypt_lib["status"] == "prepped"
    assert "qPCR: RETRY" in crypt_lib["notes"]

    # Cohort filter isolates TONSIL; unsequenced filter collapses prepped + hold
    tonsil_only = client.get("/api/rnaseq?lib_type=LCM&project_slug=Unknown_Primary&cohort=TONSIL").json()
    assert tonsil_only["total_matching"] == 2
    unseq_only = client.get("/api/rnaseq?project_slug=Unknown_Primary&status_filter=unsequenced").json()
    assert unseq_only["status_counts"]["all"] == 3
    assert unseq_only["status_counts"]["sequenced"] == 1
    assert unseq_only["status_counts"]["unsequenced"] == 2
    assert unseq_only["total_matching"] == 2

    # Natural block_id sort + NP/AP/Prospective filtering + IMMUNE->STROMAL mapping
    np_bulk = client.get("/api/rnaseq?lib_type=BULK&project_slug=Nasal_Polyp").json()
    assert [lib["block_id"] for lib in np_bulk["libraries"]] == ["BLK_2", "BLK_10", "CPB001"]
    assert [lib["cohort"] for lib in np_bulk["libraries"]] == ["AP", "NP", "Prospective"]
    assert np_bulk["libraries"][0]["compartment"] == "BULK"
    np_sum = client.get("/api/projects/Nasal_Polyp/rnaseq-summary").json()
    assert np_sum["compartment_columns"] == ["STROMAL", "EPITHELIAL", "SEROMUCOGLAND", "BULK"]
    assert [(p["block_id"], p["cohort"]) for p in np_sum["patients"]] == [
        ("BLK_2", "AP"),
        ("BLK_10", "NP"),
        ("CPB001", "Prospective"),
    ]
    assert np_sum["patients"][1]["compartment_map"]["STROMAL"]["prepared"] == 1
    assert np_sum["patients"][1]["compartment_map"]["BULK"]["prepared"] == 1
    assert np_sum["patients"][2]["compartment_map"]["BULK"]["in_analysis"] == 1
    assert np_sum["patients"][2]["libraries"][0]["sequenced_reads"] == 9019383
    assert np_sum["patients"][2]["libraries"][0]["mapped_reads"] == 5814905
    assert np_sum["patients"][2]["libraries"][0]["transcripts_detected"] == 27331
    ip_bulk = client.get("/api/rnaseq?lib_type=BULK&project_slug=Inverted_Papilloma").json()
    assert [lib["block_id"] for lib in ip_bulk["libraries"]] == ["BLK_99"]

    # CRUD: create, patch status -> sequenced, and delete a library
    created = client.post(
        "/api/rnaseq/libraries",
        json={
            "project_slug": "Cohort_Alpha",
            "sample_id": "260900_BLK2_IMMUNE",
            "lib_type": "LCM",
            "block_id": "BLK_02",
            "compartment": "IMMUNE",
            "status": "prepped",
        },
    )
    assert created.status_code == 200
    lib_id = created.json()["id"]
    patched = client.patch(
        f"/api/rnaseq/libraries/{lib_id}",
        json={"status": "sequenced", "pooling_date": "2026-12-20", "sequenced_reads": 9200000},
    )
    assert patched.status_code == 200
    assert patched.json()["status"] == "sequenced"
    assert patched.json()["sequenced_reads"] == 9200000

    # Briefing and CSV export (including token-authenticated download for desktop wrappers)
    brief = client.get("/api/briefing").json()
    assert brief["rnaseq_counts"]["total"] == 9
    ics_tok = admin["ics_token"]
    client.cookies.clear()
    csv_resp = client.get(f"/api/rnaseq/export.csv?project_slug=Unknown_Primary&token={ics_tok}")
    assert csv_resp.status_code == 200
    assert "250010_01_10A_EPI" in csv_resp.text

    # Re-login and delete test library
    client.post("/api/auth/login", json={"username": "alice", "password": "secret123"})
    assert client.delete(f"/api/rnaseq/libraries/{lib_id}").status_code == 200

    # Mark 250010_01_10A_EPI as in_analysis=True and verify per-project RNA-Seq summary + block checklist & remark
    epi_lib_id = up_view["libraries"][1]["id"]
    assert client.patch(f"/api/rnaseq/libraries/{epi_lib_id}", json={"in_analysis": True}).status_code == 200

    # Toggle dissection_complete checkbox and remark independently on block 01_10A
    r_chk = client.put(
        "/api/rnaseq/blocks",
        json={"project_slug": "Unknown_Primary", "block_id": "01_10A", "dissection_complete": True},
    )
    assert r_chk.status_code == 200
    assert r_chk.json()["dissection_complete"] is True
    r_rem = client.put(
        "/api/rnaseq/blocks",
        json={"project_slug": "Unknown_Primary", "block_id": "01_10A", "remark": "EPI usable; STROMA not required"},
    )
    assert r_rem.status_code == 200
    assert r_rem.json()["dissection_complete"] is True
    assert r_rem.json()["remark"] == "EPI usable; STROMA not required"

    # Re-importing the workbook preserves manual block completion & remarks
    reimp = client.post(
        "/api/rnaseq/import?filename=raw_library_prep_summary.xlsx",
        content=xlsx_bytes,
        headers={"Content-Type": "application/octet-stream"},
    )
    assert reimp.status_code == 200
    assert client.patch(f"/api/rnaseq/libraries/{epi_lib_id}", json={"in_analysis": True}).status_code == 200

    proj_sum = client.get("/api/projects/Unknown_Primary/rnaseq-summary").json()
    assert proj_sum["overview"]["lcm"]["prepared"] == 3
    assert proj_sum["overview"]["lcm"]["sequenced"] == 1
    assert proj_sum["overview"]["lcm"]["unsequenced"] == 2
    assert proj_sum["overview"]["lcm"]["in_analysis"] == 1
    assert proj_sum["overview"]["lcm"]["complete_blocks"] == 1
    assert proj_sum["overview"]["lcm"]["incomplete_blocks"] == 2
    assert proj_sum["overview"]["bulk"]["prepared"] == 0
    assert [b["block_id"] for b in proj_sum["lcm_blocks"]] == ["01_02A", "01_10A", "STF001_A2"]
    blk_10a = proj_sum["lcm_blocks"][1]
    assert blk_10a["dissection_complete"] is True
    assert blk_10a["remark"] == "EPI usable; STROMA not required"
    assert blk_10a["in_analysis"] == 1

    blk_csv = client.get("/api/projects/Unknown_Primary/rnaseq-blocks.csv").text
    assert "01_10A" in blk_csv
    assert "complete" in blk_csv
    assert "EPI usable; STROMA not required" in blk_csv

    # Queue patients + areas for dissection and verify collated per-project summary in briefing & CSV
    q1 = client.put(
        "/api/rnaseq/blocks",
        json={"project_slug": "Nasal_Polyp", "block_id": "BLK_10", "dissection_queue": {"STROMAL": 1}},
    ).json()
    assert q1["dissection_queue"] == {"STROMAL": 1}
    q2 = client.put(
        "/api/rnaseq/blocks",
        json={"project_slug": "Nasal_Polyp", "block_id": "BLK_2", "dissection_queue": {"EPITHELIAL": 1, "STROMAL": 2}},
    ).json()
    assert q2["dissection_queue"] == {"EPITHELIAL": 1, "STROMAL": 2}
    dq = client.get("/api/briefing").json()["dissection_queue"]
    assert len(dq) == 1
    assert dq[0]["project_slug"] == "Nasal_Polyp"
    assert dq[0]["patient_count"] == 2
    assert dq[0]["total_captures"] == 4
    assert [it["block_id"] for it in dq[0]["items"]] == ["BLK_2", "BLK_10"]
    assert dq[0]["area_totals"] == [{"area": "STROMAL", "count": 3}, {"area": "EPITHELIAL", "count": 1}]
    np_csv = client.get("/api/projects/Nasal_Polyp/rnaseq-blocks.csv").text
    assert "2 STROMAL, 1 EPI" in np_csv or "1 EPI" in np_csv

    # Mark BLK_10 as priority -> BLK_10 must sort ahead of BLK_2 in both Experiments queue and Patient summary
    qp = client.put(
        "/api/rnaseq/blocks",
        json={"project_slug": "Nasal_Polyp", "block_id": "BLK_10", "dissection_priority": True},
    ).json()
    assert qp["dissection_priority"] is True
    assert [it["block_id"] for it in qp["collated_queue"][0]["items"]] == ["BLK_10", "BLK_2"]
    assert qp["collated_queue"][0]["priority_count"] == 1
    np_sum = client.get("/api/projects/Nasal_Polyp/rnaseq-summary").json()
    assert np_sum["patients"][0]["block_id"] == "BLK_10"
    assert np_sum["patients"][0]["dissection_priority"] is True
    np_prio_csv = client.get("/api/projects/Nasal_Polyp/rnaseq-blocks.csv").text
    assert "[PRIORITY] 1 STROMAL" in np_prio_csv

    # Unchecking priority restores natural Patient ID order
    qu = client.put(
        "/api/rnaseq/blocks",
        json={"project_slug": "Nasal_Polyp", "block_id": "BLK_10", "dissection_priority": False},
    ).json()
    assert [it["block_id"] for it in qu["collated_queue"][0]["items"]] == ["BLK_2", "BLK_10"]

    # Cloud Lite snapshot air-gaps Projects/reports/paths while preserving queue + priority + tasks + op replay
    user_obj = auth.get_user_by_username("alice")
    assert user_obj is not None
    snap, _ = cloud_sync.build_user_snapshot(user_obj)
    assert "projects" not in snap
    assert "Cohort_Alpha" not in str(snap.get("reports", ""))
    assert str(proj_dir) not in str(snap)
    assert len(snap["block_statuses"]) >= 2
    cloud_sync.apply_cloud_op_to_local(
        user_obj,
        {"action": "task.create", "assigned_id": 900001, "payload": {"title": "Off-VPN cloud task", "scheduled_date": "2026-12-23"}},
    )
    cloud_sync.apply_cloud_op_to_local(
        user_obj,
        {"action": "task.update", "id": 900001, "payload": {"status": "done"}},
    )
    all_t = client.get("/api/tasks?scope=all").json()
    hit_t = [t for t in all_t if t["title"] == "Off-VPN cloud task"]
    assert len(hit_t) == 1 and hit_t[0]["status"] == "done"

    # Timed & notes-range events expire from Today once past their end time
    today_s = db.today_iso()
    ev_past_notes = client.post(
        "/api/events",
        json={"title": "Morning Lesson", "start_date": today_s, "end_date": today_s, "notes": "12:00AM to 12:01AM"},
    ).json()
    ev_past_time = client.post(
        "/api/events",
        json={"title": "Early Slot", "start_date": today_s, "end_date": today_s, "start_time": "00:00", "end_time": "00:01"},
    ).json()
    ev_future = client.post(
        "/api/events",
        json={"title": "Late Slot", "start_date": today_s, "end_date": today_s, "start_time": "23:58", "end_time": "23:59"},
    ).json()
    b_ev_ids = [e["id"] for e in client.get("/api/briefing").json()["today_events"]]
    assert ev_past_notes["id"] not in b_ev_ids
    assert ev_past_time["id"] not in b_ev_ids
    assert ev_future["id"] in b_ev_ids

    # Dissection record (.xlsx) -> Smart-3SEQ2 Microdissected Tissue Bench Task
    def _rows_xlsx(rows: list[list[str]]) -> bytes:
        return _build_minimal_xlsx([[("str", c) for c in r] for r in rows])

    blank_dissect = _rows_xlsx(
        [
            ["Strip Label", "1_Strip_Label", "", ""],
            ["Sample Source", "", "", ""],
            ["Target Section", "", "", ""],
            ["Tube", "A", "B", "C"],
            ["Tube number", "1", "2", "3"],
            ["Total Fragment Area", "0", "0", "0"],
            ["1", "", "", ""],
            ["Remark", "Remark1", "Remark2", "Remark3"],
            ["Strip Label", "10_Strip_Label", "", ""],
            ["Sample Source", "73_Sample_Source", "74_Sample_Source", ""],
            ["Target Section", "73_Target_Section", "74_Target_Section", ""],
            ["Tube", "A", "B", ""],
            ["Tube number", "73_Tube_Number", "74_Tube_Number", ""],
            ["Total Fragment Area", "73", "74", ""],
            ["1", "73", "74", ""],
            ["Remark", "Remark73", "Remark74", ""],
        ]
    )
    bad_dr = client.post(
        "/api/dissection-records/parse",
        json={"filename": "blank_template.xlsx", "data_b64": base64.b64encode(blank_dissect).decode("ascii")},
    )
    assert bad_dr.status_code == 400
    assert "No filled dissection tubes" in bad_dr.json()["detail"]

    # Seed a queued block with prefix ID to verify suffix matching (01_02 -> 9900001_02) and STROMA -> STROMAL queue deduction
    client.post(
        "/api/rnaseq/libraries",
        json={"project_slug": "Nasal_Polyp", "sample_id": "990001_lib", "block_id": "9900001_02", "lib_type": "LCM", "compartment": "EPITHELIAL"},
    )
    client.put(
        "/api/rnaseq/blocks",
        json={"project_slug": "Nasal_Polyp", "block_id": "9900001_02", "dissection_queue": {"EPITHELIAL": 2, "STROMAL": 1}},
    )
    client.post(
        "/api/protocols",
        json={"slug": "smart_3seq2_lmd_tissue", "content": "---\ntitle: Smart-3SEQ2 — Microdissected Tissue\ncategory: Library Prep\n---\n- [ ] Lyse lids\n"},
    )

    filled_dissect = _rows_xlsx(
        [
            ["Strip Label", "1_Strip_Label", "", "", ""],
            ["Sample Source", "01_02", "01_02", "01_02", ""],
            ["Target Section", "EPITHELIAL", "STROMA", "EPITHELIAL", ""],
            ["Tube", "A", "B", "C", "D"],
            ["Tube number", "1", "2", "3", "4"],
            ["Total Fragment Area", "0", "524652", "0", "0"],
            ["1", "91611", "524652", "310000", ""],
            ["2", "201106", "", "", ""],
            ["Remark", "Remark1", "porous", "Remark3", "Remark4"],
            ["Strip Label", "10_Strip_Label", "", "", ""],
            ["Sample Source", "73_Sample_Source", "", "", ""],
            ["Target Section", "73_Target_Section", "", "", ""],
            ["Tube", "A", "", "", ""],
            ["Tube number", "73_Tube_Number", "", "", ""],
            ["Total Fragment Area", "73", "", "", ""],
            ["Remark", "Remark73", "", "", ""],
        ]
    )
    parsed_dr = client.post(
        "/api/dissection-records/parse",
        json={"filename": "2026-12-29_dissection.xlsx", "data_b64": base64.b64encode(filled_dissect).decode("ascii")},
    ).json()
    assert parsed_dr["tube_count"] == 3
    assert parsed_dr["strip_count"] == 1
    assert parsed_dr["source_count"] == 1
    assert parsed_dr["detected_project_slug"] == "Nasal_Polyp"
    assert parsed_dr["protocol_slug"] == "smart_3seq2_lmd_tissue"
    assert parsed_dr["tubes"][0]["area"] == 292717
    assert parsed_dr["tubes"][0]["remark"] == ""
    assert parsed_dr["tubes"][1]["remark"] == "porous"
    assert parsed_dr["matched_queue_captures"] == 3

    imp_dr = client.post(
        "/api/dissection-records/import",
        json={
            "filename": "2026-12-29_dissection.xlsx",
            "data_b64": base64.b64encode(filled_dissect).decode("ascii"),
            "scheduled_date": "2026-12-30",
            "deduct_dissection_queue": True,
        },
    ).json()
    assert imp_dr["task"]["scheduled_date"] == "2026-12-30"
    assert imp_dr["task"]["protocol_slug"] == "smart_3seq2_lmd_tissue"
    assert imp_dr["task"]["project_slug"] == "Nasal_Polyp"
    assert "3 tubes" in imp_dr["task"]["title"]
    assert "01_02_STROMA" in imp_dr["task"]["notes"]
    assert "porous" in imp_dr["task"]["notes"]
    assert imp_dr["deducted_queue_patients"] == 1


def test_wsi_histo_tiles_lmd_captures_overlays_and_roi_renaming(isolated_env, tmp_path):
    import json
    import numpy as np
    import tifffile
    from PIL import Image

    client, proj_dir, _ = isolated_env
    _setup_admin(client)

    np_dir = proj_dir / "Nasal_Polyp"
    ome_dir = np_dir / "3_histo_analysis" / "OME-TIFF"
    cons_dir = np_dir / "3_histo_analysis" / "consensus"
    restricted_dir = np_dir / "restricted" / "raw_slides"
    lmd_dir = proj_dir.parent / "Dissection Record" / "2026-12-28" / "0102"
    for d in (ome_dir, cons_dir, restricted_dir, lmd_dir):
        d.mkdir(parents=True, exist_ok=True)

    client.post("/api/projects/sync")
    client.post(
        "/api/rnaseq/libraries",
        json={
            "project_slug": "Nasal_Polyp",
            "sample_id": "990002_epi",
            "block_id": "9900001_02",
            "lib_type": "LCM",
            "compartment": "EPITHELIAL",
        },
    )

    # 1. Write a synthetic 2-level tiled OME-TIFF with PhysicalSizeX=0.25 µm/px
    base_img = np.full((512, 512, 3), (232, 185, 212), dtype=np.uint8)
    base_img[100:300, 120:320] = (140, 70, 165)
    ome_path = ome_dir / "0102.ome.tif"
    ome_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<OME xmlns="http://www.openmicroscopy.org/Schemas/OME/2016-06">'
        '<Instrument ID="Instrument:0"><Objective ID="Objective:0" NominalMagnification="40"/></Instrument>'
        '<Image ID="Image:0" Name="0102">'
        '<Pixels ID="Pixels:0" DimensionOrder="XYCZT" Type="uint8" SizeX="512" SizeY="512" SizeC="3" SizeZ="1" SizeT="1" '
        'PhysicalSizeX="0.25" PhysicalSizeXUnit="um" PhysicalSizeY="0.25" PhysicalSizeYUnit="um"/>'
        "</Image></OME>"
    )
    with tifffile.TiffWriter(ome_path, ome=False) as tw:
        tw.write(
            base_img,
            tile=(256, 256),
            photometric="rgb",
            compression="deflate",
            subifds=1,
            description=ome_xml,
        )
        tw.write(
            base_img[::2, ::2],
            tile=(256, 256),
            photometric="rgb",
            compression="deflate",
            subfiletype=1,
        )

    # 2. Write a reference consensus GeoJSON overlay + 2 LMD pre/post-cut captures
    (cons_dir / "0102_consensus.geojson").write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "geometry": {
                            "type": "Polygon",
                            "coordinates": [[[120, 100], [320, 100], [320, 300], [120, 300], [120, 100]]],
                        },
                        "properties": {
                            "objectType": "annotation",
                            "classification": {"name": "Sampled field", "color": [0, 220, 255]},
                            "measurements": {"eosinophil": 14, "epithelium %": 78.5},
                        },
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    Image.fromarray(base_img[:256, :256]).save(lmd_dir / "LMDPic_pre_wil_101_ch00.tif")
    Image.fromarray(base_img[:256, :256]).save(lmd_dir / "LMDPic_cut_wol_102_ch00.tif")

    # 3. Restricted folder configuration must be blocked (403)
    bad_cfg = client.put(
        "/api/projects/Nasal_Polyp/histo/config",
        json={"slide_dirs": [str(restricted_dir)]},
    )
    assert bad_cfg.status_code == 403

    # 4. Patient summary automatically matches 9900001_02 -> 0102.ome.tif + 2 LMD captures + 1 overlay
    rna_sum = client.get("/api/projects/Nasal_Polyp/rnaseq-summary").json()
    p_histo = rna_sum["histo"]["patient_summary"]["9900001_02"]
    assert p_histo["wsi_count"] == 1
    assert p_histo["lmd_count"] == 2
    assert p_histo["overlay_count"] == 1

    pat_slides = client.get("/api/projects/Nasal_Polyp/histo/patients/9900001_02").json()
    assert len(pat_slides["slides"]) == 3
    wsi_slide = pat_slides["slides"][0]
    assert wsi_slide["kind"] == "wsi"
    sid = wsi_slide["slide_id"]
    oid = wsi_slide["overlays"][0]["id"]

    # 5. Slide info, thumbnail JPEG, pyramid tile JPEG, overlay metadata, overlay PNG tile & hit-test
    info = client.get(f"/api/projects/Nasal_Polyp/histo/slides/{sid}/info").json()
    assert info["width"] == 512 and info["height"] == 512
    assert info["mpp_x"] == 0.25
    comp_names = [c["name"] for c in info["compartments"]]
    assert comp_names[:3] == ["EPITHELIAL", "STROMAL", "SEROMUCOGLAND"]
    assert "Tumor" not in comp_names and "Non-Tumor" not in comp_names

    thumb_r = client.get(f"/api/projects/Nasal_Polyp/histo/slides/{sid}/thumb.jpg?size=160")
    assert thumb_r.status_code == 200 and thumb_r.content[:3] == b"\xff\xd8\xff"

    tile_r = client.get(f"/api/projects/Nasal_Polyp/histo/slides/{sid}/tiles/{info['max_level']}/0_0.jpg")
    assert tile_r.status_code == 200 and tile_r.content[:3] == b"\xff\xd8\xff"

    ov_meta = client.get(f"/api/projects/Nasal_Polyp/histo/overlays/{oid}").json()
    assert ov_meta["classes"][0]["name"] == "Sampled field"

    style_b64 = base64.urlsafe_b64encode(json.dumps({"o": [oid], "fo": 0.35}).encode()).decode().rstrip("=")
    ov_tile = client.get(
        f"/api/projects/Nasal_Polyp/histo/slides/{sid}/overlay-tiles/{info['max_level']}/0_0.png?s={style_b64}"
    )
    assert ov_tile.status_code == 200 and ov_tile.content[:4] == b"\x89PNG"

    hit = client.get(
        f"/api/projects/Nasal_Polyp/histo/slides/{sid}/overlay-hit?x=200&y=200&tol=6&s={style_b64}"
    ).json()
    assert hit["class"] == "Sampled field"
    assert ["eosinophil", 14] in hit["measurements"]

    # 6. Working ROI polygon annotation save, µm² calculation (200x100 px * 0.25^2 = 1250.0 µm²), and custom rename
    saved_ann = client.put(
        f"/api/projects/Nasal_Polyp/histo/slides/{sid}/annotations",
        json={
            "items": [
                {
                    "id": "roi-test-1",
                    "name": "EPITHELIAL #1",
                    "compartment": "EPITHELIAL",
                    "polys": [[[[100, 100], [300, 100], [300, 200], [100, 200], [100, 100]]]],
                }
            ]
        },
    ).json()
    assert len(saved_ann["items"]) == 1
    assert saved_ann["items"][0]["area_um2"] == 1250.0

    # Rename the annotation and switch compartment to SEROMUCOGLAND
    renamed_ann = client.put(
        f"/api/projects/Nasal_Polyp/histo/slides/{sid}/annotations",
        json={
            "items": [
                {
                    "id": "roi-test-1",
                    "name": "Intact Ciliated Epithelium — Target A",
                    "compartment": "SEROMUCOGLAND",
                    "polys": saved_ann["items"][0]["polys"],
                }
            ]
        },
    ).json()
    assert renamed_ann["items"][0]["name"] == "Intact Ciliated Epithelium — Target A"
    assert renamed_ann["items"][0]["compartment"] == "SEROMUCOGLAND"

    # Verify Peek-compatible GeoJSON written on disk in <Project>/annotations/0102.geojson
    disk_geo = json.loads((np_dir / "annotations" / "0102.geojson").read_text(encoding="utf-8"))
    feat0 = disk_geo["features"][0]
    assert feat0["properties"]["name"] == "Intact Ciliated Epithelium — Target A"
    assert feat0["properties"]["classification"]["name"] == "SEROMUCOGLAND"

    # Malformed annotation PUT without explicit items list is rejected (cannot wipe existing annotations)
    bad_put = client.put(f"/api/projects/Nasal_Polyp/histo/slides/{sid}/annotations", json={})
    assert bad_put.status_code == 400
    still_saved = client.get(f"/api/projects/Nasal_Polyp/histo/slides/{sid}/annotations").json()
    assert len(still_saved["items"]) == 1

    # CSS regression check: .histo-osd-stage must keep explicit 100% width & height when OSD sets position:relative
    css_txt = client.get("/static/styles.css").text
    assert ".histo-osd-stage" in css_txt
    osd_rule = css_txt.split(".histo-osd-stage", 1)[1].split("}", 1)[0]
    assert "width: 100%" in osd_rule and "height: 100%" in osd_rule
    assert feat0["properties"]["measurements"]["area_um2"] == 1250.0


def test_dissection_workspace_wsi_overlays_mapped_tiffs_and_review_editing(isolated_env):
    import json
    import numpy as np
    import tifffile
    from PIL import Image

    client, projects_dir, tmp_path = isolated_env
    np_dir = projects_dir / "Nasal_Polyp"
    (np_dir / "3_histo_analysis" / "OME-TIFF").mkdir(parents=True, exist_ok=True)
    (np_dir / "README.md").write_text("# Nasal Polyp\n", encoding="utf-8")

    # Dissection_Mapping sibling folder matching Freedom layout
    dm_dir = tmp_path / "Dissection_Mapping"
    g_dir = dm_dir / "WSI_GeoJSON_Annotations" / "geojson"
    bak_dir = dm_dir / "WSI_GeoJSON_Annotations" / "geojson_pipeline_backup"
    qc_reg_dir = dm_dir / "WSI_GeoJSON_Annotations" / "qc_overlays" / "regions"
    map_tube_dir = dm_dir / "Mapped_Images" / "0102" / "250001_01_02_IMMUNE_1"
    for d in (g_dir, bak_dir, qc_reg_dir, map_tube_dir):
        d.mkdir(parents=True, exist_ok=True)

    # Synthetic pyramidal OME-TIFF WSI
    base = np.full((1024, 1024, 3), [200, 90, 150], dtype=np.uint8)
    ome_xml = '<?xml version="1.0" encoding="UTF-8"?><OME><Image><Pixels PhysicalSizeX="0.25" PhysicalSizeXUnit="um" PhysicalSizeY="0.25" PhysicalSizeYUnit="um"/></Image></OME>'
    with tifffile.TiffWriter(np_dir / "3_histo_analysis" / "OME-TIFF" / "0102.ome.tif", bigtiff=True) as tw:
        tw.write(base, tile=(256, 256), compression="deflate", subifds=1, description=ome_xml)
        tw.write(base[::2, ::2], tile=(256, 256), compression="deflate", subfiletype=1)

    # Synthetic Before & Cap LMD .tiff images + Warped QC .jpg
    Image.new("RGB", (320, 240), (140, 110, 180)).save(map_tube_dir / "250001_01_02_IMMUNE_1_before.tiff")
    Image.new("RGB", (320, 240), (170, 160, 190)).save(map_tube_dir / "250001_01_02_IMMUNE_1_cap.tiff")
    Image.new("RGB", (600, 220), (210, 190, 200)).save(qc_reg_dir / "0102__250001_01_02_IMMUNE_1_detail.jpg", format="JPEG")

    # Pipeline registered GeoJSON with REVIEW_PRIORITY flag
    reg_geo = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "id": "250001_01_02_IMMUNE_1__1",
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[[100, 100], [300, 100], [300, 200], [100, 200], [100, 100]]],
                },
                "properties": {
                    "objectType": "annotation",
                    "name": "250001_01_02_IMMUNE_1 [REVIEW]",
                    "classification": {"name": "LCM_Immune", "color": [229, 57, 53]},
                    "measurements": {"area_wsi_um2": 1250.0, "area_lmd_um2": 1260.0},
                    "metadata": {
                        "sample_id": "250001_01_02_IMMUNE_1",
                        "freedom_stt": "250001",
                        "block_id": "9900001_02",
                        "batch_date": "2025-04-17",
                        "resolved_compartment": "LCM_Immune",
                        "confidence_tier": "REVIEW_PRIORITY",
                        "review_flags": ["weak_local_registration"],
                    },
                },
            }
        ],
    }
    (g_dir / "0102.geojson").write_text(json.dumps(reg_geo), encoding="utf-8")
    (bak_dir / "0102.geojson").write_text(json.dumps(reg_geo), encoding="utf-8")

    client.post(
        "/api/auth/setup",
        json={"username": "admin", "password": "password123", "projects_dir": str(projects_dir)},
    )
    client.post("/api/projects/sync")
    client.post(
        "/api/rnaseq/libraries",
        json={
            "project_slug": "Nasal_Polyp",
            "sample_id": "250001_01_02_IMMUNE_1",
            "block_id": "9900001_02",
            "cohort": "NP",
            "lib_type": "LCM",
            "compartment": "STROMAL",
            "status": "sequenced",
            "in_analysis": True,
        },
    )

    ov = client.get("/api/dissection/overview").json()
    assert ov["summary"]["wsi_overlaid_blocks"] == 1
    assert ov["summary"]["review_polygons"] == 1

    bkey = "Nasal_Polyp::9900001_02"
    det = client.get(f"/api/dissection/blocks/{bkey}").json()
    assert det["wsi_info"] is not None
    assert len(det["annotations"]) == 1
    assert det["annotations"][0]["compartment"] == "STROMAL"
    assert det["annotations"][0]["confidence_tier"] == "REVIEW_PRIORITY"
    assert len(det["tubes"]) == 1
    assert len(det["tubes"][0]["captures"]) == 2

    # Mapped .tiff renders to browser JPEG
    cap_url = det["tubes"][0]["captures"][0]["url"]
    r_jpg = client.get(cap_url)
    assert r_jpg.status_code == 200 and r_jpg.content[:2] == b"\xff\xd8"

    # QC region detail .jpg serves cleanly
    r_qc = client.get(det["annotations"][0]["qc_detail_url"])
    assert r_qc.status_code == 200 and r_qc.content[:2] == b"\xff\xd8"

    # Verify / redraw contour -> confidence_tier becomes VERIFIED and [REVIEW] is stripped
    ann0 = dict(det["annotations"][0])
    ann0["confidence_tier"] = "VERIFIED"
    ann0["polys"] = [[[[120, 120], [320, 120], [320, 220], [120, 220], [120, 120]]]]
    updated = client.put(f"/api/dissection/blocks/{bkey}/annotations", json={"items": [ann0]}).json()
    assert updated["annotations"][0]["confidence_tier"] == "VERIFIED"
    assert "[REVIEW]" not in updated["annotations"][0]["name"]
    assert updated["annotations"][0]["sample_id"] == "250001_01_02_IMMUNE_1"

    # Restore pipeline original backup
    restored = client.put(
        f"/api/dissection/blocks/{bkey}/annotations",
        json={"action": "restore_pipeline_backup"},
    ).json()
    assert restored["annotations"][0]["confidence_tier"] == "REVIEW_PRIORITY"

    # Frontend regression check: only Before/After/Cap tabs (no Warped QC / Slide Map), free rotate/flip bar, and freehand pointer tracing
    js_txt = client.get("/static/app.js").text
    assert "Warped QC" not in js_txt and "Slide Map" not in js_txt
    assert "data-xf-range" in js_txt and 'step="0.5"' in js_txt
    assert 'svgEl.addEventListener("pointerdown"' in js_txt
