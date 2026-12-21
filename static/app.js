/* Focal — Peek-inspired Clean UI & Apple Applet Frontend */
(() => {
  "use strict";

  const STATUS_META = {
    need: { label: "Need", cls: "st-need" },
    queued: { label: "Queued", cls: "st-queued" },
    redo: { label: "Redo", cls: "st-redo" },
    hold: { label: "On hold", cls: "st-hold" },
    dissected: { label: "Dissected", cls: "st-dissected" },
    qc_passed: { label: "QC pass", cls: "st-qc_passed" },
    sequenced: { label: "Sequenced", cls: "st-sequenced" },
  };
  const RNASEQ_STATUS_META = {
    sequenced: { label: "Sequenced", shortLabel: "Sequenced", cls: "rna-st-sequenced" },
    prepped: { label: "Prepped (Pending Pool)", shortLabel: "Pending Pool", cls: "rna-st-prepped" },
    hold: { label: "Not Sequenced (Hold)", shortLabel: "Hold", cls: "rna-st-hold" },
  };
  const COMP_CLASS_MAP = {
    EPITHELIAL: "comp-epi",
    EPI: "comp-epi",
    SEP: "comp-sep",
    NEP: "comp-sep",
    CRYPT: "comp-crypt",
    CEP: "comp-crypt",
    IMMUNE: "comp-immune",
    GC: "comp-gc",
    STROMA: "comp-stroma",
    TME: "comp-stroma",
    NME: "comp-nme",
    SEROMUCOGLAND: "comp-gland",
    GLAND: "comp-gland",
    TUM: "comp-tum",
    TUMOR: "comp-tum",
    SCC: "comp-scc",
    PAPILLOMA: "comp-pap",
    DSP: "comp-dsp",
    HYPERPLASTIC: "comp-dsp",
    NTL: "comp-nat",
    NAT: "comp-nat",
    ROI: "comp-roi",
    BULK: "comp-bulk",
    NA: "comp-bulk",
  };
  const COMP_FALLBACK_PALETTE = [
    "comp-epi",
    "comp-immune",
    "comp-stroma",
    "comp-gland",
    "comp-tum",
    "comp-crypt",
    "comp-pap",
    "comp-roi",
    "comp-nat",
    "comp-sep",
  ];

  function compartmentColorClass(comp) {
    const key = String(comp || "").trim().toUpperCase();
    if (!key) return "comp-bulk";
    if (COMP_CLASS_MAP[key]) return COMP_CLASS_MAP[key];
    let h = 0;
    for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) >>> 0;
    return COMP_FALLBACK_PALETTE[h % COMP_FALLBACK_PALETTE.length];
  }

  function fmtReads(n) {
    if (n == null || n === "") return "";
    const v = Number(n);
    if (!isFinite(v) || v <= 0) return "";
    if (v >= 1e6) return `${(v / 1e6).toFixed(1)}M`;
    if (v >= 1e3) return `${Math.round(v / 1e3)}K`;
    return String(Math.round(v));
  }
  const QUICK_CYCLE = ["need", "queued", "dissected", "qc_passed", "sequenced"];
  const EVENT_CAT_META = {
    event: { label: "Event", chip: "rose" },
    leave: { label: "Leave / Out", chip: "rose" },
    conference: { label: "Conference", chip: "purple" },
    maintenance: { label: "Maintenance", chip: "amber" },
    holiday: { label: "Holiday", chip: "rose" },
  };

  const nowDate = new Date();
  const state = {
    view: "today",          // today | experiments | projects | lcm | protocols
    subProject: null,       // slug when drilled into a project
    projectTab: "overview", // overview | inputs | reports | lcm | changelog
    selectedReportIdx: 0,
    projectRnaType: "LCM",
    projectRnaTypeLocked: false,
    projectRnaLcmView: "blocks", // blocks | libraries
    projectRnaBlockFilter: "",   // "" | incomplete | complete | zero_usable
    projectExpandedBlocks: new Set(),
    projectRnaSummary: null,
    projectRnaCohort: "",
    projectRnaStatus: "",
    projectRnaComp: "",
    projectRnaseq: {
      libraries: [],
      total_matching: 0,
      block_count: 0,
      type_counts: { LCM: 0, BULK: 0, ALL: 0 },
      project_counts: [],
      cohort_counts: [],
      status_counts: { all: 0, sequenced: 0, prepped: 0, hold: 0, in_analysis: 0 },
      compartment_counts: [],
    },
    subProtocol: null,      // protocol object when drilled into a protocol
    query: "",
    taskScope: "today",     // today | week | all
    calYear: nowDate.getFullYear(),
    calMonth: nowDate.getMonth(), // 0-11
    showArchived: false,
    rnaType: "LCM",         // LCM | BULK
    rnaProject: "",         // project slug | "__ALL__" | "" (auto-select top project)
    rnaCohort: "",          // "" | HNSCCUP | TONSIL
    rnaStatus: "",          // "" | sequenced | prepped | hold | in_analysis
    rnaComp: "",            // "" | compartment name
    rnaShowAll: false,
    rnaseq: {
      libraries: [],
      total_matching: 0,
      block_count: 0,
      type_counts: { LCM: 0, BULK: 0, ALL: 0 },
      project_counts: [],
      cohort_counts: [],
      status_counts: { all: 0, sequenced: 0, prepped: 0, hold: 0, in_analysis: 0 },
      compartment_counts: [],
    },
    briefing: null,
    projects: [],
    templates: [],
    experiments: [],
    tasks: [],
    allTasks: [],
    events: [],
    protocols: [],
    protocolRuns: [],
    currentRun: null,
    previewCalc: { samples: 8, overage: 10 },
    pcrNg: 1.0,
    previewSteps: new Set(),
    timers: [],
    user: null,
    serverShellVersion: 3,
    icsToken: "",
  };

  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));

  function esc(v) {
    return String(v ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function todayIso() {
    const d = new Date();
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function niceDate(iso) {
    try {
      const d = new Date(`${iso}T00:00:00`);
      return d.toLocaleDateString(undefined, { weekday: "short", month: "short", day: "numeric" });
    } catch (_) {
      return iso;
    }
  }

  function eventsOnDate(iso) {
    if (!iso) return [];
    return state.events.filter((ev) => ev.start_date <= iso && iso <= ev.end_date);
  }

  function fmtEventRange(ev) {
    return ev.start_date === ev.end_date
      ? niceDate(ev.start_date)
      : `${niceDate(ev.start_date)} – ${niceDate(ev.end_date)}`;
  }

  let toastT = null;
  function toast(msg) {
    const el = $("#toast");
    el.textContent = msg;
    el.hidden = false;
    clearTimeout(toastT);
    toastT = setTimeout(() => (el.hidden = true), 2400);
  }

  async function api(path, opts = {}) {
    const res = await fetch(path, {
      method: opts.method || "GET",
      headers: Object.assign({ "Content-Type": "application/json" }, opts.headers || {}),
      body: opts.body !== undefined ? JSON.stringify(opts.body) : undefined,
    });
    if (res.status === 401 && !path.startsWith("/api/auth/")) {
      showAuthScreen(false);
      throw new Error("Sign in required");
    }
    if (!res.ok) {
      let msg = `HTTP ${res.status}`;
      try {
        const j = await res.json();
        msg = j.detail || msg;
      } catch (_) {}
      toast(msg);
      throw new Error(msg);
    }
    const ct = res.headers.get("content-type") || "";
    return ct.includes("application/json") ? res.json() : res.text();
  }

  /* --- Clean Apple-Style Modal Sheet --- */
  function openSheet(title, html, onMount, wide = false) {
    $("#modal-title").textContent = title;
    $("#modal-body").innerHTML = html;
    $("#modal-card").classList.toggle("wide", wide);
    $("#modal-bg").classList.add("show");
    if (onMount) onMount($("#modal-body"));
  }

  function closeSheet() {
    $("#modal-bg").classList.remove("show");
    $("#modal-body").innerHTML = "";
  }

  function showAuthScreen(setupRequired) {
    closeSheet();
    $("#shell").hidden = true;
    $("#auth-screen").hidden = false;
    $("#auth-error").hidden = true;
    $("#auth-setup-extra").hidden = !setupRequired;
    $("#auth-subtitle").textContent = setupRequired
      ? "Create your administrator account (locks public registration)"
      : "Sign in to access your synced lab workspace";
    $("#auth-submit").textContent = setupRequired ? "Create Admin Account" : "Sign In";
    $("#auth-form").dataset.mode = setupRequired ? "setup" : "login";
    setTimeout(() => $("#auth-user")?.focus(), 40);
  }

  /* --- Theme (Light default like Peek, crisp Dark toggle) --- */
  function applyTheme(dark) {
    document.documentElement.classList.toggle("dark", dark);
    $("#theme-icon").innerHTML = `<use href="${dark ? "#i-sun" : "#i-moon"}" />`;
    $("#meta-theme-color").setAttribute("content", dark ? "#1d1d1f" : "#ffffff");
    localStorage.setItem("focal_dark", dark ? "1" : "0");
  }

  function initTheme() {
    const saved = localStorage.getItem("focal_dark");
    const dark = saved !== null ? saved === "1" : false;
    applyTheme(dark);
    $("#btn-theme").addEventListener("click", () => {
      applyTheme(!document.documentElement.classList.contains("dark"));
    });
  }

  /* --- Timers & Audio Chime --- */
  function playChime() {
    try {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      [880, 1174.66, 1567.98].forEach((freq, i) => {
        const o = ctx.createOscillator();
        const g = ctx.createGain();
        o.frequency.value = freq;
        g.gain.setValueAtTime(0.16, ctx.currentTime + i * 0.15);
        g.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + i * 0.15 + 0.34);
        o.connect(g).connect(ctx.destination);
        o.start(ctx.currentTime + i * 0.15);
        o.stop(ctx.currentTime + i * 0.15 + 0.35);
      });
    } catch (_) {}
  }

  function fmtClock(sec) {
    const s = Math.max(0, Math.round(sec));
    const h = Math.floor(s / 3600);
    const m = Math.floor((s % 3600) / 60);
    const r = s % 60;
    return h > 0
      ? `${h}:${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`
      : `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }

  function startTimer(label, seconds) {
    state.timers.push({
      id: `t-${Date.now()}-${Math.random().toString(36).slice(2, 5)}`,
      label,
      remaining: seconds,
      total: seconds,
      paused: false,
      done: false,
      last: Date.now(),
    });
    renderTimers();
    toast(`Timer started: ${label}`);
  }

  function renderTimers() {
    const strip = $("#timer-strip");
    if (!state.timers.length) {
      strip.hidden = true;
      strip.innerHTML = "";
      return;
    }
    strip.hidden = false;
    strip.innerHTML = state.timers
      .map(
        (t) => `
      <button type="button" class="timer-pill ${t.done ? "done" : ""}" data-tid="${esc(t.id)}" title="Click to control timer">
        <svg class="icon" style="width:14px;height:14px"><use href="#i-clock" /></svg>
        <span>${t.done ? "Done!" : fmtClock(t.remaining)}</span>
      </button>`
      )
      .join("");
  }

  setInterval(() => {
    if (!state.timers.length) return;
    const now = Date.now();
    let dirty = false;
    for (const t of state.timers) {
      if (t.paused || t.done) {
        t.last = now;
        continue;
      }
      const dt = (now - t.last) / 1000;
      if (dt >= 0.95) {
        t.remaining = Math.max(0, t.remaining - dt);
        t.last = now;
        dirty = true;
        if (t.remaining <= 0 && !t.done) {
          t.done = true;
          playChime();
          toast(`Timer done: ${t.label}`);
        }
      }
    }
    if (dirty) renderTimers();
  }, 500);

  function openTimerSheet(timer) {
    openSheet(timer.label, `
      <div style="text-align:center;padding:10px 0">
        <div style="font-size:40px;font-weight:650;font-variant-numeric:tabular-nums;color:var(--accent)">${fmtClock(timer.remaining)}</div>
        <p>${timer.done ? "Completed" : timer.paused ? "Paused" : "Running"}</p>
      </div>
      <div class="modal-btns" style="justify-content:center">
        <button type="button" class="ghost-btn" id="tm-toggle">${timer.done ? "Restart" : timer.paused ? "Resume" : "Pause"}</button>
        <button type="button" class="ghost-btn" id="tm-plus">+1 min</button>
        <button type="button" class="ghost-btn danger-text" id="tm-stop">Dismiss</button>
      </div>
    `, (root) => {
      root.querySelector("#tm-toggle").addEventListener("click", () => {
        if (timer.done) {
          timer.remaining = timer.total;
          timer.done = false;
          timer.paused = false;
        } else {
          timer.paused = !timer.paused;
        }
        timer.last = Date.now();
        closeSheet();
        renderTimers();
      });
      root.querySelector("#tm-plus").addEventListener("click", () => {
        timer.remaining += 60;
        timer.done = false;
        closeSheet();
        renderTimers();
      });
      root.querySelector("#tm-stop").addEventListener("click", () => {
        state.timers = state.timers.filter((x) => x.id !== timer.id);
        closeSheet();
        renderTimers();
      });
    });
  }

  /* --- Data Loading --- */
  function activeProjects() {
    return state.projects.filter((p) => !p.archived);
  }

  async function loadAll() {
    const [briefing, projects, templates, experiments, tasks, allTasks, events, protocols] = await Promise.all([
      api("/api/briefing"),
      api(`/api/projects?include_archived=${state.showArchived}`),
      api("/api/templates"),
      api("/api/experiments"),
      api(`/api/tasks?scope=${state.taskScope}`),
      api("/api/tasks?scope=all"),
      api("/api/events"),
      api("/api/protocols"),
    ]);
    state.briefing = briefing;
    state.projects = projects;
    state.templates = templates;
    state.experiments = experiments;
    state.tasks = tasks;
    state.allTasks = allTasks;
    state.events = events;
    state.protocols = protocols;

    await loadRnaseq();
    if (state.subProject) {
      await loadProjectRnaseq(state.subProject);
    }
    if (state.subProtocol) {
      await loadProtocolDetail(state.subProtocol.slug, false);
    }
    renderChrome();
    renderCanvas();
  }

  async function loadProjectRnaseq(slug) {
    const sumQs = new URLSearchParams();
    if (state.projectRnaCohort) sumQs.set("cohort", state.projectRnaCohort);
    const summaryUrl = `/api/projects/${encodeURIComponent(slug)}/rnaseq-summary${sumQs.toString() ? `?${sumQs.toString()}` : ""}`;

    const buildQs = (ltype) => {
      const qs = new URLSearchParams({ scope_project: slug, project_slug: slug, lib_type: ltype });
      if (state.projectRnaCohort) qs.set("cohort", state.projectRnaCohort);
      if (state.projectRnaStatus) qs.set("status_filter", state.projectRnaStatus);
      if (state.projectRnaComp) qs.set("compartment", state.projectRnaComp);
      if (state.view === "projects" && state.projectTab === "lcm" && state.query) qs.set("search", state.query);
      return qs;
    };

    const [summary, initData] = await Promise.all([
      api(summaryUrl),
      api(`/api/rnaseq?${buildQs(state.projectRnaType).toString()}`),
    ]);

    let data = initData;
    if (!state.projectRnaTypeLocked && data.type_counts[state.projectRnaType] === 0) {
      const alt = state.projectRnaType === "LCM" ? "BULK" : "LCM";
      if ((data.type_counts[alt] || 0) > 0) {
        state.projectRnaType = alt;
        data = await api(`/api/rnaseq?${buildQs(alt).toString()}`);
      }
    }
    state.projectRnaSummary = summary;
    state.projectRnaseq = data;
  }

  async function loadRnaseq(autoPickProject = false) {
    if (!state.rnaProject || autoPickProject) {
      const probe = await api(`/api/rnaseq?lib_type=${encodeURIComponent(state.rnaType)}`);
      const curProjEntry = (probe.project_counts || []).find((p) => p.slug === state.rnaProject);
      if (state.rnaProject === "__ALL__") {
        // Keep All Projects view
      } else if (!state.rnaProject || (autoPickProject && (!curProjEntry || curProjEntry.count === 0))) {
        const firstWithLibs = (probe.project_counts || []).find((p) => p.count > 0) || probe.project_counts?.[0];
        state.rnaProject = firstWithLibs ? firstWithLibs.slug : "__ALL__";
        state.rnaCohort = "";
        state.rnaComp = "";
      }
    }

    const qs = new URLSearchParams({ lib_type: state.rnaType });
    if (state.rnaProject && state.rnaProject !== "__ALL__") {
      qs.set("project_slug", state.rnaProject);
    }
    if (state.rnaCohort) qs.set("cohort", state.rnaCohort);
    if (state.rnaStatus) qs.set("status_filter", state.rnaStatus);
    if (state.rnaComp) qs.set("compartment", state.rnaComp);
    if (state.view === "lcm" && state.query) qs.set("search", state.query);
    state.rnaseq = await api(`/api/rnaseq?${qs.toString()}`);
  }

  async function loadProtocolDetail(slug, switchView = true) {
    const [prot, runs] = await Promise.all([
      api(`/api/protocols/${encodeURIComponent(slug)}`),
      api(`/api/runs?protocol_slug=${encodeURIComponent(slug)}`),
    ]);
    state.subProtocol = prot;
    state.protocolRuns = runs;
    state.currentRun = runs.find((r) => r.status === "active") || null;
    state.previewCalc = {
      samples: state.currentRun ? state.currentRun.sample_count : 8,
      overage: state.currentRun ? state.currentRun.overage_pct : prot.default_overage_pct || 10,
    };
    state.previewSteps = new Set(
      state.currentRun ? state.currentRun.checked_steps : prot.steps.filter((s) => s.default_checked).map((s) => s.id)
    );
    if (switchView) {
      state.view = "protocols";
      renderChrome();
      renderCanvas();
    }
  }

  /* --- Navigation & Chrome --- */
  function navigate(view, opts = {}) {
    const normView = view === "rnaseq" ? "lcm" : view;
    const prevProj = state.subProject;
    state.view = normView;
    state.subProject = opts.subProject || null;
    if (state.subProject && state.subProject !== prevProj) {
      state.projectTab = opts.projectTab || "overview";
      state.selectedReportIdx = 0;
      state.projectRnaType = "LCM";
      state.projectRnaTypeLocked = false;
      state.projectRnaLcmView = "blocks";
      state.projectRnaBlockFilter = "";
      state.projectExpandedBlocks = new Set();
      state.projectRnaCohort = "";
      state.projectRnaStatus = "";
      state.projectRnaComp = "";
    } else if (opts.projectTab) {
      state.projectTab = opts.projectTab;
    }
    if (normView !== "protocols" || !opts.keepProtocol) {
      state.subProtocol = opts.subProtocol || null;
    }
    if (opts.rnaProject !== undefined) state.rnaProject = opts.rnaProject;
    if (opts.rnaStatus !== undefined) state.rnaStatus = opts.rnaStatus;
    if (opts.rnaType !== undefined) state.rnaType = opts.rnaType;
    $("#shell").classList.remove("drawer-open");
    const jobs = [loadRnaseq()];
    if (state.subProject) jobs.push(loadProjectRnaseq(state.subProject));
    Promise.all(jobs).then(() => {
      renderChrome();
      renderCanvas();
      $("#body-scroll").scrollTop = 0;
    });
  }

  function renderChrome() {
    const b = state.briefing;
    if (!b) return;

    // Sidebar badges
    const openToday = b.today_tasks.filter((t) => t.status !== "done" && t.status !== "skipped").length;
    const rnaTotal = b.rnaseq_counts?.total || 0;
    const hasBlockers = b.blockers.length > 0;

    $("#cnt-today").textContent = openToday || "";
    $("#cnt-today").className = `nav-cnt ${openToday ? "accent" : ""}`;
    $("#cnt-experiments").textContent = state.experiments.length || "";
    $("#cnt-projects").textContent = hasBlockers ? `${b.blockers.length} !` : activeProjects().length || "";
    $("#cnt-projects").className = `nav-cnt ${hasBlockers ? "warn" : ""}`;
    $("#cnt-lcm").textContent = rnaTotal ? rnaTotal.toLocaleString() : "";
    $("#cnt-lcm").className = "nav-cnt";
    $("#cnt-protocols").textContent = b.active_runs.length ? "●" : "";
    $("#cnt-protocols").className = `nav-cnt ${b.active_runs.length ? "accent" : ""}`;

    // Sidebar active state
    $$(".nav-btn[data-nav]").forEach((btn) => {
      const active = btn.dataset.nav === state.view && !state.subProject;
      btn.setAttribute("aria-current", active ? "true" : "false");
    });
    $$(".mob-tab").forEach((btn) => btn.classList.toggle("active", btn.dataset.nav === state.view));

    // Sidebar workspaces (projects) quick list
    $("#sidebar-projects").innerHTML = activeProjects()
      .map(
        (p) => `
      <button class="nav-btn" data-open-proj="${esc(p.slug)}" aria-current="${state.view === "projects" && state.subProject === p.slug ? "true" : "false"}">
        <svg class="icon"><use href="#i-folder" /></svg>
        <span class="truncate">${esc(p.name)}</span>
        ${p.blocker ? `<span class="nav-cnt warn">!</span>` : ""}
      </button>`
      )
      .join("");

    // Top bar breadcrumb & primary contextual button
    const crumb = $("#bar-crumb");
    const pBtn = $("#bar-primary-btn");
    if (state.view === "today") {
      crumb.innerHTML = `<strong>Today</strong>`;
      pBtn.innerHTML = `<svg class="icon"><use href="#i-plus" /></svg><span>New Task</span>`;
    } else if (state.view === "experiments") {
      crumb.innerHTML = `<strong>Experiments</strong>`;
      pBtn.innerHTML = `<svg class="icon"><use href="#i-plus" /></svg><span>New Experiment</span>`;
    } else if (state.view === "projects") {
      if (state.subProject) {
        const p = state.projects.find((x) => x.slug === state.subProject);
        crumb.innerHTML = `<button class="crumb-back" id="btn-back-projs"><svg class="icon"><use href="#i-back" /></svg><span>Projects</span></button><strong>${esc(p?.name || state.subProject)}</strong>`;
        pBtn.innerHTML = `<svg class="icon"><use href="#i-edit" /></svg><span>Edit Progress</span>`;
      } else {
        crumb.innerHTML = `<strong>Projects</strong>`;
        pBtn.innerHTML = `<svg class="icon"><use href="#i-sync" /></svg><span>Sync Workspace</span>`;
      }
    } else if (state.view === "lcm") {
      crumb.innerHTML = `<strong>RNA-Seq</strong>`;
      pBtn.innerHTML = `<svg class="icon"><use href="#i-plus" /></svg><span>Add Library</span>`;
    } else if (state.view === "protocols") {
      if (state.subProtocol) {
        crumb.innerHTML = `<button class="crumb-back" id="btn-back-sops"><svg class="icon"><use href="#i-back" /></svg><span>Protocols</span></button><strong>${esc(state.subProtocol.title)}</strong>`;
        if (state.subProtocol.format === "html") {
          pBtn.innerHTML = `<span>Open Full Tab ↗</span>`;
        } else {
          pBtn.innerHTML = state.currentRun ? `<span>Complete Run</span>` : `<span>Start Bench Run</span>`;
        }
      } else {
        crumb.innerHTML = `<strong>Protocols</strong>`;
        pBtn.innerHTML = `<svg class="icon"><use href="#i-plus" /></svg><span>New Protocol</span>`;
      }
    }

    const backP = $("#btn-back-projs");
    if (backP) backP.addEventListener("click", () => navigate("projects"));
    const backS = $("#btn-back-sops");
    if (backS) backS.addEventListener("click", () => navigate("protocols"));
  }

  /* =========================================================
     RENDER MAIN CANVAS
     ========================================================= */
  function renderCanvas() {
    const canvas = $("#canvas");
    if (!state.briefing) return;
    const isWide =
      state.view === "lcm" ||
      (state.view === "projects" && state.subProject && (state.projectTab === "reports" || state.projectTab === "lcm")) ||
      (state.view === "protocols" && state.subProtocol?.format === "html");
    canvas.classList.toggle("wide", Boolean(isWide));

    if (state.view === "today") renderToday(canvas);
    else if (state.view === "experiments") renderExperiments(canvas);
    else if (state.view === "projects") {
      if (state.subProject) renderProjectDetail(canvas, state.subProject);
      else renderProjectsOverview(canvas);
    } else if (state.view === "lcm") renderLcm(canvas);
    else if (state.view === "protocols") {
      if (state.subProtocol) renderProtocolRunner(canvas);
      else renderProtocolsGallery(canvas);
    }
  }

  /* --- 1. TODAY VIEW --- */
  function renderToday(canvas) {
    const b = state.briefing;
    const q = state.query.toLowerCase();
    const filteredTasks = state.tasks.filter((t) =>
      !q || `${t.title} ${t.project_slug || ""} ${t.experiment_title || ""}`.toLowerCase().includes(q)
    );
    const rnaCounts = b.rnaseq_counts || {};

    canvas.innerHTML = `
      <div class="page-hdr">
        <div>
          <h1>Today</h1>
          <p>${esc(niceDate(b.date))}${b.rolled_over_count ? ` · ${b.rolled_over_count} carried over` : ""}</p>
        </div>
      </div>

      <div class="srv-grid">
        <button type="button" class="srv-card" id="card-add-task">
          <svg class="art"><use href="#art-task" /></svg>
          <div>
            <strong>Add bench task</strong>
            <small>${b.today_tasks.length ? `${b.today_tasks.filter((t) => t.status !== "done").length} open today` : "Nothing scheduled yet"}</small>
          </div>
          <svg class="icon chev"><use href="#i-chevron" /></svg>
        </button>

        <button type="button" class="srv-card" id="card-open-lcm">
          <svg class="art"><use href="#art-scope" /></svg>
          <div>
            <strong>RNA-Seq libraries</strong>
            <small>${
              rnaCounts.total
                ? `${Number(rnaCounts.sequenced || 0).toLocaleString()} sequenced · ${Number(rnaCounts.prepped || 0).toLocaleString()} pending pool`
                : "Import or add cDNA libraries"
            }</small>
          </div>
          <svg class="icon chev"><use href="#i-chevron" /></svg>
        </button>

        <button type="button" class="srv-card" id="card-stamp-exp">
          <svg class="art"><use href="#art-exp" /></svg>
          <div>
            <strong>Schedule experiment</strong>
            <small>${state.experiments.length ? `${state.experiments.length} multi-day active` : "Stamp multi-day workflow"}</small>
          </div>
          <svg class="icon chev"><use href="#i-chevron" /></svg>
        </button>
      </div>

      ${
        b.today_events?.length
          ? `<div class="list-rows">
              ${b.today_events
                .map((ev) => {
                  const cm = EVENT_CAT_META[ev.category] || EVENT_CAT_META.event;
                  return `
                  <div class="list-row" style="cursor:pointer" data-edit-ev="${ev.id}">
                    <span class="chip ${cm.chip}">⊘ ${esc(cm.label)}</span>
                    <div class="row-main">
                      <div class="row-title">Blocked today: ${esc(ev.title)}</div>
                      <div class="row-sub">${esc(fmtEventRange(ev))}${ev.notes ? `  ·  ${esc(ev.notes)}` : ""}</div>
                    </div>
                  </div>`;
                })
                .join("")}
            </div>`
          : ""
      }

      ${
        b.active_runs.length
          ? `<div>
              <div class="section-hdr">
                <h2>Active bench runs</h2>
                <span class="section-cnt">${b.active_runs.length}</span>
              </div>
              <div class="list-rows" style="margin-top:6px">
                ${b.active_runs
                  .map(
                    (r) => `
                  <div class="list-row">
                    <span class="live-dot"></span>
                    <div class="row-main">
                      <div class="row-title">${esc(r.protocol_title)}</div>
                      <div class="row-sub">Run #${r.id} · N=${r.sample_count} samples · ${r.checked_steps.length} steps completed</div>
                    </div>
                    <button type="button" class="ghost-btn" data-resume-sop="${esc(r.protocol_slug)}">Resume</button>
                  </div>`
                  )
                  .join("")}
              </div>
            </div>`
          : ""
      }

      ${
        b.blockers.length
          ? `<div>
              <div class="section-hdr">
                <h2>Blocked projects</h2>
                <span class="section-cnt">${b.blockers.length}</span>
              </div>
              <div class="list-rows" style="margin-top:6px">
                ${b.blockers
                  .map(
                    (blk) => `
                  <div class="list-row" style="cursor:pointer" data-jump-proj="${esc(blk.slug)}">
                    <span class="chip rose">Blocked</span>
                    <div class="row-main">
                      <div class="row-title">${esc(blk.name)}</div>
                      <div class="row-sub">${esc(blk.blocker)}</div>
                    </div>
                    <svg class="icon" style="color:var(--mute)"><use href="#i-chevron" /></svg>
                  </div>`
                  )
                  .join("")}
              </div>
            </div>`
          : ""
      }

      <div>
        <div class="section-hdr">
          <h2>Tasks</h2>
          <span class="section-cnt">${filteredTasks.length}</span>
          <div class="spacer"></div>
          <div class="seg-group">
            ${[
              ["today", "Today"],
              ["week", "7 Days"],
              ["all", "All"],
            ]
              .map(
                ([k, lbl]) =>
                  `<button type="button" class="seg-btn ${state.taskScope === k ? "active" : ""}" data-scope="${k}">${lbl}</button>`
              )
              .join("")}
          </div>
        </div>

        ${
          !filteredTasks.length
            ? `<div class="empty" style="padding:26px 16px">
                <strong>No tasks in this view</strong>
                Add a task or schedule a multi-day experiment when you are ready.
              </div>`
            : `<div class="list-rows" style="margin-top:6px">
                ${filteredTasks.map((t) => renderTaskRow(t, b.date)).join("")}
              </div>`
        }
      </div>

      ${renderMonthlyCalendarHtml(b.date)}
    `;

    canvas.querySelector("#card-add-task").addEventListener("click", () => openTaskSheet());
    canvas.querySelector("#card-open-lcm").addEventListener("click", () => navigate("lcm"));
    canvas.querySelector("#card-stamp-exp").addEventListener("click", () => openStampSheet());

    canvas.querySelectorAll("[data-scope]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        state.taskScope = btn.dataset.scope;
        state.tasks = await api(`/api/tasks?scope=${state.taskScope}`);
        renderCanvas();
      })
    );

    canvas.querySelectorAll("[data-resume-sop]").forEach((btn) =>
      btn.addEventListener("click", () => loadProtocolDetail(btn.dataset.resumeSop, true))
    );
    canvas.querySelectorAll("[data-jump-proj]").forEach((row) =>
      row.addEventListener("click", () => navigate("projects", { subProject: row.dataset.jumpProj }))
    );

    bindTaskRows(canvas);
    bindMonthlyCalendar(canvas);
  }

  function renderMonthlyCalendarHtml(todayDate) {
    const y = state.calYear;
    const m = state.calMonth;
    const monthTitle = new Date(y, m, 1).toLocaleDateString(undefined, { month: "long", year: "numeric" });

    // Monday-first grid (0 = Mon .. 6 = Sun)
    const firstDow = (new Date(y, m, 1).getDay() + 6) % 7;
    const daysInMonth = new Date(y, m + 1, 0).getDate();
    const totalCells = Math.ceil((firstDow + daysInMonth) / 7) * 7;

    const byDate = new Map();
    for (const t of state.allTasks) {
      if (t.status === "skipped") continue;
      const d = t.scheduled_date;
      if (!byDate.has(d)) byDate.set(d, []);
      byDate.get(d).push(t);
    }

    let cellsHtml = "";
    for (let i = 0; i < totalCells; i++) {
      const cellDate = new Date(y, m, 1 - firstDow + i);
      const iso = `${cellDate.getFullYear()}-${String(cellDate.getMonth() + 1).padStart(2, "0")}-${String(cellDate.getDate()).padStart(2, "0")}`;
      const outside = cellDate.getMonth() !== m;
      const isToday = iso === todayDate;
      const dayEvents = eventsOnDate(iso);
      const dayTasks = byDate.get(iso) || [];
      const pills = [
        ...dayEvents.map(
          (ev) =>
            `<div class="cal-pill blocked cat-${esc(ev.category)}" title="Blocked: ${esc(ev.title)} (${esc(fmtEventRange(ev))})">⊘ ${esc(ev.title)}</div>`
        ),
        ...dayTasks.map(
          (t) =>
            `<div class="cal-pill ${t.status === "done" ? "done" : ""}" title="${esc(t.title)}">${t.start_time ? `${esc(t.start_time)} ` : ""}${esc(t.title)}</div>`
        ),
      ];
      const shown = pills.slice(0, 3);
      const extra = pills.length - shown.length;

      cellsHtml += `
        <div class="cal-cell ${outside ? "outside" : ""} ${isToday ? "is-today" : ""} ${dayEvents.length ? "is-blocked" : ""}" data-cal-date="${iso}">
          <span class="cal-day-num">${cellDate.getDate()}</span>
          ${shown.join("")}
          ${extra > 0 ? `<div class="cal-more">+${extra} more</div>` : ""}
        </div>`;
    }

    const upcomingEvents = state.events.filter((ev) => ev.end_date >= todayDate);

    return `
      <div>
        <div class="section-hdr">
          <h2>Calendar</h2>
          <span class="section-cnt">${esc(monthTitle)}</span>
          <div class="spacer"></div>
          <div style="display:flex;gap:6px;align-items:center">
            <button type="button" class="ghost-btn" id="btn-block-dates" style="padding:4px 10px;min-height:28px">+ Block Dates</button>
            <div style="display:flex;gap:4px">
              <button type="button" class="ghost-btn" data-cal-nav="prev" style="padding:4px 10px;min-height:28px">&lsaquo;</button>
              <button type="button" class="ghost-btn" data-cal-nav="today" style="padding:4px 10px;min-height:28px">Today</button>
              <button type="button" class="ghost-btn" data-cal-nav="next" style="padding:4px 10px;min-height:28px">&rsaquo;</button>
            </div>
          </div>
        </div>
        <div class="cal-card" style="margin-top:10px">
          <div class="cal-weekdays">
            <div>Mon</div><div>Tue</div><div>Wed</div><div>Thu</div><div>Fri</div><div>Sat</div><div>Sun</div>
          </div>
          <div class="cal-grid">${cellsHtml}</div>
        </div>
        ${
          upcomingEvents.length
            ? `<div class="list-rows" style="margin-top:8px">
                ${upcomingEvents
                  .map((ev) => {
                    const cm = EVENT_CAT_META[ev.category] || EVENT_CAT_META.event;
                    return `
                    <div class="list-row" data-ev-row="${ev.id}">
                      <span class="chip ${cm.chip}">⊘ ${esc(cm.label)}</span>
                      <div class="row-main">
                        <div class="row-title">${esc(ev.title)}</div>
                        <div class="row-sub">${esc(fmtEventRange(ev))}${ev.notes ? `  ·  ${esc(ev.notes)}` : ""}</div>
                      </div>
                      <div class="row-actions">
                        <button type="button" class="mini-btn" data-ev-edit="${ev.id}" title="Edit blocked dates"><svg class="icon"><use href="#i-edit" /></svg></button>
                        <button type="button" class="mini-btn" data-ev-del="${ev.id}" title="Unblock"><svg class="icon"><use href="#i-trash" /></svg></button>
                      </div>
                    </div>`;
                  })
                  .join("")}
              </div>`
            : ""
        }
      </div>`;
  }

  function bindMonthlyCalendar(canvas) {
    const blkBtn = canvas.querySelector("#btn-block-dates");
    if (blkBtn) blkBtn.addEventListener("click", () => openEventSheet());

    canvas.querySelectorAll("[data-edit-ev], [data-ev-edit]").forEach((el) =>
      el.addEventListener("click", () => {
        const eid = Number(el.dataset.editEv || el.dataset.evEdit);
        const ev = state.events.find((x) => x.id === eid);
        if (ev) openEventSheet(ev);
      })
    );
    canvas.querySelectorAll("[data-ev-del]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        await api(`/api/events/${btn.dataset.evDel}`, { method: "DELETE" });
        toast("Blocked dates removed");
        await loadAll();
      })
    );

    canvas.querySelectorAll("[data-cal-nav]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const act = btn.dataset.calNav;
        if (act === "prev") {
          state.calMonth -= 1;
          if (state.calMonth < 0) {
            state.calMonth = 11;
            state.calYear -= 1;
          }
        } else if (act === "next") {
          state.calMonth += 1;
          if (state.calMonth > 11) {
            state.calMonth = 0;
            state.calYear += 1;
          }
        } else {
          const d = new Date();
          state.calYear = d.getFullYear();
          state.calMonth = d.getMonth();
        }
        renderCanvas();
      })
    );

    canvas.querySelectorAll("[data-cal-date]").forEach((cell) =>
      cell.addEventListener("click", () => {
        const iso = cell.dataset.calDate;
        const dayEvents = eventsOnDate(iso);
        const dayTasks = state.allTasks.filter((t) => t.scheduled_date === iso);
        openSheet(
          niceDate(iso),
          `${
            dayEvents.length
              ? `<div class="list-rows">
                  ${dayEvents
                    .map((ev) => {
                      const cm = EVENT_CAT_META[ev.category] || EVENT_CAT_META.event;
                      return `
                      <div class="list-row">
                        <span class="chip ${cm.chip}">⊘ ${esc(cm.label)}</span>
                        <div class="row-main">
                          <div class="row-title">${esc(ev.title)}</div>
                          <div class="row-sub">${esc(fmtEventRange(ev))}${ev.notes ? ` · ${esc(ev.notes)}` : ""}</div>
                        </div>
                        <button type="button" class="mini-btn" data-day-ev-edit="${ev.id}" title="Edit"><svg class="icon"><use href="#i-edit" /></svg></button>
                        <button type="button" class="mini-btn" data-day-ev-del="${ev.id}" title="Unblock"><svg class="icon"><use href="#i-trash" /></svg></button>
                      </div>`;
                    })
                    .join("")}
                </div>`
              : ""
          }
          ${
            !dayTasks.length
              ? `<p>${dayEvents.length ? "No bench tasks scheduled on this blocked date." : `No tasks scheduled on ${esc(iso)}.`}</p>`
              : `<div class="list-rows">
                  ${dayTasks
                    .map(
                      (t) => `
                    <div class="list-row ${t.status === "done" ? "done" : ""}">
                      <input type="checkbox" class="row-check" data-day-chk="${t.id}" ${t.status === "done" ? "checked" : ""} />
                      <div class="row-main">
                        <div class="row-title">${esc(t.title)}</div>
                        <div class="row-sub">${t.start_time ? `${esc(t.start_time)} · ` : ""}${t.duration_min}m${t.project_slug ? ` · ${esc(t.project_slug.replace(/_/g, " "))}` : ""}</div>
                      </div>
                    </div>`
                    )
                    .join("")}
                </div>`
          }
          <div class="modal-btns">
            <button type="button" class="ghost-btn" id="cal-block-here" style="margin-right:auto">⊘ Block Dates…</button>
            <button type="button" class="primary-btn" id="cal-add-here">+ New Task on ${esc(iso)}</button>
          </div>`,
          (root) => {
            root.querySelectorAll("[data-day-ev-edit]").forEach((btn) =>
              btn.addEventListener("click", () => {
                const ev = state.events.find((x) => x.id === Number(btn.dataset.dayEvEdit));
                closeSheet();
                if (ev) openEventSheet(ev);
              })
            );
            root.querySelectorAll("[data-day-ev-del]").forEach((btn) =>
              btn.addEventListener("click", async () => {
                await api(`/api/events/${btn.dataset.dayEvDel}`, { method: "DELETE" });
                closeSheet();
                toast("Blocked dates removed");
                await loadAll();
              })
            );
            root.querySelector("#cal-block-here").addEventListener("click", () => {
              closeSheet();
              openEventSheet(null, iso);
            });
            root.querySelectorAll("[data-day-chk]").forEach((chk) =>
              chk.addEventListener("change", async () => {
                await api(`/api/tasks/${chk.dataset.dayChk}`, {
                  method: "PATCH",
                  body: { status: chk.checked ? "done" : "planned" },
                });
                closeSheet();
                await loadAll();
              })
            );
            root.querySelector("#cal-add-here").addEventListener("click", () => {
              closeSheet();
              openTaskSheet({
                title: "",
                scheduled_date: iso,
                start_time: "",
                duration_min: 60,
                project_slug: "",
                protocol_slug: "",
                notes: "",
              }, true);
            });
          }
        );
      })
    );
  }

  function renderTaskRow(t, todayDate) {
    const subParts = [];
    if (state.taskScope !== "today" && !t.rolled_over) subParts.push(niceDate(t.scheduled_date));
    if (t.start_time) subParts.push(`${t.start_time} (${t.duration_min}m)`);
    else subParts.push(`${t.duration_min}m`);
    if (t.project_slug) subParts.push(t.project_slug.replace(/_/g, " "));
    if (t.experiment_title) subParts.push(t.experiment_title);
    if (t.rolled_over) subParts.push(`Carried over from ${t.scheduled_date}`);

    const conflicts = t.status !== "done" && t.status !== "skipped" ? eventsOnDate(t.scheduled_date) : [];
    return `
      <div class="list-row ${t.status === "done" ? "done" : ""}" data-tid="${t.id}">
        <input type="checkbox" class="row-check" data-tact="toggle" ${t.status === "done" ? "checked" : ""} />
        <div class="row-main">
          <div class="row-title">${esc(t.title)}</div>
          <div class="row-sub">${esc(subParts.join("  ·  "))}</div>
        </div>
        ${conflicts.length ? `<span class="chip rose" title="Blocked: ${esc(conflicts.map((c) => c.title).join(", "))}">⊘ Blocked</span>` : ""}
        ${t.rolled_over ? `<span class="chip amber">Carried over</span>` : ""}
        <div class="row-actions">
          ${t.protocol_slug ? `<button type="button" class="ghost-btn" data-tact="sop" data-sop="${esc(t.protocol_slug)}">Open SOP</button>` : ""}
          <button type="button" class="mini-btn" data-tact="edit" title="Edit task"><svg class="icon"><use href="#i-edit" /></svg></button>
          <button type="button" class="mini-btn" data-tact="del" title="Delete"><svg class="icon"><use href="#i-trash" /></svg></button>
        </div>
      </div>`;
  }

  function bindTaskRows(root) {
    root.querySelectorAll("[data-tid]").forEach((row) => {
      row.addEventListener("click", async (e) => {
        const actEl = e.target.closest("[data-tact]");
        if (!actEl) return;
        const tid = Number(row.dataset.tid);
        const task = state.tasks.find((x) => x.id === tid);
        if (!task) return;
        const act = actEl.dataset.tact;
        if (act === "toggle") {
          await api(`/api/tasks/${tid}`, {
            method: "PATCH",
            body: { status: actEl.checked ? "done" : "planned" },
          });
          await loadAll();
        } else if (act === "sop") {
          const slug = actEl.dataset.sop;
          await loadProtocolDetail(slug, true);
          if (!state.currentRun) {
            state.currentRun = await api("/api/runs", {
              method: "POST",
              body: {
                protocol_slug: slug,
                task_id: task.id,
                experiment_id: task.experiment_id,
                project_slug: task.project_slug,
                batch_id: task.experiment_batch || "",
              },
            });
            await loadAll();
          }
        } else if (act === "edit") {
          openTaskSheet(task);
        } else if (act === "del") {
          await api(`/api/tasks/${tid}`, { method: "DELETE" });
          toast("Task removed");
          await loadAll();
        }
      });
    });
  }

  /* --- 2. EXPERIMENTS VIEW --- */
  function renderExperiments(canvas) {
    const q = state.query.toLowerCase();
    const exps = state.experiments.filter(
      (e) => !q || `${e.title} ${e.project_slug || ""} ${e.batch_id || ""}`.toLowerCase().includes(q)
    );
    const tok = state.icsToken ? `?token=${encodeURIComponent(state.icsToken)}` : "";

    canvas.innerHTML = `
      <div class="page-hdr">
        <div>
          <h1>Experiments</h1>
          <p>Multi-day workflows stamped onto your schedule</p>
        </div>
        <button type="button" class="ghost-btn" id="btn-tpl-sheet">Workflow Templates (${state.templates.length})</button>
      </div>

      ${
        !exps.length
          ? `<div class="empty">
              <strong>No active multi-day experiments</strong>
              Click "New Experiment" in the top bar to schedule a multi-day workflow.
            </div>`
          : `<div style="display:flex;flex-direction:column;gap:14px">
              ${exps
                .map((e) => {
                  const done = e.tasks.filter((t) => t.status === "done").length;
                  return `
                  <div class="proj-card" style="cursor:default" data-eid="${e.id}">
                    <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
                      <div style="flex:1;min-width:200px">
                        <strong style="font-size:16px">${esc(e.title)}</strong>
                        <div class="row-sub">
                          ${e.project_slug ? `${esc(e.project_slug.replace(/_/g, " "))}  ·  ` : ""}
                          ${e.batch_id ? `Batch ${esc(e.batch_id)}  ·  ` : ""}
                          ${done} of ${e.tasks.length} steps complete
                        </div>
                      </div>
                      <button type="button" class="ghost-btn" data-eact="back" title="Shift open steps -1 day">−1 day</button>
                      <button type="button" class="ghost-btn" data-eact="fwd" title="Shift open steps +1 day">+1 day</button>
                      <a class="ghost-btn" href="/api/experiments/${e.id}/calendar.ics${tok}" download style="text-decoration:none">.ics</a>
                      <button type="button" class="mini-btn" data-eact="del" title="Delete experiment"><svg class="icon"><use href="#i-trash" /></svg></button>
                    </div>
                    <div class="list-rows" style="border-top:1px solid var(--line);padding-top:8px">
                      ${e.tasks
                        .map(
                          (t) => {
                            const tConf = t.status !== "done" && t.status !== "skipped" ? eventsOnDate(t.scheduled_date) : [];
                            return `
                        <div class="list-row ${t.status === "done" ? "done" : ""}" data-etask="${t.id}">
                          <input type="checkbox" class="row-check" ${t.status === "done" ? "checked" : ""} />
                          <div class="row-main">
                            <div class="row-title">${esc(t.title)}</div>
                            <div class="row-sub">${esc(niceDate(t.scheduled_date))}${t.start_time ? ` · ${esc(t.start_time)}` : ""} · ${t.duration_min}m</div>
                          </div>
                          ${tConf.length ? `<span class="chip rose" title="Blocked: ${esc(tConf.map((c) => c.title).join(", "))}">⊘ ${esc(tConf[0].title)}</span>` : ""}
                        </div>`;
                          }
                        )
                        .join("")}
                    </div>
                  </div>`;
                })
                .join("")}
            </div>`
      }
    `;

    canvas.querySelector("#btn-tpl-sheet").addEventListener("click", openTemplatesSheet);

    canvas.querySelectorAll("[data-eid]").forEach((card) => {
      const eid = Number(card.dataset.eid);
      card.addEventListener("click", async (e) => {
        const ebtn = e.target.closest("[data-eact]");
        if (ebtn) {
          const act = ebtn.dataset.eact;
          if (act === "back" || act === "fwd") {
            await api(`/api/experiments/${eid}/shift`, {
              method: "POST",
              body: { delta_days: act === "fwd" ? 1 : -1 },
            });
            toast(`Shifted open steps ${act === "fwd" ? "+1" : "−1"} day`);
            await loadAll();
          } else if (act === "del") {
            openConfirmSheet("Delete experiment?", "This removes the experiment and its scheduled steps.", async () => {
              await api(`/api/experiments/${eid}`, { method: "DELETE" });
              await loadAll();
            });
          }
          return;
        }
        const chk = e.target.closest(".row-check");
        if (chk) {
          const tid = Number(chk.closest("[data-etask]").dataset.etask);
          await api(`/api/tasks/${tid}`, {
            method: "PATCH",
            body: { status: chk.checked ? "done" : "planned" },
          });
          await loadAll();
        }
      });
    });
  }

  /* --- 3. PROJECTS OVERVIEW (Name + Last Updated Only) & 5-TAB WORKSPACE --- */
  function renderMarkdownLite(mdText) {
    if (!mdText) return `<p class="muted">No content available.</p>`;
    const lines = mdText.split(/\r?\n/);
    let html = `<div class="md-doc">`;
    let i = 0;
    while (i < lines.length) {
      const raw = lines[i];
      const s = raw.trim();
      if (!s) {
        i++;
        continue;
      }
      if (s.startsWith("```")) {
        i++;
        const codeLines = [];
        while (i < lines.length && !lines[i].trim().startsWith("```")) {
          codeLines.push(lines[i]);
          i++;
        }
        i++;
        html += `<pre>${esc(codeLines.join("\n"))}</pre>`;
        continue;
      }
      if (s.startsWith("#")) {
        const lvl = Math.min(4, s.length - s.replace(/^#+/, "").length);
        const txt = s.replace(/^#+\s*/, "");
        html += `<h${Math.max(2, lvl)} style="margin-top:8px">${esc(txt)}</h${Math.max(2, lvl)}>`;
        i++;
        continue;
      }
      if (s.includes("|") && i + 1 < lines.length && /^\s*\|?[\s:\-]+\|[\s:\-|]+$/.test(lines[i + 1])) {
        const parseRow = (ln) => ln.trim().replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const hdrs = parseRow(s);
        i += 2;
        const trows = [];
        while (i < lines.length && lines[i].trim().includes("|")) {
          trows.push(parseRow(lines[i]));
          i++;
        }
        html += `<div class="sop-calc-card"><table class="clean-table">
          <thead><tr>${hdrs.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
          <tbody>${trows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody>
        </table></div>`;
        continue;
      }
      if (/^[-*+]\s+/.test(s)) {
        const items = [];
        while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) {
          items.push(lines[i].trim().replace(/^[-*+]\s+/, ""));
          i++;
        }
        html += `<ul style="margin:2px 0 2px 18px;padding:0">${items.map((it) => `<li>${esc(it)}</li>`).join("")}</ul>`;
        continue;
      }
      html += `<p style="color:var(--text);font-size:13.5px">${esc(s)}</p>`;
      i++;
    }
    html += `</div>`;
    return html;
  }

  function renderProjectsOverview(canvas) {
    const q = state.query.toLowerCase();
    const list = state.projects.filter(
      (p) => !q || `${p.name} ${p.slug}`.toLowerCase().includes(q)
    );

    canvas.innerHTML = `
      <div class="page-hdr">
        <div>
          <h1>Projects</h1>
          <p>${activeProjects().length} workspaces</p>
        </div>
        <div style="display:flex;gap:8px;align-items:center">
          <button type="button" class="ghost-btn" id="btn-toggle-arch">${state.showArchived ? "Hide archived" : "Show archived"}</button>
          <button type="button" class="ghost-btn" id="btn-add-proj">+ Custom</button>
        </div>
      </div>

      ${
        !list.length
          ? `<div class="empty"><strong>No projects found</strong>Click "Sync Workspace" in the top bar.</div>`
          : `<div class="list-rows">
              ${list
                .map((p) => {
                  const ts = p.last_updated || (p.synced_at ? p.synced_at.slice(0, 10) : "—");
                  return `
                  <div class="list-row" style="cursor:pointer;padding:13px 12px" data-pcard="${esc(p.slug)}">
                    <svg class="art" style="width:32px;height:32px"><use href="#art-folder" /></svg>
                    <div class="row-main">
                      <div class="row-title" style="font-size:15px">${esc(p.name)}</div>
                    </div>
                    ${p.archived ? `<span class="chip">Archived</span>` : ""}
                    <span class="muted" style="font-variant-numeric:tabular-nums">Last updated ${esc(ts)}</span>
                    <svg class="icon" style="color:var(--mute)"><use href="#i-chevron" /></svg>
                  </div>`;
                })
                .join("")}
            </div>`
      }
    `;

    canvas.querySelector("#btn-toggle-arch").addEventListener("click", async () => {
      state.showArchived = !state.showArchived;
      await loadAll();
    });
    canvas.querySelector("#btn-add-proj").addEventListener("click", openNewProjectSheet);
    canvas.querySelectorAll("[data-pcard]").forEach((el) =>
      el.addEventListener("click", () => navigate("projects", { subProject: el.dataset.pcard }))
    );
  }

  function renderProjectDetail(canvas, slug) {
    const p = state.projects.find((x) => x.slug === slug);
    if (!p) {
      navigate("projects");
      return;
    }
    const f = p.funnel;
    const reports = p.reports || [];
    const hiddenReports = p.hidden_reports || [];
    const inputs = p.inputs || { external_cohorts: [] };
    const ext = inputs.external_cohorts || [];
    const cl = p.changelog || [];
    const tab = state.projectTab === "inputs" ? "external" : (state.projectTab || "overview");
    const ts = p.last_updated || (p.synced_at ? p.synced_at.slice(0, 10) : "");

    const tabs = [
      ["overview", "Overview", ""],
      ["lcm", "RNA-Seq (Internal)", f.libraries_total ? `${f.libraries_total.toLocaleString()}` : ""],
      ["external", "External Cohort", ext.length ? `${ext.length}` : ""],
      ["reports", "Reports", reports.length ? `${reports.length}` : ""],
      ["changelog", "Log", cl.length ? `${cl.length}` : ""],
    ];

    let tabBody = "";

    if (tab === "overview") {
      const projTasks = state.allTasks.filter((t) => t.project_slug === p.slug && t.status !== "skipped");
      tabBody = `
        ${p.blocker ? `<div class="list-row" style="background:var(--error-tint);margin:0"><span class="chip rose">Blocker</span><div class="row-main"><div class="row-title">${esc(p.blocker)}</div></div></div>` : ""}

        <div class="funnel-boxes">
          <div class="funnel-box"><strong>${f.cases}</strong><span>Cases / Blocks</span></div>
          <div class="funnel-box"><strong>${f.dissected}</strong><span>${f.libraries_total ? "Prepped Blocks" : "Dissected"}</span></div>
          <div class="funnel-box"><strong>${f.qc_passed}</strong><span>Extracted / QC</span></div>
          <div class="funnel-box"><strong>${f.sequenced}</strong><span>Sequenced</span></div>
          <div class="funnel-box"><strong>${f.analyzed}</strong><span>Analyzed</span></div>
        </div>

        ${
          f.libraries_total
            ? `<div class="input-card" style="flex-direction:row;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:12px;padding:12px 15px">
                <div style="font-size:13px;color:var(--text)">
                  <strong>${f.libraries_total.toLocaleString()} RNA-Seq libraries</strong>
                  <span class="muted"> (${f.libraries_lcm.toLocaleString()} LCM · ${f.libraries_bulk.toLocaleString()} BULK)</span>
                  &nbsp;·&nbsp; <span class="chip rna-st-sequenced">${f.libraries_sequenced.toLocaleString()} Sequenced</span>
                  ${f.libraries_prepped ? `&nbsp;<span class="chip rna-st-prepped">${f.libraries_prepped.toLocaleString()} Pending Pool</span>` : ""}
                  ${f.libraries_hold ? `&nbsp;<span class="chip rna-st-hold">${f.libraries_hold.toLocaleString()} Hold</span>` : ""}
                  ${f.libraries_analyzed ? `&nbsp;<span class="muted">· ${f.libraries_analyzed.toLocaleString()} in analysis</span>` : ""}
                </div>
                <button type="button" class="ghost-btn" id="pd-jump-rnaseq" style="min-height:30px;padding:4px 11px">Open RNA-Seq (Internal) &rarr;</button>
              </div>`
            : ""
        }

        <div class="list-rows">
          <div class="list-row">
            <div class="row-main">
              <div class="row-sub">Current milestone</div>
              <div class="row-title">${p.milestone ? esc(p.milestone) : "Not set — click Edit Progress in the top right"}</div>
            </div>
          </div>
          <div class="list-row">
            <div class="row-main">
              <div class="row-sub">Next action</div>
              <div class="row-title">${p.next_action ? esc(p.next_action) : "Not set"}</div>
            </div>
          </div>
        </div>

        <div>
          <div class="section-hdr">
            <h2>Project tasks</h2>
            <span class="section-cnt">${projTasks.length}</span>
            <div class="spacer"></div>
            <button type="button" class="ghost-btn" id="pd-new-task">+ Task</button>
          </div>
          ${
            !projTasks.length
              ? `<p style="margin-top:8px">No bench tasks linked to ${esc(p.name)} yet.</p>`
              : `<div class="list-rows" style="margin-top:6px">${projTasks.map((t) => renderTaskRow(t, state.briefing.date)).join("")}</div>`
          }
        </div>

        <div>
          <div class="section-hdr"><h2>README</h2></div>
          <div style="margin-top:12px">${renderMarkdownLite(p.readme_full || p.readme_summary)}</div>
        </div>
      `;
    } else if (tab === "external") {
      tabBody = !ext.length
        ? `<div class="empty"><strong>No external cohorts linked</strong>No external GEO, TCGA, BioProject, or single-cell reference cohorts were detected for ${esc(p.name)}.</div>`
        : `<div>
            <div class="section-hdr">
              <h2>External &amp; Public Reference Cohorts</h2>
              <span class="section-cnt">${ext.length}</span>
            </div>
            <p class="muted" style="margin-top:4px;font-size:12.5px">Click any cohort to view its source publication, size &amp; composition, and assay technique.</p>
            <div style="display:flex;flex-wrap:wrap;gap:9px;margin-top:14px">
              ${ext
                .map(
                  (e, i) =>
                    `<button type="button" class="chip blue" data-ext-idx="${i}" style="padding:7px 12px;font-size:13px;cursor:pointer;border:1px solid var(--ring)">${esc(e.accession)}${e.samples ? ` · ${e.samples} samples` : ""}</button>`
                )
                .join("")}
            </div>
          </div>`;
    } else if (tab === "reports") {
      if (!reports.length) {
        tabBody = `<div class="empty">
          <strong>No reports shown</strong>
          ${
            hiddenReports.length
              ? `<p style="margin:6px 0 12px">${hiddenReports.length} report${hiddenReports.length > 1 ? "s are" : " is"} hidden from this list (files remain intact on disk).</p>
                 <button type="button" class="ghost-btn" id="pd-rep-hidden">Hidden (${hiddenReports.length})</button>`
              : `Run "Sync Workspace" after generating HTML or PDF reports in this project.`
          }
        </div>`;
      } else {
        const idx = Math.min(state.selectedReportIdx, reports.length - 1);
        const cur = reports[idx];
        const encodedRel = cur.rel_path.split("/").map(encodeURIComponent).join("/");
        const fileUrl = `/api/projects/${encodeURIComponent(p.slug)}/files/${encodedRel}`;
        tabBody = `
          <div class="toolbar-row">
            <select class="text-in" id="pd-report-sel" style="flex:1;max-width:520px;font-weight:550">
              ${reports
                .map(
                  (r, i) =>
                    `<option value="${i}" ${i === idx ? "selected" : ""}>${r.featured ? "★ " : ""}${esc(r.title)} — ${esc(r.category)} (${r.size_kb} KB)</option>`
                )
                .join("")}
            </select>
            <button type="button" class="ghost-btn" id="pd-rep-rename" title="Rename report in Focal">Rename</button>
            <button type="button" class="ghost-btn danger-text" id="pd-rep-remove" title="Hide report from Focal list (keeps file on disk)">Remove</button>
            ${hiddenReports.length ? `<button type="button" class="ghost-btn" id="pd-rep-hidden" title="Restore hidden reports">Hidden (${hiddenReports.length})</button>` : ""}
            <div class="spacer"></div>
            <span class="muted" style="font-size:12px"><code>${esc(cur.rel_path)}</code></span>
            <a class="ghost-btn" href="${fileUrl}" target="_blank" rel="noopener" style="text-decoration:none">Open Full Tab ↗</a>
          </div>
          ${
            cur.kind === "markdown"
              ? `<div id="pd-md-report" class="input-card"><p class="muted">Loading report…</p></div>`
              : `<iframe class="report-frame" src="${fileUrl}" title="${esc(cur.title)}"></iframe>`
          }
        `;
      }
    } else if (tab === "lcm") {
      tabBody = buildProjectRnaseqTabHtml(p);
    } else if (tab === "changelog") {
      tabBody = !cl.length
        ? `<div class="empty"><strong>No CHANGELOG.md entries</strong>This project does not have dated <code>## YYYY-MM-DD</code> sections yet.</div>`
        : `<div class="list-rows">
            ${cl
              .map(
                (c) => `
              <div class="list-row" style="align-items:flex-start;padding:13px 10px">
                <div class="row-main">
                  <div class="row-title">${c.date ? `${esc(c.date)} — ` : ""}${esc(c.title)}</div>
                  ${(c.bullets || []).map((b) => `<div style="font-size:13px;color:var(--mute);margin-top:4px">• ${esc(b)}</div>`).join("")}
                </div>
              </div>`
              )
              .join("")}
          </div>`;
    }

    canvas.innerHTML = `
      <div class="page-hdr">
        <div>
          <h1>${esc(p.name)}</h1>
          <p>${ts ? `Last updated ${esc(ts)} · ` : ""}Compartments: ${p.compartments.map((c) => `<code>${esc(c)}</code>`).join(" ")}</p>
        </div>
        <div style="display:flex;gap:8px">
          <button type="button" class="ghost-btn" id="pd-arch">${p.archived ? "Restore" : "Archive"}</button>
        </div>
      </div>

      <div class="subtabs" role="tablist">
        ${tabs
          .map(
            ([k, lbl, cnt]) =>
              `<button type="button" class="subtab ${tab === k ? "active" : ""}" data-ptab="${k}">${esc(lbl)}${cnt ? ` <span class="muted">(${esc(cnt)})</span>` : ""}</button>`
          )
          .join("")}
      </div>

      ${tabBody}
    `;

    canvas.querySelectorAll("[data-ptab]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        state.projectTab = btn.dataset.ptab;
        if (state.projectTab === "lcm") await loadProjectRnaseq(p.slug);
        renderCanvas();
      })
    );

    canvas.querySelector("#pd-arch").addEventListener("click", async () => {
      await api(`/api/projects/${encodeURIComponent(p.slug)}`, {
        method: "PATCH",
        body: { archived: !p.archived },
      });
      toast(p.archived ? "Project restored" : "Project archived");
      await loadAll();
    });

    if (tab === "overview") {
      bindTaskRows(canvas);
      canvas.querySelector("#pd-jump-rnaseq")?.addEventListener("click", async () => {
        state.projectTab = "lcm";
        await loadProjectRnaseq(p.slug);
        renderCanvas();
      });
      canvas.querySelector("#pd-new-task")?.addEventListener("click", () =>
        openTaskSheet(
          {
            title: "",
            scheduled_date: todayIso(),
            start_time: "",
            duration_min: 60,
            project_slug: p.slug,
            protocol_slug: "",
            notes: "",
          },
          true
        )
      );
    } else if (tab === "external") {
      canvas.querySelectorAll("[data-ext-idx]").forEach((btn) =>
        btn.addEventListener("click", () => {
          const cohort = ext[Number(btn.dataset.extIdx)];
          if (!cohort) return;
          openSheet(
            cohort.accession,
            `<div class="list-rows">
              <div class="list-row" style="align-items:flex-start">
                <div class="row-main">
                  <div class="row-sub">Paper</div>
                  <div class="row-title" style="white-space:normal;line-height:1.45">${esc(cohort.paper || "Public reference dataset")}</div>
                </div>
              </div>
              <div class="list-row" style="align-items:flex-start">
                <div class="row-main">
                  <div class="row-sub">Cohort Size &amp; Composition</div>
                  <div class="row-title" style="white-space:normal;line-height:1.45">${esc(cohort.composition || (cohort.samples ? `${cohort.samples} samples` : "Not specified"))}</div>
                </div>
              </div>
              <div class="list-row" style="align-items:flex-start">
                <div class="row-main">
                  <div class="row-sub">Technique</div>
                  <div class="row-title" style="white-space:normal">${esc(cohort.technique || "Transcriptomics")}</div>
                </div>
              </div>
            </div>
            <div class="modal-btns">
              <button type="button" class="primary-btn" id="ext-close">Close</button>
            </div>`,
            (root) => {
              root.querySelector("#ext-close").addEventListener("click", closeSheet);
            }
          );
        })
      );
    } else if (tab === "reports") {
      const openHiddenSheet = () => {
        openSheet(
          `Hidden Reports (${hiddenReports.length})`,
          `<p class="muted" style="font-size:12.5px">These reports are hidden from Focal's dropdown only; the files remain untouched on your server.</p>
           <div class="list-rows">
             ${hiddenReports
               .map(
                 (hr) => `
               <div class="list-row">
                 <div class="row-main">
                   <div class="row-title">${esc(hr.title)}</div>
                   <div class="row-sub"><code>${esc(hr.rel_path)}</code></div>
                 </div>
                 <button type="button" class="ghost-btn" data-restore-rep="${esc(hr.rel_path)}">Restore</button>
               </div>`
               )
               .join("")}
           </div>`,
          (root) => {
            root.querySelectorAll("[data-restore-rep]").forEach((btn) =>
              btn.addEventListener("click", async () => {
                await api(`/api/projects/${encodeURIComponent(p.slug)}/reports`, {
                  method: "PATCH",
                  body: { action: "restore", rel_path: btn.dataset.restoreRep },
                });
                closeSheet();
                toast("Report restored");
                await loadAll();
              })
            );
          }
        );
      };
      canvas.querySelector("#pd-rep-hidden")?.addEventListener("click", openHiddenSheet);

      if (reports.length) {
        const sel = canvas.querySelector("#pd-report-sel");
        sel?.addEventListener("change", () => {
          state.selectedReportIdx = Number(sel.value);
          renderCanvas();
        });
        const cur = reports[Math.min(state.selectedReportIdx, reports.length - 1)];

        canvas.querySelector("#pd-rep-rename")?.addEventListener("click", () => {
          openSheet(
            "Rename Report",
            `<form id="f-rep-ren" class="modal-body">
              <label class="field">Display Title
                <input type="text" id="rr-title" value="${esc(cur.title)}" required autofocus />
              </label>
              <div class="muted" style="font-size:12px">File on server (unchanged): <code>${esc(cur.rel_path)}</code></div>
              <div class="modal-btns">
                ${cur.original_title ? `<button type="button" class="ghost-btn" id="rr-reset" style="margin-right:auto">Reset Original</button>` : ""}
                <button type="button" class="ghost-btn" id="rr-cancel">Cancel</button>
                <button type="submit" class="primary-btn">Save</button>
              </div>
            </form>`,
            (root) => {
              root.querySelector("#rr-cancel").addEventListener("click", closeSheet);
              root.querySelector("#rr-reset")?.addEventListener("click", async () => {
                await api(`/api/projects/${encodeURIComponent(p.slug)}/reports`, {
                  method: "PATCH",
                  body: { action: "rename", rel_path: cur.rel_path, title: "" },
                });
                closeSheet();
                toast("Restored original report title");
                await loadAll();
              });
              root.querySelector("#f-rep-ren").addEventListener("submit", async (e) => {
                e.preventDefault();
                await api(`/api/projects/${encodeURIComponent(p.slug)}/reports`, {
                  method: "PATCH",
                  body: { action: "rename", rel_path: cur.rel_path, title: root.querySelector("#rr-title").value },
                });
                closeSheet();
                toast("Report renamed");
                await loadAll();
              });
            }
          );
        });

        canvas.querySelector("#pd-rep-remove")?.addEventListener("click", () => {
          openConfirmSheet(
            "Remove report from list?",
            `"${cur.title}" will be removed from Focal's Reports list. Your file on disk (${cur.rel_path}) is not deleted and can be restored anytime.`,
            async () => {
              await api(`/api/projects/${encodeURIComponent(p.slug)}/reports`, {
                method: "PATCH",
                body: { action: "remove", rel_path: cur.rel_path },
              });
              state.selectedReportIdx = Math.max(0, state.selectedReportIdx - 1);
              toast("Report removed from list");
              await loadAll();
            }
          );
        });

        if (cur.kind === "markdown") {
          const encodedRel = cur.rel_path.split("/").map(encodeURIComponent).join("/");
          api(`/api/projects/${encodeURIComponent(p.slug)}/files/${encodedRel}`).then((txt) => {
            const box = canvas.querySelector("#pd-md-report");
            if (box) box.innerHTML = renderMarkdownLite(txt);
          });
        }
      }
    } else if (tab === "lcm") {
      bindProjectRnaseqTabControls(canvas, p);
    }
  }

  function buildProjectRnaseqTabHtml(proj) {
    const sum = state.projectRnaSummary || {
      cohort_counts: [],
      overview: {
        total: { blocks: 0, prepared: 0, sequenced: 0, unsequenced: 0, pending_pool: 0, hold: 0, in_analysis: 0 },
        lcm: { blocks: 0, complete_blocks: 0, incomplete_blocks: 0, prepared: 0, sequenced: 0, unsequenced: 0, pending_pool: 0, hold: 0, in_analysis: 0 },
        bulk: { blocks: 0, prepared: 0, sequenced: 0, unsequenced: 0, pending_pool: 0, hold: 0, in_analysis: 0 },
      },
      compartments: [],
      lcm_blocks: [],
      bulk_libraries: [],
    };
    const ov = sum.overview;
    const lcmOv = ov.lcm;
    const bulkOv = ov.bulk;
    const totOv = ov.total;
    const cohortCounts = sum.cohort_counts || [];
    const activeCohort = state.projectRnaCohort;
    const activeType = state.projectRnaType;
    const lcmView = state.projectRnaLcmView || "blocks";

    const blkCsvQs = new URLSearchParams();
    if (activeCohort) blkCsvQs.set("cohort", activeCohort);
    if (state.icsToken) blkCsvQs.set("token", state.icsToken);

    const libCsvQs = new URLSearchParams({ project_slug: proj.slug });
    if (activeType) libCsvQs.set("lib_type", activeType);
    if (activeCohort) libCsvQs.set("cohort", activeCohort);
    if (state.projectRnaStatus) libCsvQs.set("status_filter", state.projectRnaStatus);
    if (state.projectRnaComp) libCsvQs.set("compartment", state.projectRnaComp);
    if (state.query) libCsvQs.set("search", state.query);
    if (state.icsToken) libCsvQs.set("token", state.icsToken);

    const fmtPct = (num, den) => (den > 0 ? `${Math.round((num / den) * 100)}%` : "—");
    const fmtUnseqDetail = (s) => {
      if (!s.unsequenced) return `<span class="muted">0</span>`;
      const parts = [];
      if (s.pending_pool) parts.push(`${s.pending_pool.toLocaleString()} pending pool`);
      if (s.hold) parts.push(`${s.hold.toLocaleString()} hold`);
      return `<strong>${s.unsequenced.toLocaleString()}</strong>${parts.length ? ` <span class="muted">(${esc(parts.join(" · "))})</span>` : ""}`;
    };

    const renderOvRow = (title, sub, s, isLcm = false, isTotal = false) => `
      <tr class="${isTotal ? "ov-total-row" : ""}">
        <td>
          <strong>${esc(title)}</strong>
          ${sub ? `<span class="muted" style="margin-left:6px;font-weight:400">${esc(sub)}</span>` : ""}
        </td>
        <td class="rna-num">
          ${s.blocks.toLocaleString()}
          ${
            isLcm && s.blocks > 0
              ? ` <span class="chip ${s.complete_blocks === s.blocks ? "rna-st-sequenced" : ""}" id="ov-lcm-comp-chip" style="margin-left:6px">${(s.complete_blocks || 0).toLocaleString()} / ${s.blocks.toLocaleString()} complete</span>`
              : ""
          }
        </td>
        <td class="rna-num"><strong>${s.prepared.toLocaleString()}</strong></td>
        <td class="rna-num">
          <span class="chip rna-st-sequenced"><strong>${s.sequenced.toLocaleString()}</strong></span>
          ${s.prepared > 0 ? `<span class="muted" style="margin-left:4px;font-size:12px">(${fmtPct(s.sequenced, s.prepared)})</span>` : ""}
        </td>
        <td class="rna-num">${fmtUnseqDetail(s)}</td>
        <td class="rna-num">
          <span class="chip ${s.in_analysis > 0 ? "mint" : ""}"><strong>${s.in_analysis.toLocaleString()}</strong></span>
          ${s.sequenced > 0 ? `<span class="muted" style="margin-left:4px;font-size:12px">(${fmtPct(s.in_analysis, s.sequenced)} of seq)</span>` : ""}
        </td>
      </tr>
    `;

    // Build inner body for LCM (Block Summary vs Individual Libraries) or BULK
    let detailBody = "";
    if (totOv.prepared === 0) {
      detailBody = `
        <div class="empty">
          <strong>No RNA-Seq libraries recorded for ${esc(proj.name)}</strong>
          Click <strong>Import XLSX / CSV</strong> or <strong>+ Add Library</strong> above to add cDNA libraries.
        </div>
      `;
    } else if (activeType === "LCM" && lcmView === "blocks") {
      const allBlocks = sum.lcm_blocks || [];
      const completeCnt = allBlocks.filter((b) => b.dissection_complete).length;
      const incompleteCnt = allBlocks.length - completeCnt;
      const zeroUsableCnt = allBlocks.filter((b) => b.in_analysis === 0).length;
      const q = (state.query || "").toLowerCase();

      const filteredBlocks = allBlocks.filter((b) => {
        if (state.projectRnaBlockFilter === "incomplete" && b.dissection_complete) return false;
        if (state.projectRnaBlockFilter === "complete" && !b.dissection_complete) return false;
        if (state.projectRnaBlockFilter === "zero_usable" && b.in_analysis > 0) return false;
        if (q) {
          const hay = [
            b.block_id,
            b.cohort,
            String(b.block_year || ""),
            b.remark,
            ...b.compartments.map((c) => c.compartment),
            ...b.libraries.map((l) => `${l.sample_id} ${l.batch_no} ${l.pooling_date} ${l.notes}`),
          ]
            .join(" ")
            .toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      });

      const blockRowsHtml = filteredBlocks
        .map((blk) => {
          const isExp = state.projectExpandedBlocks.has(blk.block_id);
          const metaParts = [];
          if (blk.cohort) metaParts.push(blk.cohort);
          if (blk.block_year != null) metaParts.push(String(blk.block_year));

          const compPills = blk.compartments
            .map((c) => {
              const cls = compartmentColorClass(c.compartment);
              const hasAna = c.in_analysis > 0;
              const ratio = hasAna
                ? c.prepared !== c.in_analysis
                  ? `${c.in_analysis}/${c.prepared}`
                  : `${c.in_analysis}`
                : `0/${c.prepared}`;
              const tip = `${c.compartment}: ${c.in_analysis} used in downstream analysis (${c.prepared} prepped, ${c.sequenced} sequenced)`;
              return `<span class="comp-pill ${cls} ${hasAna ? "" : "zero-ana"}" title="${esc(tip)}">
                <span class="comp-dot"></span>${esc(c.compartment)} &middot; ${esc(ratio)}
              </span>`;
            })
            .join("");

          let subDrawer = "";
          if (isExp) {
            const subRows = blk.libraries
              .map((lib) => {
                const stMeta = RNASEQ_STATUS_META[lib.status] || RNASEQ_STATUS_META.prepped;
                const cCls = compartmentColorClass(lib.compartment);
                const qc = [];
                if (lib.qpcr_nm != null) qc.push(`${Number(lib.qpcr_nm).toFixed(1)} nM`);
                if (lib.ts4200_pct != null) qc.push(`${Number(lib.ts4200_pct).toFixed(0)}%`);
                if (lib.fragment_bp != null) qc.push(`${Math.round(Number(lib.fragment_bp))} bp`);
                const rds = fmtReads(lib.sequenced_reads);
                return `<tr data-proj-lib-id="${lib.id}" style="cursor:pointer">
                  <td><span class="comp-pill ${cCls}"><span class="comp-dot"></span>${esc(lib.compartment)}</span></td>
                  <td class="rna-sid">${esc(lib.sample_id)}</td>
                  <td class="rna-num muted">${lib.batch_no ? `B${esc(lib.batch_no)}` : "—"}${lib.prep_date ? ` · ${esc(lib.prep_date)}` : ""}</td>
                  <td class="rna-num muted">${qc.length ? esc(qc.join(" · ")) : "—"}</td>
                  <td class="rna-num">${lib.pooling_date ? esc(lib.pooling_date) : "—"}${rds ? ` <span class="muted">· ${esc(rds)}</span>` : ""}</td>
                  <td><span class="chip ${stMeta.cls}">${esc(stMeta.shortLabel)}</span></td>
                  <td>${
                    lib.in_analysis
                      ? `<span class="chip mint">Used in Analysis</span>`
                      : `<span class="muted" style="font-size:12px">${lib.status === "sequenced" ? "Excluded (QC)" : "—"}</span>`
                  }</td>
                </tr>`;
              })
              .join("");

            subDrawer = `<tr class="blk-sub-drawer">
              <td colspan="5">
                <div class="blk-sub-inner">
                  <table class="clean-table" style="font-size:12.5px;background:var(--paper);border:1px solid var(--line);border-radius:9px;overflow:hidden">
                    <thead>
                      <tr>
                        <th>Compartment</th>
                        <th>Sample ID</th>
                        <th>Batch / Prep</th>
                        <th>QC Metrics</th>
                        <th>Pooling / Depth</th>
                        <th>Status</th>
                        <th>Downstream Analysis</th>
                      </tr>
                    </thead>
                    <tbody>${subRows}</tbody>
                  </table>
                </div>
              </td>
            </tr>`;
          }

          return `<tr class="blk-row ${blk.dissection_complete ? "is-complete" : ""}" data-blk-row="${esc(blk.block_id)}">
            <td style="width:64px;text-align:center">
              <input
                type="checkbox"
                class="blk-check"
                data-blk-chk="${esc(blk.block_id)}"
                ${blk.dissection_complete ? "checked" : ""}
                title="Mark LCM dissection complete for ${esc(blk.block_id)}"
              />
            </td>
            <td>
              <button type="button" class="blk-expand-btn" data-blk-exp="${esc(blk.block_id)}" title="Click to inspect individual libraries on ${esc(blk.block_id)}">
                <span class="blk-caret">${isExp ? "&#9662;" : "&#9656;"}</span>
                <span class="rna-block-cell">${esc(blk.block_id)}</span>
              </button>
              ${metaParts.length ? `<div class="row-sub" style="padding-left:18px;font-size:11.5px">${esc(metaParts.join(" · "))}</div>` : ""}
            </td>
            <td class="rna-num">
              <strong>${blk.prepared}</strong> <span class="muted">prep &middot; ${blk.sequenced} seq${blk.unsequenced ? ` &middot; ${blk.unsequenced} unseq` : ""}</span>
            </td>
            <td>
              <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
                <span class="chip ${blk.in_analysis > 0 ? "mint" : "rna-st-hold"}" style="min-width:74px;justify-content:center;font-variant-numeric:tabular-nums">
                  <strong>${blk.in_analysis}</strong>&nbsp;/ ${blk.prepared} used
                </span>
                ${compPills}
              </div>
            </td>
            <td style="width:28%;min-width:200px">
              <input
                type="text"
                class="blk-remark-in"
                data-blk-rem="${esc(blk.block_id)}"
                value="${esc(blk.remark)}"
                placeholder="Add block remark…"
              />
            </td>
          </tr>${subDrawer}`;
        })
        .join("");

      detailBody = `
        <div class="toolbar-row" style="justify-content:space-between">
          <div class="seg-group" id="blk-filter-group">
            <button type="button" class="seg-btn ${state.projectRnaBlockFilter === "" ? "active" : ""}" data-blk-flt="" id="flt-blk-all">All Blocks (${allBlocks.length})</button>
            <button type="button" class="seg-btn ${state.projectRnaBlockFilter === "incomplete" ? "active" : ""}" data-blk-flt="incomplete" id="flt-blk-inc">Incomplete (${incompleteCnt})</button>
            <button type="button" class="seg-btn ${state.projectRnaBlockFilter === "complete" ? "active" : ""}" data-blk-flt="complete" id="flt-blk-cmp">Complete (${completeCnt})</button>
            ${
              zeroUsableCnt > 0
                ? `<button type="button" class="seg-btn ${state.projectRnaBlockFilter === "zero_usable" ? "active" : ""}" data-blk-flt="zero_usable">0 Usable (${zeroUsableCnt})</button>`
                : ""
            }
          </div>
          <span class="muted" style="font-size:12px">Click any Block ID (&rsaquo;) to inspect individual libraries &middot; Checkboxes &amp; remarks save automatically</span>
        </div>

        ${
          !filteredBlocks.length
            ? `<div class="empty">
                <strong>No LCM blocks match this filter</strong>
                ${
                  lcmOv.prepared === 0 && bulkOv.prepared > 0
                    ? `<div>This project has <strong>${bulkOv.prepared.toLocaleString()} BULK</strong> libraries.</div>
                       <div style="margin-top:10px"><button type="button" class="ghost-btn" data-proj-rna-type="BULK">Switch to BULK</button></div>`
                    : `Adjust the block completion filter or search query above.`
                }
              </div>`
            : `<div class="table-card">
                <table class="rna-blk-table">
                  <thead>
                    <tr>
                      <th style="text-align:center">Complete</th>
                      <th>Block ID</th>
                      <th>Prepared / Sequenced</th>
                      <th>Used in Downstream Analysis (by Compartment)</th>
                      <th>Remark</th>
                    </tr>
                  </thead>
                  <tbody>${blockRowsHtml}</tbody>
                </table>
              </div>`
        }
      `;
    } else {
      // Individual library table (for BULK or when user toggles LCM -> Individual Libraries)
      detailBody = buildRnaseqEmbeddedLibrariesHtml(state.projectRnaseq, proj.slug);
    }

    return `
      <div class="rna-stack">
        <!-- Top Cohort Selector (if multi-cohort) & Actions -->
        <div class="toolbar-row" style="justify-content:space-between">
          ${
            cohortCounts.length
              ? `<div class="seg-group">
                  <button type="button" class="seg-btn ${!activeCohort ? "active" : ""}" data-proj-cohort="">All Cohorts (${cohortCounts.reduce((a, c) => a + c.count, 0).toLocaleString()})</button>
                  ${cohortCounts
                    .map(
                      (c) =>
                        `<button type="button" class="seg-btn ${activeCohort === c.cohort ? "active" : ""}" data-proj-cohort="${esc(c.cohort)}">${esc(c.cohort)} (${c.count.toLocaleString()})</button>`
                    )
                    .join("")}
                </div>`
              : `<span class="muted">Library preparation, sequencing, downstream QC pass summary, and block dissection checklist</span>`
          }
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <button type="button" class="ghost-btn" id="btn-proj-add-rna">+ Add Library</button>
            <button type="button" class="ghost-btn" id="btn-rna-import">Import XLSX / CSV</button>
            ${
              lcmOv.blocks > 0
                ? `<a class="ghost-btn" href="/api/projects/${encodeURIComponent(proj.slug)}/rnaseq-blocks.csv?${blkCsvQs.toString()}" download style="text-decoration:none">Export Blocks CSV</a>`
                : ""
            }
            <a class="ghost-btn" href="/api/rnaseq/export.csv?${libCsvQs.toString()}" download style="text-decoration:none">Export Libraries CSV</a>
          </div>
        </div>

        <!-- Overview Table: Separated by LCM, BULK, and Total -->
        <div class="table-card">
          <table class="rna-ov-table">
            <thead>
              <tr>
                <th>Library Type</th>
                <th>Blocks</th>
                <th>Prepared</th>
                <th>Sequenced</th>
                <th>Unsequenced</th>
                <th>Passed QC &amp; Used in Analysis</th>
              </tr>
            </thead>
            <tbody>
              ${renderOvRow("LCM", "FFPE Tissue Sections", lcmOv, true, false)}
              ${renderOvRow("BULK", "Pre-isolated RNA", bulkOv, false, false)}
              ${renderOvRow("Project Total", "", totOv, false, true)}
            </tbody>
          </table>
        </div>

        <!-- LCM vs BULK Section Switch + LCM View Mode -->
        ${
          totOv.prepared > 0
            ? `<div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
                <div class="rna-type-bar" role="tablist" aria-label="Project library type">
                  <button type="button" class="rna-type-btn ${activeType === "LCM" ? "active" : ""}" data-proj-rna-type="LCM">
                    <span class="rna-type-title">
                      <strong>LCM</strong>
                      <small>${lcmOv.blocks.toLocaleString()} blocks &middot; ${lcmOv.in_analysis.toLocaleString()} in analysis</small>
                    </span>
                    <span class="rna-type-cnt">${lcmOv.prepared.toLocaleString()}</span>
                  </button>
                  <button type="button" class="rna-type-btn ${activeType === "BULK" ? "active" : ""}" data-proj-rna-type="BULK">
                    <span class="rna-type-title">
                      <strong>BULK</strong>
                      <small>${bulkOv.blocks.toLocaleString()} blocks &middot; ${bulkOv.in_analysis.toLocaleString()} in analysis</small>
                    </span>
                    <span class="rna-type-cnt">${bulkOv.prepared.toLocaleString()}</span>
                  </button>
                </div>

                ${
                  activeType === "LCM"
                    ? `<div class="seg-group">
                        <button type="button" class="seg-btn ${lcmView === "blocks" ? "active" : ""}" data-lcm-subview="blocks">Block Dissection Summary (${lcmOv.blocks.toLocaleString()})</button>
                        <button type="button" class="seg-btn ${lcmView === "libraries" ? "active" : ""}" data-lcm-subview="libraries">Individual LCM Libraries (${lcmOv.prepared.toLocaleString()})</button>
                      </div>`
                    : ""
                }
              </div>`
            : ""
        }

        ${detailBody}
      </div>
    `;
  }

  function buildRnaseqEmbeddedLibrariesHtml(rnaData, projectSlug) {
    const {
      libraries = [],
      status_counts = { all: 0, sequenced: 0, prepped: 0, hold: 0, in_analysis: 0 },
      compartment_counts = [],
    } = rnaData || {};
    const activeType = state.projectRnaType;
    const activeStatus = state.projectRnaStatus;
    const activeComp = state.projectRnaComp;

    const blockLibCounts = new Map();
    for (const lib of libraries) {
      blockLibCounts.set(lib.block_id, (blockLibCounts.get(lib.block_id) || 0) + 1);
    }

    let prevBlock = "";
    const rowsHtml = libraries
      .map((lib) => {
        const isBlockStart = lib.block_id !== prevBlock;
        prevBlock = lib.block_id;
        const bCnt = blockLibCounts.get(lib.block_id) || 1;
        const compLabel = lib.compartment || (lib.lib_type === "BULK" ? "BULK" : "ROI");
        const compCls = compartmentColorClass(compLabel);
        const stMeta = RNASEQ_STATUS_META[lib.status] || RNASEQ_STATUS_META.prepped;

        const qcParts = [];
        if (lib.qpcr_nm != null) qcParts.push(`${Number(lib.qpcr_nm).toFixed(1)} nM`);
        if (lib.ts4200_pct != null) qcParts.push(`${Number(lib.ts4200_pct).toFixed(0)}%`);
        if (lib.fragment_bp != null) qcParts.push(`${Math.round(Number(lib.fragment_bp))} bp`);
        if (activeType === "LCM" && lib.area != null) {
          const kArea = Number(lib.area) >= 1000 ? `${Math.round(Number(lib.area) / 1000)}k µm²` : `${Math.round(Number(lib.area))} µm²`;
          qcParts.push(kArea);
        }

        const prepParts = [];
        if (lib.batch_no) prepParts.push(`B${lib.batch_no}`);
        if (lib.prep_date) prepParts.push(lib.prep_date);
        if (lib.pcr_index) prepParts.push(`idx ${lib.pcr_index}`);

        const readsLabel = fmtReads(lib.sequenced_reads);
        const poolText = lib.pooling_date
          ? `${esc(lib.pooling_date)}${readsLabel ? ` <span class="muted">· ${esc(readsLabel)}</span>` : ""}`
          : readsLabel
          ? `<span class="muted">${esc(readsLabel)}</span>`
          : `<span class="muted">—</span>`;

        const meta = [lib.cohort, lib.block_year != null ? String(lib.block_year) : ""].filter(Boolean).join(" · ");

        return `<tr class="${isBlockStart ? "block-start" : ""}" data-rna-id="${lib.id}">
          <td>
            ${
              isBlockStart
                ? `<div class="rna-block-cell">${esc(lib.block_id)}${bCnt > 1 ? `<span class="rna-block-cnt">&times;${bCnt}</span>` : ""}</div>
                   ${meta ? `<div class="row-sub" style="font-size:11.5px">${esc(meta)}</div>` : ""}`
                : `<div class="rna-block-cont">&#8627; ${esc(lib.block_id)}</div>`
            }
          </td>
          <td><span class="comp-pill ${compCls}"><span class="comp-dot"></span>${esc(compLabel)}</span></td>
          <td>
            <span class="rna-sid">${esc(lib.sample_id)}</span>
            ${lib.notes ? `<div class="row-sub" style="font-size:11.5px">${esc(lib.notes)}</div>` : ""}
          </td>
          <td class="rna-num muted">${prepParts.length ? esc(prepParts.join(" · ")) : "—"}</td>
          <td class="rna-num muted">${qcParts.length ? esc(qcParts.join(" · ")) : "—"}</td>
          <td class="rna-num">${poolText}</td>
          <td><span class="chip ${stMeta.cls}">${esc(stMeta.shortLabel)}</span></td>
          <td>${
            lib.in_analysis
              ? `<span class="chip mint">Used in Analysis</span>`
              : `<span class="muted" style="font-size:12px">${lib.status === "sequenced" ? "Excluded (QC)" : "—"}</span>`
          }</td>
        </tr>`;
      })
      .join("");

    return `
      <div class="toolbar-row" style="justify-content:space-between">
        <div class="seg-group" style="flex-wrap:wrap">
          ${[
            ["", `All (${(status_counts.all || 0).toLocaleString()})`],
            ["in_analysis", `Used in Analysis (${(status_counts.in_analysis || 0).toLocaleString()})`],
            ["sequenced", `Sequenced (${(status_counts.sequenced || 0).toLocaleString()})`],
            ["prepped", `Pending Pool (${(status_counts.prepped || 0).toLocaleString()})`],
            ["hold", `Hold (${(status_counts.hold || 0).toLocaleString()})`],
          ]
            .map(
              ([k, lbl]) =>
                `<button type="button" class="seg-btn ${activeStatus === k ? "active" : ""}" data-rna-st="${k}">${esc(lbl)}</button>`
            )
            .join("")}
        </div>
        ${
          activeType === "LCM" && compartment_counts.length
            ? `<div class="rna-comp-strip">
                ${compartment_counts
                  .map((cc) => {
                    const cls = compartmentColorClass(cc.compartment);
                    const sel = activeComp === cc.compartment;
                    const dim = activeComp && !sel;
                    return `<button type="button" class="comp-pill ${cls} ${sel ? "selected" : ""} ${dim ? "dimmed" : ""}" data-rna-comp="${esc(cc.compartment)}">
                      <span class="comp-dot"></span>${esc(cc.compartment)} <span>${cc.count}</span>
                    </button>`;
                  })
                  .join("")}
              </div>`
            : ""
        }
      </div>

      ${
        !libraries.length
          ? `<div class="empty"><strong>No ${esc(activeType)} libraries match this filter</strong></div>`
          : `<div class="table-card">
              <table class="rna-table">
                <thead>
                  <tr>
                    <th>Block ID</th>
                    <th>Compartment</th>
                    <th>Sample ID</th>
                    <th>Batch / Prep</th>
                    <th>QC Metrics</th>
                    <th>Pooling / Depth</th>
                    <th>Status</th>
                    <th>Downstream Analysis</th>
                  </tr>
                </thead>
                <tbody>${rowsHtml}</tbody>
              </table>
            </div>`
      }
    `;
  }

  function bindProjectRnaseqTabControls(root, proj) {
    const sum = state.projectRnaSummary;
    const allBlocks = sum?.lcm_blocks || [];

    root.querySelector("#btn-proj-add-rna")?.addEventListener("click", () =>
      openRnaseqLibrarySheet(null, proj.slug, state.projectRnaType)
    );
    root.querySelector("#btn-rna-import")?.addEventListener("click", () =>
      openRnaseqImportSheet(proj.slug)
    );

    root.querySelectorAll("[data-proj-cohort]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        state.projectRnaCohort = btn.dataset.projCohort || "";
        state.projectRnaComp = "";
        await loadProjectRnaseq(proj.slug);
        renderCanvas();
      })
    );

    root.querySelectorAll("[data-proj-rna-type]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        state.projectRnaType = btn.dataset.projRnaType;
        state.projectRnaTypeLocked = true;
        state.projectRnaComp = "";
        state.projectRnaStatus = "";
        await loadProjectRnaseq(proj.slug);
        renderCanvas();
      })
    );

    root.querySelectorAll("[data-lcm-subview]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.projectRnaLcmView = btn.dataset.lcmSubview;
        renderCanvas();
      })
    );

    root.querySelectorAll("[data-blk-flt]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.projectRnaBlockFilter = btn.dataset.blkFlt || "";
        renderCanvas();
      })
    );

    // Expand / collapse block inline libraries
    root.querySelectorAll("[data-blk-exp]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const bid = btn.dataset.blkExp;
        if (state.projectExpandedBlocks.has(bid)) state.projectExpandedBlocks.delete(bid);
        else state.projectExpandedBlocks.add(bid);
        renderCanvas();
      })
    );

    // Click library row inside expanded block drawer
    root.querySelectorAll("[data-proj-lib-id]").forEach((tr) =>
      tr.addEventListener("click", () => {
        const lid = Number(tr.dataset.projLibId);
        for (const b of allBlocks) {
          const hit = (b.libraries || []).find((x) => x.id === lid);
          if (hit) {
            openRnaseqLibrarySheet(hit);
            return;
          }
        }
      })
    );

    // Dissection complete checkbox — instant optimistic update + persistent PUT
    root.querySelectorAll("[data-blk-chk]").forEach((chk) =>
      chk.addEventListener("change", async () => {
        const bid = chk.dataset.blkChk;
        const blk = allBlocks.find((b) => b.block_id === bid);
        if (!blk) return;
        blk.dissection_complete = chk.checked;
        const tr = chk.closest("tr");
        if (tr) tr.classList.toggle("is-complete", chk.checked);

        const compCnt = allBlocks.filter((b) => b.dissection_complete).length;
        const incCnt = allBlocks.length - compCnt;
        if (sum?.overview?.lcm) {
          sum.overview.lcm.complete_blocks = compCnt;
          sum.overview.lcm.incomplete_blocks = incCnt;
        }
        const ovChip = root.querySelector("#ov-lcm-comp-chip");
        if (ovChip) {
          ovChip.textContent = `${compCnt.toLocaleString()} / ${allBlocks.length.toLocaleString()} complete`;
          ovChip.classList.toggle("rna-st-sequenced", compCnt === allBlocks.length && allBlocks.length > 0);
        }
        const btnInc = root.querySelector("#flt-blk-inc");
        if (btnInc) btnInc.textContent = `Incomplete (${incCnt})`;
        const btnCmp = root.querySelector("#flt-blk-cmp");
        if (btnCmp) btnCmp.textContent = `Complete (${compCnt})`;

        await api("/api/rnaseq/blocks", {
          method: "PUT",
          body: { project_slug: proj.slug, block_id: bid, dissection_complete: chk.checked },
        });
        if (state.projectRnaBlockFilter === "incomplete" || state.projectRnaBlockFilter === "complete") {
          renderCanvas();
        }
      })
    );

    // Block remark input — saves automatically on change / Enter without stealing focus
    root.querySelectorAll("[data-blk-rem]").forEach((inp) => {
      const saveRemark = async () => {
        const bid = inp.dataset.blkRem;
        const blk = allBlocks.find((b) => b.block_id === bid);
        const val = inp.value.trim();
        if (!blk || blk.remark === val) return;
        blk.remark = val;
        await api("/api/rnaseq/blocks", {
          method: "PUT",
          body: { project_slug: proj.slug, block_id: bid, remark: val },
        });
        inp.classList.add("saved-flash");
        setTimeout(() => inp.classList.remove("saved-flash"), 800);
      };
      inp.addEventListener("change", saveRemark);
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          inp.blur();
        }
      });
    });

    // Bind embedded individual-libraries table controls when active
    if (state.projectRnaType === "BULK" || state.projectRnaLcmView === "libraries") {
      bindRnaseqControls(root, state.projectRnaseq, proj.slug, true);
    }
  }

  /* --- 4. RNA-SEQ LIBRARY TRACKER (LCM / BULK, Project Toggle, Block-Ordered & Color Compartments) --- */
  function buildRnaseqHtml(rnaData, projectSlug, embeddedInProject = false) {
    const {
      libraries = [],
      total_matching = 0,
      block_count = 0,
      type_counts = { LCM: 0, BULK: 0, ALL: 0 },
      project_counts = [],
      cohort_counts = [],
      status_counts = { all: 0, sequenced: 0, prepped: 0, hold: 0, in_analysis: 0 },
      compartment_counts = [],
    } = rnaData || {};

    const activeType = embeddedInProject ? state.projectRnaType : state.rnaType;
    const activeProj = embeddedInProject ? projectSlug : state.rnaProject;
    const activeCohort = embeddedInProject ? state.projectRnaCohort : state.rnaCohort;
    const activeStatus = embeddedInProject ? state.projectRnaStatus : state.rnaStatus;
    const activeComp = embeddedInProject ? state.projectRnaComp : state.rnaComp;
    const isAllProjs = !embeddedInProject && activeProj === "__ALL__";

    const qs = new URLSearchParams();
    if (activeType) qs.set("lib_type", activeType);
    if (activeProj && activeProj !== "__ALL__") qs.set("project_slug", activeProj);
    if (activeCohort) qs.set("cohort", activeCohort);
    if (activeStatus) qs.set("status_filter", activeStatus);
    if (activeComp) qs.set("compartment", activeComp);
    if (state.query) qs.set("search", state.query);
    if (state.icsToken) qs.set("token", state.icsToken);

    const summaryText =
      `${total_matching.toLocaleString()} ${total_matching === 1 ? "library" : "libraries"} across ${block_count.toLocaleString()} ${block_count === 1 ? "block" : "blocks"}` +
      ` · ${(status_counts.sequenced || 0).toLocaleString()} sequenced` +
      ` · ${(status_counts.prepped || 0).toLocaleString()} pending pool` +
      ` · ${(status_counts.hold || 0).toLocaleString()} hold`;

    const blockLibCounts = new Map();
    for (const lib of libraries) {
      const bkey = `${lib.project_slug}::${lib.block_id}`;
      blockLibCounts.set(bkey, (blockLibCounts.get(bkey) || 0) + 1);
    }

    const rowCap = isAllProjs && !state.rnaShowAll ? 500 : libraries.length;
    const shownLibs = libraries.slice(0, rowCap);
    const hiddenCount = libraries.length - shownLibs.length;
    const totalForActiveType = project_counts.reduce((acc, x) => acc + (x.count || 0), 0);

    let prevBlockKey = "";
    const rowsHtml = shownLibs
      .map((lib) => {
        const bkey = `${lib.project_slug}::${lib.block_id}`;
        const isBlockStart = bkey !== prevBlockKey;
        prevBlockKey = bkey;
        const bCnt = blockLibCounts.get(bkey) || 1;
        const compLabel = lib.compartment || (lib.lib_type === "BULK" ? "BULK" : "ROI");
        const compCls = compartmentColorClass(compLabel);
        const stMeta = RNASEQ_STATUS_META[lib.status] || RNASEQ_STATUS_META.prepped;

        const qcParts = [];
        if (lib.qpcr_nm != null) qcParts.push(`${Number(lib.qpcr_nm).toFixed(1)} nM`);
        if (lib.ts4200_pct != null) qcParts.push(`${Number(lib.ts4200_pct).toFixed(0)}%`);
        if (lib.fragment_bp != null) qcParts.push(`${Math.round(Number(lib.fragment_bp))} bp`);
        if (activeType === "LCM" && lib.area != null) {
          const kArea = Number(lib.area) >= 1000 ? `${Math.round(Number(lib.area) / 1000)}k µm²` : `${Math.round(Number(lib.area))} µm²`;
          qcParts.push(kArea);
        }

        const prepParts = [];
        if (lib.batch_no) prepParts.push(`B${lib.batch_no}`);
        if (lib.prep_date) prepParts.push(lib.prep_date);
        if (lib.pcr_index) prepParts.push(`idx ${lib.pcr_index}`);

        const readsLabel = fmtReads(lib.sequenced_reads);
        const poolText = lib.pooling_date
          ? `${esc(lib.pooling_date)}${readsLabel ? ` <span class="muted">· ${esc(readsLabel)}</span>` : ""}`
          : readsLabel
          ? `<span class="muted">${esc(readsLabel)}</span>`
          : `<span class="muted">—</span>`;

        const blockMeta = [];
        if (isAllProjs) blockMeta.push(lib.project_name || lib.project_slug.replace(/_/g, " "));
        if (lib.cohort) blockMeta.push(lib.cohort);
        if (lib.block_year != null) blockMeta.push(String(lib.block_year));

        return `<tr class="${isBlockStart ? "block-start" : ""}" data-rna-id="${lib.id}">
          <td>
            ${
              isBlockStart
                ? `<div class="rna-block-cell">${esc(lib.block_id)}${bCnt > 1 ? `<span class="rna-block-cnt">&times;${bCnt}</span>` : ""}</div>
                   ${blockMeta.length ? `<div class="row-sub" style="font-size:11.5px">${esc(blockMeta.join(" · "))}</div>` : ""}`
                : `<div class="rna-block-cont">&#8627; ${esc(lib.block_id)}</div>`
            }
          </td>
          <td>
            <span class="comp-pill ${compCls}">
              <span class="comp-dot"></span>${esc(compLabel)}
            </span>
          </td>
          <td>
            <div style="display:flex;align-items:center;gap:6px;flex-wrap:wrap">
              <span class="rna-sid">${esc(lib.sample_id)}</span>
              ${lib.in_analysis ? `<span class="chip mint" style="padding:1px 6px;font-size:10.5px" title="Included in downstream project analysis matrix">In Analysis</span>` : ""}
            </div>
            ${lib.notes ? `<div class="row-sub" style="font-size:11.5px">${esc(lib.notes)}</div>` : ""}
          </td>
          <td class="rna-num muted">${prepParts.length ? esc(prepParts.join(" · ")) : "—"}</td>
          <td class="rna-num muted">${qcParts.length ? esc(qcParts.join(" · ")) : "—"}</td>
          <td class="rna-num">${poolText}</td>
          <td>
            <span class="chip ${stMeta.cls}">${esc(stMeta.shortLabel)}</span>
          </td>
        </tr>`;
      })
      .join("");

    const altType = activeType === "LCM" ? "BULK" : "LCM";
    const altCount = type_counts[altType] || 0;

    return `
      ${
        !embeddedInProject
          ? `<div class="page-hdr">
              <div>
                <h1>RNA-Seq</h1>
                <p>${esc(summaryText)}</p>
              </div>
              <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                <button type="button" class="ghost-btn" id="btn-rna-import">Import XLSX / CSV</button>
                <a class="ghost-btn" href="/api/rnaseq/export.csv?${qs.toString()}" download style="text-decoration:none">Export CSV</a>
              </div>
            </div>`
          : `<div class="toolbar-row" style="justify-content:space-between">
              <span class="muted">${esc(summaryText)}</span>
              <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
                <button type="button" class="ghost-btn" id="btn-proj-add-rna">+ Add Library</button>
                <button type="button" class="ghost-btn" id="btn-rna-import">Import XLSX / CSV</button>
                <a class="ghost-btn" href="/api/rnaseq/export.csv?${qs.toString()}" download style="text-decoration:none">Export CSV</a>
              </div>
            </div>`
      }

      <div class="rna-stack">
        <!-- Step 1: Separate by Type (LCM vs BULK) -->
        <div style="display:flex;align-items:center;justify-content:space-between;gap:12px;flex-wrap:wrap">
          <div class="rna-type-bar" role="tablist" aria-label="Library input type">
            <button type="button" class="rna-type-btn ${activeType === "LCM" ? "active" : ""}" data-rna-type="LCM">
              <span class="rna-type-title">
                <strong>LCM</strong>
                <small>FFPE Tissue Sections</small>
              </span>
              <span class="rna-type-cnt">${(type_counts.LCM || 0).toLocaleString()}</span>
            </button>
            <button type="button" class="rna-type-btn ${activeType === "BULK" ? "active" : ""}" data-rna-type="BULK">
              <span class="rna-type-title">
                <strong>BULK</strong>
                <small>Pre-isolated RNA</small>
              </span>
              <span class="rna-type-cnt">${(type_counts.BULK || 0).toLocaleString()}</span>
            </button>
          </div>

          <!-- 3-State Status Filter -->
          <div class="seg-group" style="flex-wrap:wrap">
            ${[
              ["", `All (${(status_counts.all || 0).toLocaleString()})`],
              ["sequenced", `Sequenced (${(status_counts.sequenced || 0).toLocaleString()})`],
              ["prepped", `Pending Pool (${(status_counts.prepped || 0).toLocaleString()})`],
              ["hold", `Hold (${(status_counts.hold || 0).toLocaleString()})`],
              ...(status_counts.in_analysis
                ? [["in_analysis", `In Analysis (${status_counts.in_analysis.toLocaleString()})`]]
                : []),
            ]
              .map(
                ([k, lbl]) =>
                  `<button type="button" class="seg-btn ${activeStatus === k ? "active" : ""}" data-rna-st="${k}">${esc(lbl)}</button>`
              )
              .join("")}
          </div>
        </div>

        <!-- Step 2: Toggle Between Projects (global RNA-Seq view) -->
        ${
          !embeddedInProject && project_counts.length
            ? `<div class="rna-proj-tabs" role="tablist" aria-label="Projects">
                ${project_counts
                  .map(
                    (pc) => `
                  <button type="button" class="rna-proj-pill ${activeProj === pc.slug ? "active" : ""} ${pc.count === 0 ? "zero" : ""}" data-rna-proj="${esc(pc.slug)}">
                    <span>${esc(pc.name)}</span>
                    <span class="pill-cnt">${pc.count.toLocaleString()}</span>
                  </button>`
                  )
                  .join("")}
                <button type="button" class="rna-proj-pill ${isAllProjs ? "active" : ""}" data-rna-proj="__ALL__">
                  <span>All Projects</span>
                  <span class="pill-cnt">${totalForActiveType.toLocaleString()}</span>
                </button>
              </div>`
            : ""
        }

        <!-- Step 2b: Cohort Sub-Toggle + Compartment Color Legend -->
        ${
          cohort_counts.length || (activeType === "LCM" && compartment_counts.length)
            ? `<div class="toolbar-row" style="gap:12px">
                ${
                  cohort_counts.length
                    ? `<div class="seg-group">
                        <button type="button" class="seg-btn ${!activeCohort ? "active" : ""}" data-rna-cohort="">All Cohorts (${cohort_counts.reduce((a, c) => a + c.count, 0).toLocaleString()})</button>
                        ${cohort_counts
                          .map(
                            (c) =>
                              `<button type="button" class="seg-btn ${activeCohort === c.cohort ? "active" : ""}" data-rna-cohort="${esc(c.cohort)}">${esc(c.cohort)} (${c.count.toLocaleString()})</button>`
                          )
                          .join("")}
                      </div>`
                    : ""
                }
                ${
                  activeType === "LCM" && compartment_counts.length
                    ? `<div class="rna-comp-strip" aria-label="Compartment filter">
                        ${compartment_counts
                          .map((cc) => {
                            const cls = compartmentColorClass(cc.compartment);
                            const sel = activeComp === cc.compartment;
                            const dim = activeComp && !sel;
                            return `<button type="button" class="comp-pill ${cls} ${sel ? "selected" : ""} ${dim ? "dimmed" : ""}" data-rna-comp="${esc(cc.compartment)}" title="Filter by ${esc(cc.compartment)}">
                              <span class="comp-dot"></span>${esc(cc.compartment)} <span>${cc.count}</span>
                            </button>`;
                          })
                          .join("")}
                        ${
                          activeComp
                            ? `<button type="button" class="mini-text-btn" id="btn-clear-comp">Clear</button>`
                            : ""
                        }
                      </div>`
                    : ""
                }
              </div>`
            : ""
        }

        <!-- Step 3: Libraries Ordered by Block ID with Highlighted Compartments -->
        ${
          !libraries.length
            ? `<div class="empty">
                <strong>No ${esc(activeType)} libraries in this view</strong>
                ${
                  !activeStatus && !activeComp && !state.query && altCount > 0
                    ? `<div>This project has <strong>${altCount.toLocaleString()} ${esc(altType)}</strong> libraries.</div>
                       <div style="margin-top:10px"><button type="button" class="ghost-btn" data-rna-type="${esc(altType)}">Switch to ${esc(altType)}</button></div>`
                    : `Import <code>raw_library_prep_summary.xlsx</code> or adjust the active filters above.`
                }
              </div>`
            : `<div class="table-card">
                <table class="rna-table">
                  <thead>
                    <tr>
                      <th>Block ID</th>
                      <th>Compartment</th>
                      <th>Sample ID</th>
                      <th>Batch / Prep</th>
                      <th>QC Metrics</th>
                      <th>Pooling / Depth</th>
                      <th>Status</th>
                    </tr>
                  </thead>
                  <tbody>
                    ${rowsHtml}
                  </tbody>
                </table>
                ${
                  hiddenCount > 0
                    ? `<div style="padding:10px 14px;border-top:1px solid var(--line);display:flex;justify-content:center;background:var(--sidebar)">
                        <button type="button" class="ghost-btn" id="btn-rna-show-all">Show all ${libraries.length.toLocaleString()} libraries (+${hiddenCount.toLocaleString()} more)</button>
                      </div>`
                    : ""
                }
              </div>`
        }
      </div>
    `;
  }

  function bindRnaseqControls(root, rnaData, projectSlug, embeddedInProject = false) {
    const libraries = rnaData?.libraries || [];

    root.querySelectorAll("[data-rna-type]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const nextType = btn.dataset.rnaType;
        if (embeddedInProject) {
          state.projectRnaType = nextType;
          state.projectRnaTypeLocked = true;
          state.projectRnaComp = "";
          await loadProjectRnaseq(projectSlug);
        } else {
          state.rnaType = nextType;
          state.rnaComp = "";
          state.rnaShowAll = false;
          await loadRnaseq(true);
        }
        renderCanvas();
      })
    );

    root.querySelectorAll("[data-rna-proj]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        state.rnaProject = btn.dataset.rnaProj;
        state.rnaCohort = "";
        state.rnaComp = "";
        state.rnaShowAll = false;
        await loadRnaseq(false);
        renderCanvas();
      })
    );

    root.querySelectorAll("[data-rna-cohort]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const c = btn.dataset.rnaCohort || "";
        if (embeddedInProject) {
          state.projectRnaCohort = c;
          state.projectRnaComp = "";
          await loadProjectRnaseq(projectSlug);
        } else {
          state.rnaCohort = c;
          state.rnaComp = "";
          await loadRnaseq(false);
        }
        renderCanvas();
      })
    );

    root.querySelectorAll("[data-rna-st]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const st = btn.dataset.rnaSt || "";
        if (embeddedInProject) {
          state.projectRnaStatus = st;
          await loadProjectRnaseq(projectSlug);
        } else {
          state.rnaStatus = st;
          state.rnaShowAll = false;
          await loadRnaseq(false);
        }
        renderCanvas();
      })
    );

    root.querySelectorAll("[data-rna-comp]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const comp = btn.dataset.rnaComp || "";
        if (embeddedInProject) {
          state.projectRnaComp = state.projectRnaComp === comp ? "" : comp;
          await loadProjectRnaseq(projectSlug);
        } else {
          state.rnaComp = state.rnaComp === comp ? "" : comp;
          await loadRnaseq(false);
        }
        renderCanvas();
      })
    );

    root.querySelector("#btn-clear-comp")?.addEventListener("click", async () => {
      if (embeddedInProject) {
        state.projectRnaComp = "";
        await loadProjectRnaseq(projectSlug);
      } else {
        state.rnaComp = "";
        await loadRnaseq(false);
      }
      renderCanvas();
    });

    root.querySelector("#btn-rna-show-all")?.addEventListener("click", () => {
      state.rnaShowAll = true;
      renderCanvas();
    });

    root.querySelector("#btn-proj-add-rna")?.addEventListener("click", () =>
      openRnaseqLibrarySheet(null, projectSlug, state.projectRnaType)
    );

    root.querySelector("#btn-rna-import")?.addEventListener("click", () =>
      openRnaseqImportSheet(embeddedInProject ? projectSlug : "")
    );

    root.querySelectorAll("[data-rna-id]").forEach((tr) =>
      tr.addEventListener("click", () => {
        const lib = libraries.find((x) => x.id === Number(tr.dataset.rnaId));
        if (lib) openRnaseqLibrarySheet(lib);
      })
    );
  }

  function renderLcm(canvas) {
    canvas.innerHTML = buildRnaseqHtml(state.rnaseq, state.rnaProject, false);
    bindRnaseqControls(canvas, state.rnaseq, state.rnaProject, false);
  }

  /* --- 5. PROTOCOLS GALLERY & FOCUSED RUNNER --- */
  function confirmRemoveProtocol(prot) {
    if (!prot) return;
    const fname = prot.filename || `${prot.slug}.${prot.format === "html" ? "html" : "md"}`;
    openConfirmSheet(
      "Remove protocol?",
      `"${prot.title}" (${fname}) will be deleted from your protocols folder.`,
      async () => {
        await api(`/api/protocols/${encodeURIComponent(prot.slug)}`, { method: "DELETE" });
        if (state.subProtocol?.slug === prot.slug) {
          state.subProtocol = null;
          state.currentRun = null;
        }
        toast("Protocol removed");
        await loadAll();
      }
    );
  }

  function renderProtocolsGallery(canvas) {
    const q = state.query.toLowerCase();
    const list = state.protocols.filter(
      (p) => !q || `${p.title} ${p.category} ${(p.tags || []).join(" ")}`.toLowerCase().includes(q)
    );

    canvas.innerHTML = `
      <div class="page-hdr">
        <div>
          <h1>Protocols</h1>
          <p>Plain Markdown &amp; HTML SOPs with live timers and master-mix scaling</p>
        </div>
      </div>

      ${
        !list.length
          ? `<div class="empty"><strong>No matching protocols</strong>Create a Markdown SOP with the button in the top bar.</div>`
          : `<div class="list-rows">
              ${list
                .map(
                  (p) => `
                <div class="list-row" style="cursor:pointer" data-open-sop="${esc(p.slug)}">
                  <svg class="icon" style="width:22px;height:22px;color:var(--accent)"><use href="#i-book" /></svg>
                  <div class="row-main">
                    <div class="row-title">${esc(p.title)}</div>
                    <div class="row-sub">${esc(p.category)}  ·  v${esc(p.version)}  ·  ${p.step_count} steps${p.calculator_count ? `  ·  ${p.calculator_count} master mix` : ""}</div>
                  </div>
                  <div class="row-actions">
                    <button type="button" class="mini-btn" data-del-sop="${esc(p.slug)}" title="Remove protocol"><svg class="icon"><use href="#i-trash" /></svg></button>
                  </div>
                  <svg class="icon" style="color:var(--mute)"><use href="#i-chevron" /></svg>
                </div>`
                )
                .join("")}
            </div>`
      }
    `;

    canvas.querySelectorAll("[data-del-sop]").forEach((btn) =>
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const prot = state.protocols.find((x) => x.slug === btn.dataset.delSop);
        confirmRemoveProtocol(prot);
      })
    );

    canvas.querySelectorAll("[data-open-sop]").forEach((row) =>
      row.addEventListener("click", () => loadProtocolDetail(row.dataset.openSop, true))
    );
  }

  function renderProtocolRunner(canvas) {
    const p = state.subProtocol;
    if (!p) return;

    if (p.format === "html") {
      const rawUrl = `/api/protocols/${encodeURIComponent(p.slug)}/raw`;
      canvas.innerHTML = `
        <div class="page-hdr">
          <div>
            <h1>${esc(p.title)}</h1>
            <p>Interactive HTML Protocol · <code>${esc(p.filename || `${p.slug}.html`)}</code></p>
          </div>
          <div style="display:flex;gap:8px;align-items:center">
            <a class="ghost-btn" href="${rawUrl}" target="_blank" rel="noopener" style="text-decoration:none">Open Full Tab ↗</a>
            <button type="button" class="ghost-btn danger-text" id="btn-sop-remove">Remove</button>
          </div>
        </div>
        <iframe class="report-frame" src="${rawUrl}" title="${esc(p.title)}"></iframe>
      `;
      canvas.querySelector("#btn-sop-remove").addEventListener("click", () => confirmRemoveProtocol(p));
      return;
    }

    const run = state.currentRun;
    const n = run ? run.sample_count : state.previewCalc.samples;
    const ov = run ? run.overage_pct : state.previewCalc.overage;
    const mult = n * (1 + ov / 100);
    const checked = run ? new Set(run.checked_steps) : state.previewSteps;
    const pastRuns = state.protocolRuns.filter((r) => r.status === "completed");

    const blocksHtml = p.blocks
      .map((blk) => {
        if (blk.type === "pcr_calculator") {
          const ng = Math.max(0.0001, Number(state.pcrNg || 1));
          const cyc = Math.round(22 - Math.log(ng) / Math.log(1.9));
          return `<div class="sop-calc-card">
            <div class="sop-calc-hdr">
              <strong>PCR Cycle Calculator</strong>
              <span class="muted">22 &minus; log(ng RNA) &divide; log(1.9)</span>
              <div class="spacer"></div>
              <label>Input RNA (ng / sample)
                <input type="number" min="0.001" step="any" value="${state.pcrNg}" id="inp-pcr-ng" style="width:82px" />
              </label>
              <span class="chip blue" id="out-pcr-cycles" style="font-size:13px;padding:4px 10px">Recommended: ${cyc} cycles</span>
            </div>
          </div>`;
        }
        if (blk.type === "heading") {
          if (blk.level === 1 && blk.text === p.title) return "";
          return `<div class="section-hdr" style="margin-top:10px"><h2>${esc(blk.text)}</h2></div>`;
        }
        if (blk.type === "callout") {
          return `<p style="padding:10px 13px;background:var(--field);border-radius:10px;color:var(--text)">${esc(blk.text)}</p>`;
        }
        if (blk.type === "paragraph") {
          return `<p style="color:var(--text);font-size:13.5px">${esc(blk.text)}</p>`;
        }
        if (blk.type === "list") {
          return `<ul style="margin:4px 0 4px 18px;padding:0;color:var(--text);font-size:13.5px">${blk.items.map((x) => `<li>${esc(x)}</li>`).join("")}</ul>`;
        }
        if (blk.type === "table") {
          return `<div class="sop-calc-card"><table class="clean-table">
            <thead><tr>${blk.headers.map((h) => `<th>${esc(h)}</th>`).join("")}</tr></thead>
            <tbody>${blk.rows.map((r) => `<tr>${r.map((c) => `<td>${esc(c)}</td>`).join("")}</tr>`).join("")}</tbody>
          </table></div>`;
        }
        if (blk.type === "calculator") {
          const c = blk.calculator;
          let s1 = 0;
          let sTot = 0;
          const rows = c.reagents
            .map((r) => {
              const tot = r.per_1x != null ? r.per_1x * mult : null;
              if (r.per_1x != null) {
                s1 += r.per_1x;
                sTot += tot;
              }
              return `<tr>
                <td style="font-weight:550">${esc(r.reagent)}</td>
                ${c.extra_headers.map((h) => `<td class="muted">${esc(r.extra[h] || "")}</td>`).join("")}
                <td>${r.per_1x != null ? `${r.per_1x.toFixed(2)} ${esc(c.unit)}` : esc(r.raw_vol)}</td>
                <td class="vol-highlight">${tot != null ? `${tot.toFixed(2)} ${esc(c.unit)}` : "—"}</td>
              </tr>`;
            })
            .join("");

          return `<div class="sop-calc-card">
            <div class="sop-calc-hdr">
              <strong>Master Mix</strong>
              <div class="spacer"></div>
              <label>Samples <input type="number" min="1" step="1" value="${n}" data-calc="samples" /></label>
              <label>Overage % <input type="number" min="0" step="1" value="${ov}" data-calc="overage" /></label>
              <span class="chip blue">${mult.toFixed(2)}&times;</span>
            </div>
            <table class="clean-table">
              <thead>
                <tr>
                  <th>Reagent</th>
                  ${c.extra_headers.map((h) => `<th>${esc(h)}</th>`).join("")}
                  <th>${esc(c.vol_header)}</th>
                  <th>Total Volume</th>
                </tr>
              </thead>
              <tbody>
                ${rows}
                <tr style="background:var(--sidebar)">
                  <td><strong>Total</strong></td>
                  ${c.extra_headers.map(() => `<td></td>`).join("")}
                  <td><strong>${s1.toFixed(2)} ${esc(c.unit)}</strong></td>
                  <td class="vol-highlight">${sTot.toFixed(2)} ${esc(c.unit)}</td>
                </tr>
              </tbody>
            </table>
          </div>`;
        }
        if (blk.type === "step") {
          const s = blk.step;
          const isChk = checked.has(s.id);
          return `<div class="step-row ${isChk ? "checked" : ""}" data-step="${esc(s.id)}">
            <input type="checkbox" class="row-check" style="margin-top:2px" ${isChk ? "checked" : ""} />
            <div style="flex:1">
              <div class="step-text"><span class="step-num">${s.index}.</span> ${esc(s.text)}</div>
            </div>
            ${s.timers
              .map(
                (tm) =>
                  `<button type="button" class="chip blue" data-tm-sec="${tm.seconds}" data-tm-lbl="${esc(`${p.title} #${s.index} (${tm.label})`)}">⏱ ${esc(tm.label)}</button>`
              )
              .join("")}
          </div>`;
        }
        return "";
      })
      .join("");

    canvas.innerHTML = `
      <div class="page-hdr">
        <div>
          <h1>${esc(p.title)}</h1>
          <p>${esc(p.category)} · v${esc(p.version)} · <code>${esc(p.filename || `${p.slug}.md`)}</code></p>
        </div>
        <div style="display:flex;gap:8px;align-items:center">
          <button type="button" class="ghost-btn" id="btn-sop-edit">Edit Markdown</button>
          <button type="button" class="ghost-btn danger-text" id="btn-sop-remove">Remove</button>
        </div>
      </div>

      ${
        run
          ? `<div class="sop-calc-card" style="padding:13px 15px;background:var(--tint);border-color:var(--ring)">
              <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
                <span class="live-dot"></span>
                <strong style="color:var(--fg)">Active Bench Run #${run.id}</strong>
                <span class="muted">${checked.size} of ${p.step_count} steps</span>
                <div class="spacer"></div>
                <input type="text" class="text-in" id="run-batch" value="${esc(run.batch_id)}" placeholder="Batch ID" style="width:120px;min-height:30px;padding:3px 8px" />
              </div>
              <textarea class="text-in" id="run-notes" rows="2" placeholder="Run deviations, reagent lots, or observations (auto-saved)…" style="width:100%;margin-top:10px">${esc(run.deviation_notes)}</textarea>
            </div>`
          : ""
      }

      ${blocksHtml}

      <details style="border-top:1px solid var(--line);padding-top:12px">
        <summary style="cursor:pointer;color:var(--mute);font-size:13px">Dilution calculator (C₁V₁ = C₂V₂)${pastRuns.length ? ` &amp; ${pastRuns.length} completed runs` : ""}</summary>
        <div style="margin-top:12px;display:flex;flex-direction:column;gap:14px">
          <div class="toolbar-row">
            <label class="muted">Stock C₁ <input type="number" class="text-in" id="dc-c1" value="100" style="width:80px" /></label>
            <label class="muted">Target C₂ <input type="number" class="text-in" id="dc-c2" value="10" style="width:80px" /></label>
            <label class="muted">Final V₂ (µL) <input type="number" class="text-in" id="dc-v2" value="50" style="width:80px" /></label>
            <span id="dc-out" style="font-size:13px">Add <strong>5.00 µL</strong> stock + <strong>45.00 µL</strong> diluent</span>
          </div>
          ${pastRuns
            .map(
              (r) =>
                `<div class="row-sub"><strong>Run #${r.id}</strong> (${esc(r.completed_at.slice(0, 16).replace("T", " "))}, N=${r.sample_count}) — ${esc(r.deviation_notes || "No deviations")}</div>`
            )
            .join("")}
        </div>
      </details>
    `;

    canvas.querySelector("#btn-sop-edit").addEventListener("click", () => openProtocolEditorSheet(p));
    canvas.querySelector("#btn-sop-remove").addEventListener("click", () => confirmRemoveProtocol(p));

    const pcrInp = canvas.querySelector("#inp-pcr-ng");
    if (pcrInp) {
      pcrInp.addEventListener("input", () => {
        const ng = Number(pcrInp.value);
        state.pcrNg = pcrInp.value;
        const outEl = canvas.querySelector("#out-pcr-cycles");
        if (outEl) {
          if (ng > 0) {
            const cyc = Math.round(22 - Math.log(ng) / Math.log(1.9));
            outEl.textContent = `Recommended: ${cyc} cycles`;
          } else {
            outEl.textContent = "Enter ng > 0";
          }
        }
      });
    }

    // Dilution helper
    const updDil = () => {
      const c1 = Number(canvas.querySelector("#dc-c1").value);
      const c2 = Number(canvas.querySelector("#dc-c2").value);
      const v2 = Number(canvas.querySelector("#dc-v2").value);
      const out = canvas.querySelector("#dc-out");
      if (c1 > 0 && c2 > 0 && v2 > 0 && c2 <= c1) {
        const v1 = (c2 * v2) / c1;
        out.innerHTML = `Add <strong>${v1.toFixed(2)} µL</strong> stock + <strong>${(v2 - v1).toFixed(2)} µL</strong> diluent`;
      } else {
        out.textContent = "Check C₁ ≥ C₂ > 0";
      }
    };
    ["#dc-c1", "#dc-c2", "#dc-v2"].forEach((s) => canvas.querySelector(s).addEventListener("input", updDil));

    // Timer chips & Steps
    canvas.querySelectorAll("[data-tm-sec]").forEach((btn) =>
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        startTimer(btn.dataset.tmLbl, Number(btn.dataset.tmSec));
      })
    );

    canvas.querySelectorAll("[data-step]").forEach((row) =>
      row.addEventListener("click", async () => {
        const sid = row.dataset.step;
        if (state.currentRun) {
          const set = new Set(state.currentRun.checked_steps);
          set.has(sid) ? set.delete(sid) : set.add(sid);
          state.currentRun = await api(`/api/runs/${state.currentRun.id}`, {
            method: "PATCH",
            body: { checked_steps: Array.from(set) },
          });
        } else {
          state.previewSteps.has(sid) ? state.previewSteps.delete(sid) : state.previewSteps.add(sid);
        }
        renderProtocolRunner(canvas);
      })
    );

    let deb = null;
    canvas.querySelectorAll("[data-calc]").forEach((inp) =>
      inp.addEventListener("input", () => {
        const k = inp.dataset.calc;
        const val = Math.max(k === "samples" ? 1 : 0, Number(inp.value || 0));
        if (state.currentRun) {
          if (k === "samples") state.currentRun.sample_count = val;
          else state.currentRun.overage_pct = val;
          clearTimeout(deb);
          deb = setTimeout(async () => {
            state.currentRun = await api(`/api/runs/${state.currentRun.id}`, {
              method: "PATCH",
              body: { sample_count: state.currentRun.sample_count, overage_pct: state.currentRun.overage_pct },
            });
            renderProtocolRunner(canvas);
          }, 260);
        } else {
          state.previewCalc[k] = val;
          renderProtocolRunner(canvas);
        }
      })
    );

    if (run) {
      ["#run-batch", "#run-notes"].forEach((sel) =>
        canvas.querySelector(sel).addEventListener("input", () => {
          clearTimeout(deb);
          deb = setTimeout(async () => {
            if (!state.currentRun) return;
            state.currentRun = await api(`/api/runs/${state.currentRun.id}`, {
              method: "PATCH",
              body: {
                batch_id: canvas.querySelector("#run-batch")?.value ?? "",
                deviation_notes: canvas.querySelector("#run-notes")?.value ?? "",
              },
            });
          }, 350);
        })
      );
    }
  }

  /* =========================================================
     MODAL SHEETS
     ========================================================= */
  function openConfirmSheet(title, message, onConfirm) {
    openSheet(title, `
      <p>${esc(message)}</p>
      <div class="modal-btns">
        <button type="button" class="ghost-btn" id="cf-no">Cancel</button>
        <button type="button" class="primary-btn" id="cf-yes">Confirm</button>
      </div>
    `, (root) => {
      root.querySelector("#cf-no").addEventListener("click", closeSheet);
      root.querySelector("#cf-yes").addEventListener("click", async () => {
        closeSheet();
        await onConfirm();
      });
    });
  }

  function openTaskSheet(existing = null, isNewPreset = false) {
    const isEdit = Boolean(existing && existing.id && !isNewPreset);
    const t = existing || {
      title: "",
      scheduled_date: todayIso(),
      start_time: "",
      duration_min: 60,
      project_slug: "",
      protocol_slug: "",
      notes: "",
    };
    const projOpts =
      `<option value="">None</option>` +
      activeProjects()
        .map((p) => `<option value="${esc(p.slug)}" ${p.slug === t.project_slug ? "selected" : ""}>${esc(p.name)}</option>`)
        .join("");
    const sopOpts =
      `<option value="">None</option>` +
      state.protocols
        .map((p) => `<option value="${esc(p.slug)}" ${p.slug === t.protocol_slug ? "selected" : ""}>${esc(p.title)}</option>`)
        .join("");

    openSheet(isEdit ? "Edit Task" : "New Bench Task", `
      <form id="f-task" class="modal-body">
        <label class="field">Task
          <input type="text" id="tk-title" value="${esc(t.title)}" placeholder="e.g. Stain batch B05 PEN slides" required autofocus />
        </label>
        <div class="field-grid">
          <label class="field">Date <input type="date" id="tk-date" value="${esc(t.scheduled_date)}" required /></label>
          <label class="field">Time (optional) <input type="time" id="tk-time" value="${esc(t.start_time)}" /></label>
          <label class="field">Duration (min) <input type="number" id="tk-dur" min="5" step="5" value="${t.duration_min}" /></label>
          <label class="field">Project <select id="tk-proj">${projOpts}</select></label>
        </div>
        <div id="tk-conflict" class="conflict-banner" hidden></div>
        <label class="field">Linked Protocol <select id="tk-sop">${sopOpts}</select></label>
        <label class="field">Notes <input type="text" id="tk-notes" value="${esc(t.notes || "")}" placeholder="Optional note" /></label>
        <div class="modal-btns">
          <button type="button" class="ghost-btn" id="tk-cancel">Cancel</button>
          <button type="submit" class="primary-btn">${isEdit ? "Save" : "Add Task"}</button>
        </div>
      </form>
    `, (root) => {
      const dateIn = root.querySelector("#tk-date");
      const confBox = root.querySelector("#tk-conflict");
      const checkTaskConflict = () => {
        const hits = eventsOnDate(dateIn.value);
        if (hits.length) {
          confBox.hidden = false;
          confBox.textContent = `⊘ Blocked date: ${hits.map((h) => `${h.title} (${fmtEventRange(h)})`).join(", ")}`;
        } else {
          confBox.hidden = true;
        }
      };
      dateIn.addEventListener("change", checkTaskConflict);
      checkTaskConflict();

      root.querySelector("#tk-cancel").addEventListener("click", closeSheet);
      root.querySelector("#f-task").addEventListener("submit", async (e) => {
        e.preventDefault();
        const payload = {
          title: root.querySelector("#tk-title").value,
          scheduled_date: root.querySelector("#tk-date").value,
          start_time: root.querySelector("#tk-time").value,
          duration_min: Number(root.querySelector("#tk-dur").value || 60),
          project_slug: root.querySelector("#tk-proj").value || null,
          protocol_slug: root.querySelector("#tk-sop").value,
          notes: root.querySelector("#tk-notes").value,
        };
        if (isEdit) await api(`/api/tasks/${existing.id}`, { method: "PATCH", body: payload });
        else await api("/api/tasks", { method: "POST", body: payload });
        closeSheet();
        toast(isEdit ? "Task updated" : "Task added");
        await loadAll();
      });
    });
  }

  function openStampSheet() {
    const tplOpts = state.templates
      .map((t) => `<option value="${t.id}">${esc(t.name)} (${t.steps.length} days)</option>`)
      .join("");
    const projOpts =
      `<option value="">None</option>` +
      activeProjects()
        .map((p) => `<option value="${esc(p.slug)}">${esc(p.name)}</option>`)
        .join("");

    openSheet("Schedule Multi-Day Experiment", `
      <form id="f-stamp" class="modal-body">
        <label class="field">Workflow Template <select id="st-tpl">${tplOpts}</select></label>
        <label class="field">Experiment Title <input type="text" id="st-title" required /></label>
        <div class="field-grid">
          <label class="field">Day 0 Start Date <input type="date" id="st-date" value="${todayIso()}" required /></label>
          <label class="field">Batch ID (optional) <input type="text" id="st-batch" placeholder="e.g. B05" /></label>
        </div>
        <label class="field">Project <select id="st-proj">${projOpts}</select></label>
        <div id="st-preview" class="list-rows" style="background:var(--sidebar);padding:8px 14px;border-radius:10px"></div>
        <div class="modal-btns">
          <button type="button" class="ghost-btn" id="st-tpls" style="margin-right:auto">Edit Templates</button>
          <button type="submit" class="primary-btn">Schedule</button>
        </div>
      </form>
    `, (root) => {
      const sel = root.querySelector("#st-tpl");
      const inpT = root.querySelector("#st-title");
      const inpD = root.querySelector("#st-date");
      const upd = () => {
        const tpl = state.templates.find((x) => String(x.id) === sel.value);
        if (!tpl) return;
        if (!inpT.value) inpT.value = tpl.name;
        const base = new Date(`${inpD.value}T00:00:00`);
        let conflictCount = 0;
        const rowsHtml = tpl.steps
          .map((s) => {
            const d = new Date(base);
            d.setDate(d.getDate() + Number(s.day_offset || 0));
            const iso = isNaN(d) ? "" : `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
            const hits = eventsOnDate(iso);
            if (hits.length) conflictCount += 1;
            const badge = hits.length
              ? ` <span class="chip rose" style="margin-left:6px">⊘ ${esc(hits.map((h) => h.title).join(", "))}</span>`
              : "";
            return `<div class="row-sub" style="padding:3px 0"><strong>Day +${s.day_offset} (${esc(iso)})</strong> — ${esc(s.title)}${badge}</div>`;
          })
          .join("");
        root.querySelector("#st-preview").innerHTML =
          (conflictCount
            ? `<div class="conflict-banner" style="margin-bottom:6px">⊘ ${conflictCount} step${conflictCount > 1 ? "s overlap" : " overlaps"} blocked dates — consider shifting Day 0.</div>`
            : "") + rowsHtml;
      };
      sel.addEventListener("change", () => { inpT.value = ""; upd(); });
      inpD.addEventListener("change", upd);
      upd();

      root.querySelector("#st-tpls").addEventListener("click", openTemplatesSheet);
      root.querySelector("#f-stamp").addEventListener("submit", async (e) => {
        e.preventDefault();
        await api("/api/experiments", {
          method: "POST",
          body: {
            template_id: Number(sel.value),
            title: inpT.value,
            start_date: inpD.value,
            batch_id: root.querySelector("#st-batch").value,
            project_slug: root.querySelector("#st-proj").value || null,
          },
        });
        closeSheet();
        toast("Experiment scheduled");
        await loadAll();
      });
    });
  }

  function openEventSheet(existing = null, presetDate = "") {
    const isEdit = Boolean(existing && existing.id);
    const defDate = presetDate || todayIso();
    const ev = existing || {
      title: "",
      start_date: defDate,
      end_date: defDate,
      category: "event",
      notes: "",
    };
    const catOpts = Object.entries(EVENT_CAT_META)
      .map(([k, m]) => `<option value="${k}" ${ev.category === k ? "selected" : ""}>${esc(m.label)}</option>`)
      .join("");

    openSheet(isEdit ? "Edit Blocked Dates" : "Block Out Dates", `
      <form id="f-event" class="modal-body">
        <label class="field">Event / Reason
          <input type="text" id="ev-title" value="${esc(ev.title)}" placeholder="e.g. Conference, Annual Leave, Leica LMD Maintenance" required autofocus />
        </label>
        <div class="field-grid">
          <label class="field">Start Date <input type="date" id="ev-start" value="${esc(ev.start_date)}" required /></label>
          <label class="field">End Date <input type="date" id="ev-end" value="${esc(ev.end_date)}" required /></label>
        </div>
        <label class="field">Category <select id="ev-cat">${catOpts}</select></label>
        <label class="field">Notes (optional) <input type="text" id="ev-notes" value="${esc(ev.notes || "")}" placeholder="Optional details" /></label>
        <div class="modal-btns">
          ${isEdit ? `<button type="button" class="ghost-btn danger-text" id="ev-del" style="margin-right:auto">Unblock</button>` : ""}
          <button type="button" class="ghost-btn" id="ev-cancel">Cancel</button>
          <button type="submit" class="primary-btn">${isEdit ? "Save" : "Block Dates"}</button>
        </div>
      </form>
    `, (root) => {
      const sIn = root.querySelector("#ev-start");
      const eIn = root.querySelector("#ev-end");
      sIn.addEventListener("change", () => {
        if (eIn.value < sIn.value) eIn.value = sIn.value;
        eIn.min = sIn.value;
      });
      eIn.min = sIn.value;

      root.querySelector("#ev-cancel").addEventListener("click", closeSheet);
      if (isEdit) {
        root.querySelector("#ev-del").addEventListener("click", async () => {
          await api(`/api/events/${existing.id}`, { method: "DELETE" });
          closeSheet();
          toast("Blocked dates removed");
          await loadAll();
        });
      }
      root.querySelector("#f-event").addEventListener("submit", async (e) => {
        e.preventDefault();
        const payload = {
          title: root.querySelector("#ev-title").value,
          start_date: sIn.value,
          end_date: eIn.value,
          category: root.querySelector("#ev-cat").value,
          notes: root.querySelector("#ev-notes").value,
        };
        if (isEdit) await api(`/api/events/${existing.id}`, { method: "PATCH", body: payload });
        else await api("/api/events", { method: "POST", body: payload });
        closeSheet();
        toast(isEdit ? "Blocked dates updated" : "Dates blocked out");
        await loadAll();
      });
    });
  }

  function openTemplatesSheet() {
    const sopOpts =
      `<option value="">No SOP</option>` +
      state.protocols.map((p) => `<option value="${esc(p.slug)}">${esc(p.title)}</option>`).join("");

    openSheet("Workflow Templates", `
      <div class="list-rows">
        ${state.templates
          .map(
            (t) => `
          <div class="list-row">
            <div class="row-main">
              <div class="row-title">${esc(t.name)}</div>
              <div class="row-sub">${t.steps.length} steps · ${esc(t.description)}</div>
            </div>
            <button type="button" class="mini-btn" data-del-tpl="${t.id}"><svg class="icon"><use href="#i-trash" /></svg></button>
          </div>`
          )
          .join("")}
      </div>
      <form id="f-ntpl" class="modal-body" style="border-top:1px solid var(--line);padding-top:12px">
        <strong>New Template</strong>
        <div class="field-grid">
          <label class="field">Name <input type="text" id="nt-name" placeholder="e.g. ALI Culture Timecourse" required /></label>
          <label class="field">Description <input type="text" id="nt-desc" /></label>
        </div>
        <div id="nt-rows" style="display:flex;flex-direction:column;gap:8px"></div>
        <div class="modal-btns">
          <button type="button" class="ghost-btn" id="nt-add" style="margin-right:auto">+ Add Step</button>
          <button type="submit" class="primary-btn">Save Template</button>
        </div>
      </form>
    `, (root) => {
      const box = root.querySelector("#nt-rows");
      const addRow = (day) => {
        const d = document.createElement("div");
        d.style.cssText = "display:flex;gap:6px;flex-wrap:wrap";
        d.innerHTML = `
          <input type="number" class="text-in s-day" value="${day}" style="width:66px" title="Day offset" />
          <input type="text" class="text-in s-title" placeholder="Step title" style="flex:1;min-width:160px" required />
          <input type="time" class="text-in s-time" value="09:30" />
          <select class="text-in s-sop">${sopOpts}</select>
        `;
        box.appendChild(d);
      };
      addRow(0);
      addRow(1);
      root.querySelector("#nt-add").addEventListener("click", () => addRow(box.children.length));
      root.querySelectorAll("[data-del-tpl]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          await api(`/api/templates/${btn.dataset.delTpl}`, { method: "DELETE" });
          state.templates = await api("/api/templates");
          openTemplatesSheet();
        })
      );
      root.querySelector("#f-ntpl").addEventListener("submit", async (e) => {
        e.preventDefault();
        const steps = Array.from(box.children).map((r) => ({
          day_offset: Number(r.querySelector(".s-day").value || 0),
          title: r.querySelector(".s-title").value,
          start_time: r.querySelector(".s-time").value,
          duration_min: 90,
          protocol_slug: r.querySelector(".s-sop").value,
        }));
        await api("/api/templates", {
          method: "POST",
          body: { name: root.querySelector("#nt-name").value, description: root.querySelector("#nt-desc").value, steps },
        });
        state.templates = await api("/api/templates");
        toast("Template saved");
        openStampSheet();
      });
    }, true);
  }

  function openNewProjectSheet() {
    openSheet("New Project", `
      <form id="f-nproj" class="modal-body">
        <label class="field">Project Name <input type="text" id="np-name" required autofocus /></label>
        <label class="field">Target LCM Compartments <input type="text" id="np-comps" value="EPITHELIAL, STROMA, TUMOR, IMMUNE" /></label>
        <div class="modal-btns"><button type="submit" class="primary-btn">Create</button></div>
      </form>
    `, (root) => {
      root.querySelector("#f-nproj").addEventListener("submit", async (e) => {
        e.preventDefault();
        await api("/api/projects", {
          method: "POST",
          body: {
            name: root.querySelector("#np-name").value,
            compartments: root.querySelector("#np-comps").value.split(",").map((s) => s.trim()).filter(Boolean),
          },
        });
        closeSheet();
        await loadAll();
      });
    });
  }

  function openEditProjectSheet(proj) {
    const ov = proj.funnel_overrides || {};
    openSheet(`Edit ${proj.name}`, `
      <form id="f-eproj" class="modal-body">
        <div class="field-grid">
          <label class="field">Display Name <input type="text" id="ep-name" value="${esc(proj.name)}" required /></label>
          <label class="field">Target Compartments <input type="text" id="ep-comps" value="${esc(proj.compartments.join(", "))}" /></label>
        </div>
        <label class="field">Current Milestone <input type="text" id="ep-mile" value="${esc(proj.milestone)}" placeholder="e.g. Manuscript ready; validating fresh tissue" /></label>
        <label class="field">Next Concrete Action <input type="text" id="ep-next" value="${esc(proj.next_action)}" /></label>
        <label class="field">Active Blocker (leave empty if none) <input type="text" id="ep-blk" value="${esc(proj.blocker)}" /></label>
        <div class="muted">Cohort Funnel Overrides (leave blank to use live RNA-Seq counts)</div>
        <div class="field-grid" style="grid-template-columns:repeat(5,1fr)">
          <label class="field">Cases <input type="number" min="0" id="f-c" value="${ov.cases ?? ""}" placeholder="${proj.funnel_live.blocks}" /></label>
          <label class="field">Dissect <input type="number" min="0" id="f-d" value="${ov.dissected ?? ""}" placeholder="${proj.funnel_live.dissected}" /></label>
          <label class="field">QC <input type="number" min="0" id="f-q" value="${ov.qc_passed ?? ""}" placeholder="${proj.funnel_live.qc_passed}" /></label>
          <label class="field">Seq <input type="number" min="0" id="f-s" value="${ov.sequenced ?? ""}" placeholder="${proj.funnel_live.sequenced}" /></label>
          <label class="field">Analyzed <input type="number" min="0" id="f-a" value="${ov.analyzed ?? ""}" placeholder="0" /></label>
        </div>
        <div class="modal-btns">
          <button type="button" class="ghost-btn" onclick="document.getElementById('modal-close').click()">Cancel</button>
          <button type="submit" class="primary-btn">Save</button>
        </div>
      </form>
    `, (root) => {
      root.querySelector("#f-eproj").addEventListener("submit", async (e) => {
        e.preventDefault();
        const num = (s) => (root.querySelector(s).value.trim() === "" ? null : Number(root.querySelector(s).value));
        await api(`/api/projects/${encodeURIComponent(proj.slug)}`, {
          method: "PATCH",
          body: {
            name: root.querySelector("#ep-name").value,
            compartments: root.querySelector("#ep-comps").value,
            milestone: root.querySelector("#ep-mile").value,
            next_action: root.querySelector("#ep-next").value,
            blocker: root.querySelector("#ep-blk").value,
            funnel_overrides: {
              cases: num("#f-c"),
              dissected: num("#f-d"),
              qc_passed: num("#f-q"),
              sequenced: num("#f-s"),
              analyzed: num("#f-a"),
            },
          },
        });
        closeSheet();
        toast("Project updated");
        await loadAll();
      });
    }, true);
  }

  function openRnaseqLibrarySheet(existing = null, forcedProjectSlug = "", forcedType = "") {
    const isEdit = Boolean(existing && existing.id);
    const defProj =
      existing?.project_slug ||
      forcedProjectSlug ||
      (state.rnaProject && state.rnaProject !== "__ALL__" ? state.rnaProject : "") ||
      activeProjects()[0]?.slug ||
      "";
    const defType = existing?.lib_type || forcedType || state.rnaType || "LCM";
    const lib = existing || {
      project_slug: defProj,
      cohort: state.rnaCohort || "",
      stt: "",
      sample_id: "",
      lib_type: defType,
      block_id: "",
      block_year: "",
      compartment: defType === "BULK" ? "BULK" : "ROI",
      status: "prepped",
      prep_date: todayIso(),
      protocol_version: "2",
      batch_no: "",
      area: "",
      pcr_index: "",
      ts4200_pct: "",
      fragment_bp: "",
      qpcr_nm: "",
      pooling_date: "",
      sequenced_reads: "",
      in_analysis: false,
      notes: "",
    };

    const projOpts = activeProjects()
      .map((p) => `<option value="${esc(p.slug)}" ${lib.project_slug === p.slug ? "selected" : ""}>${esc(p.name)}</option>`)
      .join("");

    openSheet(
      isEdit ? `Library ${lib.sample_id}` : "Add RNA-Seq Library",
      `
      <form id="f-rnalib" class="modal-body">
        <div style="display:flex;flex-wrap:wrap;gap:6px" id="rna-st-pills">
          ${Object.entries(RNASEQ_STATUS_META)
            .map(
              ([k, m]) =>
                `<button type="button" class="chip ${m.cls}" data-rst="${k}" style="padding:6px 12px;font-size:12.5px;${lib.status === k ? "outline:2px solid var(--primary)" : ""}">${esc(m.label)}</button>`
            )
            .join("")}
        </div>
        <input type="hidden" id="rl-status" value="${esc(lib.status)}" />

        <div class="field-grid">
          <label class="field">Project <select id="rl-proj">${projOpts}</select></label>
          <label class="field">Library Type
            <select id="rl-type">
              <option value="LCM" ${lib.lib_type === "LCM" ? "selected" : ""}>LCM (FFPE Sections)</option>
              <option value="BULK" ${lib.lib_type === "BULK" ? "selected" : ""}>BULK (Pre-isolated RNA)</option>
            </select>
          </label>
          <label class="field">Sample ID <input type="text" id="rl-sid" value="${esc(lib.sample_id)}" placeholder="e.g. 260850_01_01A_EPI" required ${isEdit ? "" : "autofocus"} /></label>
          <label class="field">STT # <input type="number" id="rl-stt" value="${lib.stt ?? ""}" placeholder="e.g. 260850" /></label>
          <label class="field">Block ID <input type="text" id="rl-blk" value="${esc(lib.block_id)}" placeholder="e.g. 01_01A" required /></label>
          <label class="field">Compartment <input type="text" id="rl-comp" value="${esc(lib.compartment || "")}" placeholder="e.g. EPI, TUM, IMMUNE, BULK" /></label>
          <label class="field">Cohort / Subgroup <input type="text" id="rl-cohort" value="${esc(lib.cohort || "")}" placeholder="e.g. HNSCCUP or TONSIL" /></label>
          <label class="field">Block Year <input type="number" id="rl-year" value="${lib.block_year ?? ""}" placeholder="e.g. 2023" /></label>
          <label class="field">Prep Date <input type="date" id="rl-prep" value="${esc(lib.prep_date || "")}" /></label>
          <label class="field">Batch # <input type="text" id="rl-batch" value="${esc(lib.batch_no || "")}" placeholder="e.g. 118" /></label>
          <label class="field">PCR Index <input type="text" id="rl-idx" value="${esc(lib.pcr_index || "")}" placeholder="1–96" /></label>
          <label class="field">qPCR Conc (nM) <input type="number" step="any" id="rl-qpcr" value="${lib.qpcr_nm != null && lib.qpcr_nm !== "" ? Number(lib.qpcr_nm).toFixed(2) : ""}" /></label>
          <label class="field">TS4200 Area (%) <input type="number" step="any" id="rl-ts" value="${lib.ts4200_pct ?? ""}" /></label>
          <label class="field">Avg Fragment (bp) <input type="number" step="any" id="rl-frag" value="${lib.fragment_bp ?? ""}" /></label>
          <label class="field">Microdissected Area (µm²) <input type="number" step="any" id="rl-area" value="${lib.area ?? ""}" /></label>
          <label class="field">Pooling / Run Date <input type="date" id="rl-pool" value="${esc(lib.pooling_date || "")}" /></label>
          <label class="field">Sequenced Reads <input type="number" id="rl-reads" value="${lib.sequenced_reads ?? ""}" placeholder="e.g. 8500000" /></label>
          <label class="field" style="justify-content:flex-end">
            <span style="display:inline-flex;align-items:center;gap:8px;min-height:36px;cursor:pointer">
              <input type="checkbox" id="rl-ana" ${lib.in_analysis ? "checked" : ""} />
              <span>Included in downstream analysis</span>
            </span>
          </label>
        </div>

        <label class="field">Notes <input type="text" id="rl-notes" value="${esc(lib.notes || "")}" placeholder="Optional QC or pooling note" /></label>
        ${lib.old_id ? `<div class="muted" style="font-size:12px">Original workbook ID: <code>${esc(lib.old_id)}</code></div>` : ""}

        <div class="modal-btns">
          ${isEdit ? `<button type="button" class="ghost-btn danger-text" id="rl-del" style="margin-right:auto">Delete Library</button>` : ""}
          <button type="button" class="ghost-btn" id="rl-cancel">Cancel</button>
          <button type="submit" class="primary-btn">${isEdit ? "Save Changes" : "Add Library"}</button>
        </div>
      </form>
    `,
      (root) => {
        const stIn = root.querySelector("#rl-status");
        const poolIn = root.querySelector("#rl-pool");
        const setStatusUI = (k) => {
          stIn.value = k;
          root.querySelectorAll("[data-rst]").forEach((x) => {
            x.style.outline = x.dataset.rst === k ? "2px solid var(--primary)" : "";
          });
        };
        root.querySelectorAll("[data-rst]").forEach((b) =>
          b.addEventListener("click", () => setStatusUI(b.dataset.rst))
        );
        poolIn.addEventListener("change", () => {
          if (poolIn.value && stIn.value === "prepped") setStatusUI("sequenced");
        });
        root.querySelector("#rl-type").addEventListener("change", (ev) => {
          const compIn = root.querySelector("#rl-comp");
          if (ev.target.value === "BULK" && (!compIn.value || compIn.value.toUpperCase() === "ROI")) {
            compIn.value = "BULK";
          } else if (ev.target.value === "LCM" && compIn.value.toUpperCase() === "BULK") {
            compIn.value = "ROI";
          }
        });

        root.querySelector("#rl-cancel").addEventListener("click", closeSheet);
        if (isEdit) {
          root.querySelector("#rl-del").addEventListener("click", () => {
            openConfirmSheet(
              `Delete ${lib.sample_id}?`,
              "This library entry will be permanently removed from Focal.",
              async () => {
                await api(`/api/rnaseq/libraries/${lib.id}`, { method: "DELETE" });
                toast("Library removed");
                await loadAll();
              }
            );
          });
        }

        root.querySelector("#f-rnalib").addEventListener("submit", async (e) => {
          e.preventDefault();
          const optVal = (sel) => {
            const v = root.querySelector(sel).value.trim();
            return v === "" ? null : v;
          };
          const payload = {
            project_slug: root.querySelector("#rl-proj").value,
            lib_type: root.querySelector("#rl-type").value,
            sample_id: root.querySelector("#rl-sid").value.trim(),
            stt: optVal("#rl-stt"),
            block_id: root.querySelector("#rl-blk").value.trim(),
            compartment: root.querySelector("#rl-comp").value.trim(),
            cohort: root.querySelector("#rl-cohort").value.trim(),
            block_year: optVal("#rl-year"),
            status: stIn.value,
            prep_date: root.querySelector("#rl-prep").value.trim(),
            batch_no: root.querySelector("#rl-batch").value.trim(),
            pcr_index: root.querySelector("#rl-idx").value.trim(),
            qpcr_nm: optVal("#rl-qpcr"),
            ts4200_pct: optVal("#rl-ts"),
            fragment_bp: optVal("#rl-frag"),
            area: optVal("#rl-area"),
            pooling_date: root.querySelector("#rl-pool").value.trim(),
            sequenced_reads: optVal("#rl-reads"),
            in_analysis: root.querySelector("#rl-ana").checked,
            notes: root.querySelector("#rl-notes").value.trim(),
          };
          if (isEdit) {
            await api(`/api/rnaseq/libraries/${lib.id}`, { method: "PATCH", body: payload });
          } else {
            await api("/api/rnaseq/libraries", { method: "POST", body: payload });
            state.rnaProject = payload.project_slug;
            state.rnaType = payload.lib_type;
          }
          closeSheet();
          toast(isEdit ? "Library updated" : "Library added");
          await loadAll();
        });
      },
      true
    );
  }

  function openRnaseqImportSheet(forcedProjectSlug = "") {
    const projOpts =
      `<option value="">Auto-map from workbook 'project' column</option>` +
      activeProjects()
        .map((p) => `<option value="${esc(p.slug)}" ${forcedProjectSlug === p.slug ? "selected" : ""}>${esc(p.name)}</option>`)
        .join("");

    openSheet(
      "Import RNA-Seq Library Workbook (.xlsx / .csv)",
      `
      <form id="f-rna-imp" class="modal-body">
        <p>Upload <code>raw_library_prep_summary.xlsx</code> (or an exported RNA-Seq <code>.csv</code>/<code>.tsv</code>). Libraries are upserted by <code>sample_ID</code>, mapped to projects &amp; cohorts (<code>HNSCCUP</code> / <code>TONSIL</code> &rarr; <code>Unknown Primary</code>), and assigned 3-state sequencing status from <code>Pooling#</code>.</p>
        <label class="field">Workbook or CSV File
          <input type="file" id="ri-file" accept=".xlsx,.csv,.tsv,text/csv,application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" required />
        </label>
        <label class="field">Fallback Project (used only if file has no project column)
          <select id="ri-proj">${projOpts}</select>
        </label>
        <div class="modal-btns">
          <button type="button" class="ghost-btn" id="ri-cancel">Cancel</button>
          <button type="submit" class="primary-btn" id="ri-submit">Import Libraries</button>
        </div>
      </form>
    `,
      (root) => {
        root.querySelector("#ri-cancel").addEventListener("click", closeSheet);
        root.querySelector("#f-rna-imp").addEventListener("submit", async (e) => {
          e.preventDefault();
          const file = root.querySelector("#ri-file").files[0];
          if (!file) return;
          const btn = root.querySelector("#ri-submit");
          btn.disabled = true;
          btn.textContent = "Importing…";
          try {
            const buf = await file.arrayBuffer();
            const qs = new URLSearchParams({ filename: file.name });
            const pslug = root.querySelector("#ri-proj").value;
            if (pslug) qs.set("project_slug", pslug);
            const res = await fetch(`/api/rnaseq/import?${qs.toString()}`, {
              method: "POST",
              headers: { "Content-Type": "application/octet-stream" },
              body: buf,
            });
            const out = await res.json();
            if (!res.ok) {
              toast(out.detail || "Import failed");
              btn.disabled = false;
              btn.textContent = "Import Libraries";
              return;
            }
            closeSheet();
            toast(`Imported ${out.libraries_upserted.toLocaleString()} libraries (${out.lcm_count.toLocaleString()} LCM · ${out.bulk_count.toLocaleString()} BULK)`);
            await loadAll();
          } catch (err) {
            toast(err.message || "Upload failed");
            btn.disabled = false;
            btn.textContent = "Import Libraries";
          }
        });
      },
      true
    );
  }

  function openProtocolEditorSheet(existing = null) {
    const tpl =
      existing?.raw ||
      `---\ntitle: New Protocol\nversion: 1.0\ncategory: Wet Lab\ntags: RNA\n---\n\n# New Protocol\n\n### Master Mix\n\n| Reagent | Stock | 1x (µL) | Notes |\n| --- | --- | --- | --- |\n| Buffer | 10x | 2.0 | |\n| Enzyme | 1x | 0.5 | |\n| H2O | - | 7.5 | |\n\n### Steps\n\n- [ ] Mix gently on ice and spin (15 sec).\n- [ ] Incubate at 37 °C for 15 min.\n`;

    openSheet(existing ? `Edit ${existing.slug}.md` : "New Protocol", `
      <form id="f-sop" class="modal-body">
        ${!existing ? `<label class="field">Filename Slug <input type="text" id="sp-slug" placeholder="e.g. smart3seq_library_prep" required autofocus /></label>` : ""}
        <label class="field">Markdown
          <textarea id="sp-raw" rows="16" style="font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:12.5px">${esc(tpl)}</textarea>
        </label>
        <div class="modal-btns">
          ${existing ? `<button type="button" class="ghost-btn danger-text" id="sp-del" style="margin-right:auto">Delete</button>` : ""}
          <button type="submit" class="primary-btn">Save</button>
        </div>
      </form>
    `, (root) => {
      if (existing && root.querySelector("#sp-del")) {
        root.querySelector("#sp-del").addEventListener("click", () => confirmRemoveProtocol(existing));
      }
      root.querySelector("#f-sop").addEventListener("submit", async (e) => {
        e.preventDefault();
        const content = root.querySelector("#sp-raw").value;
        const saved = existing
          ? await api(`/api/protocols/${encodeURIComponent(existing.slug)}`, { method: "PUT", body: { content } })
          : await api("/api/protocols", { method: "POST", body: { slug: root.querySelector("#sp-slug").value, content } });
        closeSheet();
        toast(`Saved ${saved.slug}.md`);
        state.protocols = await api("/api/protocols");
        await loadProtocolDetail(saved.slug, true);
      });
    }, true);
  }

  function openIcsSheet() {
    const tok = state.icsToken ? `?token=${encodeURIComponent(state.icsToken)}` : "";
    const url = `${window.location.origin}/api/calendar.ics${tok}`;
    openSheet("Calendar Feed (.ics)", `
      <p>Subscribe to this live feed in Apple Calendar, Google Calendar ("From URL"), or Outlook:</p>
      <div style="display:flex;gap:8px">
        <input type="text" class="text-in" id="ics-in" value="${esc(url)}" readonly style="flex:1;background:var(--field)" />
        <button type="button" class="primary-btn" id="ics-cp">Copy</button>
      </div>
      <div class="modal-btns">
        <a class="ghost-btn" href="/api/calendar.ics${tok}" download="focal.ics" style="text-decoration:none">Download .ics</a>
      </div>
    `, (root) => {
      root.querySelector("#ics-cp").addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(url); } catch (_) {}
        toast("Copied calendar URL");
      });
    });
  }

  function openAccountSheet() {
    const u = state.user;
    if (!u) return;
    openSheet(`Account (@${u.display_name})`, `
      <p>Signed in as <strong>${esc(u.display_name)}</strong> (${u.is_admin ? "Administrator" : "Member"}). Data is synced across all devices signed into this account.</p>

      <form id="f-acc-pdir" class="modal-body" style="border-top:1px solid var(--line);padding-top:12px">
        <label class="field">Projects Folder on Server
          <input type="text" id="ac-pdir" value="${esc(u.projects_dir || "")}" placeholder="Uses server default if blank" />
        </label>
        <div class="modal-btns">
          <button type="submit" class="ghost-btn">Save &amp; Re-Sync Folder</button>
        </div>
      </form>

      <form id="f-acc-pw" class="modal-body" style="border-top:1px solid var(--line);padding-top:12px">
        <strong>Change Password</strong>
        <div class="field-grid">
          <label class="field">Current Password <input type="password" id="ac-curpw" required /></label>
          <label class="field">New Password <input type="password" id="ac-newpw" minlength="6" required /></label>
        </div>
        <div class="modal-btns">
          <button type="submit" class="ghost-btn">Update Password</button>
        </div>
      </form>

      ${
        u.is_admin
          ? `<form id="f-acc-add" class="modal-body" style="border-top:1px solid var(--line);padding-top:12px">
              <strong>Add Account</strong>
              <p>Public sign-up is locked. Add an isolated account for another user:</p>
              <div class="field-grid">
                <label class="field">Username <input type="text" id="nu-user" required /></label>
                <label class="field">Password <input type="password" id="nu-pw" minlength="6" required /></label>
              </div>
              <label class="field">Projects Folder (optional) <input type="text" id="nu-pdir" placeholder="Isolated projects path" /></label>
              <div class="modal-btns">
                <button type="submit" class="ghost-btn">Create Account</button>
              </div>
            </form>`
          : ""
      }

      <div class="modal-btns" style="border-top:1px solid var(--line);padding-top:12px;justify-content:space-between">
        <button type="button" class="ghost-btn danger-text" id="btn-signout">Sign Out</button>
        <button type="button" class="primary-btn" onclick="document.getElementById('modal-close').click()">Done</button>
      </div>
    `, (root) => {
      root.querySelector("#f-acc-pdir").addEventListener("submit", async (e) => {
        e.preventDefault();
        const res = await api("/api/account/settings", {
          method: "PATCH",
          body: { projects_dir: root.querySelector("#ac-pdir").value },
        });
        state.user = res.user;
        toast("Updated projects folder & synced");
        closeSheet();
        await loadAll();
      });

      root.querySelector("#f-acc-pw").addEventListener("submit", async (e) => {
        e.preventDefault();
        await api("/api/account/password", {
          method: "POST",
          body: {
            current_password: root.querySelector("#ac-curpw").value,
            new_password: root.querySelector("#ac-newpw").value,
          },
        });
        root.querySelector("#ac-curpw").value = "";
        root.querySelector("#ac-newpw").value = "";
        toast("Password updated");
      });

      const addForm = root.querySelector("#f-acc-add");
      if (addForm) {
        addForm.addEventListener("submit", async (e) => {
          e.preventDefault();
          const created = await api("/api/account/users", {
            method: "POST",
            body: {
              username: root.querySelector("#nu-user").value,
              password: root.querySelector("#nu-pw").value,
              projects_dir: root.querySelector("#nu-pdir").value,
            },
          });
          root.querySelector("#nu-user").value = "";
          root.querySelector("#nu-pw").value = "";
          root.querySelector("#nu-pdir").value = "";
          toast(`Created account @${created.username}`);
        });
      }

      root.querySelector("#btn-signout").addEventListener("click", async () => {
        await api("/api/auth/logout", { method: "POST" });
        state.user = null;
        state.icsToken = "";
        showAuthScreen(false);
      });
    }, true);
  }

  async function openUpdateSheet() {
    openSheet("Focal Updates", `<p>Checking GitHub for updates…</p>`);
    try {
      const st = await api("/api/system/update-status?check=true");
      $("#update-dot").hidden = !st.update_available;
      const desk = window.__FOCAL_DESKTOP__ || null;
      const shellBehind = desk && Number(desk.shellVersion || 0) < Number(st.shell_version || 0);

      openSheet("Focal Updates", `
        <div class="list-rows">
          <div class="list-row">
            <div class="row-main">
              <div class="row-title">App &amp; Server Content (v${esc(st.app_version)})</div>
              <div class="row-sub">
                ${
                  !st.git_enabled
                    ? "Local directory (git not initialized)"
                    : st.update_available
                    ? `${st.behind_count} new commit(s) on GitHub (${esc(st.local_commit)} → ${esc(st.remote_commit)}): ${esc(st.latest_message)}`
                    : `Up to date (${esc(st.local_commit || "latest")})`
                }
              </div>
            </div>
            ${
              state.user?.is_admin && st.git_enabled && st.has_remote
                ? `<button type="button" class="${st.update_available ? "primary-btn" : "ghost-btn"}" id="btn-do-pull">${st.update_available ? "Update & Reload" : "Pull Latest"}</button>`
                : ""
            }
          </div>

          ${
            desk
              ? `<div class="list-row">
                  <div class="row-main">
                    <div class="row-title">Desktop Wrapper (${esc(desk.platform === "mac" ? "macOS Focal.app" : "Windows Focal.exe")})</div>
                    <div class="row-sub">
                      ${shellBehind ? `Wrapper update available (v${desk.shellVersion} → v${st.shell_version})` : `Wrapper v${desk.shellVersion} is current`}
                    </div>
                  </div>
                  <button type="button" class="${shellBehind ? "primary-btn" : "ghost-btn"}" id="btn-do-shell">Update Wrapper</button>
                </div>`
              : `<p style="padding:6px 10px">UI and feature updates apply automatically across all your devices when the server updates—no reinstall needed.</p>`
          }
        </div>
        <div class="modal-btns">
          <button type="button" class="ghost-btn" onclick="document.getElementById('modal-close').click()">Close</button>
        </div>
      `, (root) => {
        const pullBtn = root.querySelector("#btn-do-pull");
        if (pullBtn) {
          pullBtn.addEventListener("click", async () => {
            pullBtn.disabled = true;
            pullBtn.textContent = "Updating…";
            const res = await api("/api/system/update", { method: "POST" });
            toast(`Updated to ${res.updated_to || "latest"} — reloading…`);
            const waitReady = async () => {
              for (let i = 0; i < 20; i++) {
                await new Promise((r) => setTimeout(r, 600));
                try {
                  const r = await fetch("/api/auth/status", { cache: "no-store" });
                  if (r.ok) {
                    window.location.reload();
                    return;
                  }
                } catch (_) {}
              }
              window.location.reload();
            };
            await waitReady();
          });
        }

        const shellBtn = root.querySelector("#btn-do-shell");
        if (shellBtn) {
          shellBtn.addEventListener("click", () => {
            shellBtn.disabled = true;
            shellBtn.textContent = "Rebuilding wrapper…";
            if (window.webkit?.messageHandlers?.focalShell) {
              window.webkit.messageHandlers.focalShell.postMessage("update");
            } else if (window.chrome?.webview) {
              window.chrome.webview.postMessage("focal-update-shell");
            }
          });
        }
      });
    } catch (_) {}
  }

  /* =========================================================
     GLOBAL EVENTS & KEYBOARD SHORTCUTS (Peek-style)
     ========================================================= */
  function bindShell() {
    // Sidebar collapse / mobile drawer
    $("#btn-toggle-sidebar").addEventListener("click", () => {
      if (window.innerWidth <= 840) $("#shell").classList.toggle("drawer-open");
      else $("#shell").classList.toggle("folded");
    });
    $("#shade").addEventListener("click", () => $("#shell").classList.remove("drawer-open"));

    // Sidebar & mobile nav clicks
    document.addEventListener("click", (e) => {
      const navBtn = e.target.closest("[data-nav]");
      if (navBtn) {
        navigate(navBtn.dataset.nav);
        return;
      }
      const projBtn = e.target.closest("[data-open-proj]");
      if (projBtn) {
        navigate("projects", { subProject: projBtn.dataset.openProj });
        return;
      }
      const tmBtn = e.target.closest("[data-tid]");
      if (tmBtn && tmBtn.classList.contains("timer-pill")) {
        const t = state.timers.find((x) => x.id === tmBtn.dataset.tid);
        if (t) openTimerSheet(t);
      }
    });

    // Top bar primary contextual button
    $("#bar-primary-btn").addEventListener("click", async () => {
      if (state.view === "today") openTaskSheet();
      else if (state.view === "experiments") openStampSheet();
      else if (state.view === "projects") {
        if (state.subProject) {
          const p = state.projects.find((x) => x.slug === state.subProject);
          if (p) openEditProjectSheet(p);
        } else {
          await api("/api/projects/sync", { method: "POST" });
          toast("Synced workspace projects");
          await loadAll();
        }
      } else if (state.view === "lcm") {
        openRnaseqLibrarySheet(
          null,
          state.rnaProject && state.rnaProject !== "__ALL__" ? state.rnaProject : "",
          state.rnaType
        );
      } else if (state.view === "protocols") {
        if (state.subProtocol) {
          if (state.subProtocol.format === "html") {
            window.open(`/api/protocols/${encodeURIComponent(state.subProtocol.slug)}/raw`, "_blank", "noopener");
            return;
          }
          if (state.currentRun) {
            await api(`/api/runs/${state.currentRun.id}`, {
              method: "PATCH",
              body: {
                status: "completed",
                batch_id: $("#run-batch")?.value ?? state.currentRun.batch_id,
                deviation_notes: $("#run-notes")?.value ?? state.currentRun.deviation_notes,
              },
            });
            toast(`Completed run #${state.currentRun.id}`);
            await loadProtocolDetail(state.subProtocol.slug, true);
            await loadAll();
          } else {
            const r = await api("/api/runs", {
              method: "POST",
              body: {
                protocol_slug: state.subProtocol.slug,
                sample_count: state.previewCalc.samples,
                overage_pct: state.previewCalc.overage,
              },
            });
            toast(`Started bench run #${r.id}`);
            await loadProtocolDetail(state.subProtocol.slug, true);
            await loadAll();
          }
        } else {
          openProtocolEditorSheet(null);
        }
      }
    });

    $("#btn-ics-open").addEventListener("click", openIcsSheet);
    $("#btn-account-open").addEventListener("click", openAccountSheet);
    $("#btn-update-open").addEventListener("click", openUpdateSheet);

    $("#auth-form").addEventListener("submit", async (e) => {
      e.preventDefault();
      const errEl = $("#auth-error");
      errEl.hidden = true;
      const mode = $("#auth-form").dataset.mode;
      const endpoint = mode === "setup" ? "/api/auth/setup" : "/api/auth/login";
      const body = {
        username: $("#auth-user").value.trim(),
        password: $("#auth-pass").value,
      };
      if (mode === "setup") {
        body.projects_dir = $("#auth-pdir").value.trim();
      }
      try {
        const res = await fetch(endpoint, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body),
        });
        const data = await res.json();
        if (!res.ok) {
          errEl.textContent = data.detail || "Sign in failed";
          errEl.hidden = false;
          return;
        }
        $("#auth-pass").value = "";
        await enterAuthenticatedApp(data.user);
      } catch (err) {
        errEl.textContent = err.message || "Network error";
        errEl.hidden = false;
      }
    });

    // Search filter
    let sDeb = null;
    $("#global-search").addEventListener("input", (e) => {
      state.query = e.target.value.trim();
      clearTimeout(sDeb);
      sDeb = setTimeout(async () => {
        if (state.view === "lcm") await loadRnaseq(false);
        else if (state.view === "projects" && state.subProject && state.projectTab === "lcm") {
          await loadProjectRnaseq(state.subProject);
        }
        renderCanvas();
      }, 150);
    });

    // Modal close
    $("#modal-close").addEventListener("click", closeSheet);
    $("#modal-bg").addEventListener("click", (e) => {
      if (e.target.id === "modal-bg") closeSheet();
    });

    // Peek-style keyboard shortcuts: '/' to filter, 'Esc' to close modal or step back
    document.addEventListener("keydown", (e) => {
      const inField = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
      if (e.key === "/" && !inField && !$("#modal-bg").classList.contains("show")) {
        e.preventDefault();
        $("#global-search").focus();
      } else if (e.key === "Escape") {
        if ($("#modal-bg").classList.contains("show")) {
          closeSheet();
        } else if (inField) {
          document.activeElement.blur();
        } else if (state.view === "projects" && state.subProject) {
          navigate("projects");
        } else if (state.view === "protocols" && state.subProtocol) {
          navigate("protocols");
        }
      }
    });

    // Native macOS Focal.app WKWebView menu bridge
    window.addEventListener("message", (e) => {
      const t = e.data?.type;
      if (!t) return;
      if (t === "focal-nav" && e.data.view) navigate(e.data.view);
      else if (t === "focal-find") $("#global-search").focus();
      else if (t === "focal-new") $("#bar-primary-btn").click();
    });
  }

  async function enterAuthenticatedApp(user) {
    state.user = user;
    state.icsToken = user.ics_token || "";
    $("#account-label").textContent = `@${user.display_name}`;
    $("#auth-screen").hidden = true;
    $("#shell").hidden = false;
    await loadAll();
    try {
      const st = await api("/api/system/update-status?check=false");
      $("#update-dot").hidden = !st.update_available;
    } catch (_) {}
  }

  async function boot() {
    initTheme();
    bindShell();
    const auth = await api("/api/auth/status");
    state.serverShellVersion = auth.shell_version || 3;
    if (!auth.authenticated) {
      showAuthScreen(Boolean(auth.setup_required));
      return;
    }
    await enterAuthenticatedApp(auth.user);
  }

  boot();
})();
