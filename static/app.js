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
    STROMAL: "comp-stroma",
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

  function shortAreaLabel(area) {
    const up = String(area || "").trim().toUpperCase();
    return up === "EPITHELIAL" ? "EPI" : up;
  }

  function formatDissectionQueueText(qObj, areaOrder = []) {
    if (!qObj || typeof qObj !== "object") return "";
    const orderMap = new Map(areaOrder.map((c, idx) => [c, idx]));
    const entries = Object.entries(qObj)
      .filter(([, v]) => Number(v) > 0)
      .sort(([a], [b]) => {
        const ia = orderMap.has(a) ? orderMap.get(a) : 999;
        const ib = orderMap.has(b) ? orderMap.get(b) : 999;
        return ia !== ib ? ia - ib : a.localeCompare(b);
      });
    return entries.map(([area, cnt]) => `${cnt} ${shortAreaLabel(area)}`).join(", ");
  }

  function closeDissectPopover() {
    const pop = $("#dissect-pop");
    if (pop && !pop.hidden) {
      const needsResort = pop.dataset.dirtyOrder === "1";
      pop.hidden = true;
      pop.innerHTML = "";
      pop.dataset.blockId = "";
      pop.dataset.dirtyOrder = "";
      if (needsResort) renderCanvas();
    }
  }
  const QUICK_CYCLE = ["need", "queued", "dissected", "qc_passed", "sequenced"];
  const NATURAL_COLLATOR = new Intl.Collator(undefined, { numeric: true, sensitivity: "base" });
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
    cloudLite: false,
    cloudUrl: "",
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
    rnaType: "ALL",         // ALL | LCM | BULK
    rnaProject: "__ALL__",  // "__ALL__" | project slug
    rnaCohort: "",
    rnaStatus: "",          // "" | sequenced | unsequenced
    rnaComp: "",
    rnaSortCol: "",         // "" | "sample_id" | "prep_date"
    rnaSortDir: "asc",      // "asc" | "desc"
    rnaShowAll: false,
    sidebarPrefs: {
      scratchpad: "",
    },
    sideTimer: {
      label: "",
      remaining: 900,
      total: 900,
      running: false,
      paused: false,
      done: false,
      last: Date.now(),
    },
    rnaseq: {
      libraries: [],
      total_matching: 0,
      block_count: 0,
      type_counts: { LCM: 0, BULK: 0, ALL: 0 },
      project_counts: [],
      cohort_counts: [],
      status_counts: { all: 0, sequenced: 0, unsequenced: 0, prepped: 0, hold: 0, in_analysis: 0 },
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
    histo: {
      openBlockId: "",
      slideId: "",
      loadingSlideId: "",
      loadError: "",
      fullscreen: false,
      sideOpen: false,
      patientSlides: [],
      slideInfo: null,
      activeOverlays: new Set(),
      overlayMeta: {},
      hiddenOverlayClasses: new Set(),
      overlayOpacity: 0.3,
      hitFeature: null,
    },
    dissection: {
      overview: null,
      loadingOverview: false,
      projectFilter: "__ALL__",
      modeFilter: "wsi_overlaid",
      selectedBlockKey: "",
      detail: null,
      loadingDetailKey: "",
      selectedRoiId: "",
      selectedSampleId: "",
      mediaTab: "before",
      captureIdx: 0,
      imgTransforms: {},
      showAnnotations: true,
      drawMode: false,
      redrawTargetId: "",
      traceSampleId: "",
      draftPts: [],
      cursorPt: null,
      isFreehandDrag: false,
      activeComp: "",
      fullscreen: false,
      layersOpen: false,
      activeOverlays: new Set(),
      overlayMeta: {},
      hiddenOverlayClasses: new Set(),
      overlayOpacity: 0.3,
      hitFeature: null,
    },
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

  function fmtClock12(hhmm) {
    const m = String(hhmm || "").trim().match(/^([01]\d|2[0-3]):([0-5]\d)$/);
    if (!m) return hhmm || "";
    let h = Number(m[1]);
    const ampm = h >= 12 ? "PM" : "AM";
    h = h % 12 || 12;
    return `${h}:${m[2]} ${ampm}`;
  }

  function parseEventEndMinutes(ev) {
    const et = String(ev?.end_time || "").trim();
    const mEt = et.match(/^([01]\d|2[0-3]):([0-5]\d)$/);
    if (mEt) return Number(mEt[1]) * 60 + Number(mEt[2]);

    const toMin = (hStr, mStr, ampm, hasColon) => {
      if (!ampm && !hasColon) return null;
      let h = Number(hStr);
      const m = mStr ? Number(mStr) : 0;
      if (m > 59) return null;
      if (ampm) {
        if (h < 1 || h > 12) return null;
        const isPm = ampm.toLowerCase().startsWith("p");
        if (isPm && h !== 12) h += 12;
        else if (!isPm && h === 12) h = m === 0 ? 24 : 0;
      } else if (h > 24 || (h === 24 && m > 0)) {
        return null;
      }
      return h * 60 + m;
    };

    const rangeRe = /\b(?:\d{1,2})(?::[0-5]\d)?\s*(?:a\.?m\.?|p\.?m\.?)?\s*(?:to|until|till|[-–—~])\s*(\d{1,2})(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)?\b/gi;
    const untilRe = /\b(?:until|till|ends?\s+at)\s*(\d{1,2})(?::([0-5]\d))?\s*(a\.?m\.?|p\.?m\.?)?\b/i;

    for (const text of [String(ev?.notes || ""), String(ev?.title || "")]) {
      if (!text) continue;
      for (const m of text.matchAll(rangeRe)) {
        const mins = toMin(m[1], m[2], m[3], m[2] != null);
        if (mins != null) return mins;
      }
      const m2 = text.match(untilRe);
      if (m2) {
        const mins = toMin(m2[1], m2[2], m2[3], m2[2] != null);
        if (mins != null) return mins;
      }
    }
    return null;
  }

  function isEventOver(ev, now = new Date()) {
    const todayStr = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
    const edate = String(ev?.end_date || "");
    if (edate < todayStr) return true;
    if (edate > todayStr) return false;
    const endMin = parseEventEndMinutes(ev);
    if (endMin != null && now.getHours() * 60 + now.getMinutes() >= endMin) return true;
    return false;
  }

  function fmtEventRange(ev) {
    const datePart =
      ev.start_date === ev.end_date
        ? niceDate(ev.start_date)
        : `${niceDate(ev.start_date)} – ${niceDate(ev.end_date)}`;
    const st = ev.start_time ? fmtClock12(ev.start_time) : "";
    const et = ev.end_time ? fmtClock12(ev.end_time) : "";
    if (st && et) return `${datePart}  ·  ${st} to ${et}`;
    if (st) return `${datePart}  ·  from ${st}`;
    if (et) return `${datePart}  ·  until ${et}`;
    return datePart;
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
    destroyHistoOsd(true);
    destroyDissectOsd(true);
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

  function fmtMmSs(sec) {
    const s = Math.max(0, Math.ceil(sec));
    const m = Math.floor(s / 60);
    const r = s % 60;
    return `${String(m).padStart(2, "0")}:${String(r).padStart(2, "0")}`;
  }

  function startTimer(label, seconds) {
    const dur = Math.max(1, Math.round(Number(seconds) || 60));
    state.sideTimer = {
      label: label || `${Math.round((dur / 60) * 10) / 10}m`,
      remaining: dur,
      total: dur,
      running: true,
      paused: false,
      done: false,
      last: Date.now(),
    };
    const minIn = $("#side-timer-min");
    if (minIn && document.activeElement !== minIn) {
      minIn.value = String(Math.round((dur / 60) * 100) / 100);
    }
    renderTimers();
    toast(`Timer started: ${fmtMmSs(dur)}`);
  }

  function renderTimers() {
    const st = state.sideTimer;
    const card = $("#side-timer-card");
    const clock = $("#side-timer-clock");
    const badge = $("#side-timer-state");
    const toggleBtn = $("#side-timer-toggle");
    if (clock) clock.textContent = fmtMmSs(st.remaining);
    if (card) {
      card.classList.toggle("is-running", Boolean(st.running && !st.paused && !st.done));
      card.classList.toggle("is-done", Boolean(st.done));
    }
    if (badge) {
      badge.textContent = st.done ? "Done!" : st.running ? (st.paused ? "Paused" : "Running") : "";
      badge.classList.toggle("is-done", Boolean(st.done));
    }
    if (toggleBtn) {
      const showPause = st.running && !st.paused && !st.done;
      toggleBtn.textContent = st.done ? "Restart" : showPause ? "Pause" : st.paused ? "Resume" : "Start";
      toggleBtn.classList.toggle("primary", !showPause);
    }

    // Keep compact top-bar pill only when sidebar is hidden/folded and timer is active
    const strip = $("#timer-strip");
    if (strip) {
      const showTop = (st.running || st.done) && ($("#shell")?.classList.contains("folded") || window.innerWidth <= 840);
      strip.hidden = !showTop;
      strip.innerHTML = showTop
        ? `<button type="button" class="timer-pill ${st.done ? "done" : ""}" id="top-side-timer-pill" title="Open sidebar timer">
            <svg class="icon" style="width:14px;height:14px"><use href="#i-clock" /></svg>
            <span>${st.done ? "Done!" : fmtMmSs(st.remaining)}</span>
          </button>`
        : "";
    }
  }

  setInterval(() => {
    const st = state.sideTimer;
    if (!st.running || st.paused || st.done) {
      st.last = Date.now();
      return;
    }
    const now = Date.now();
    const dt = (now - st.last) / 1000;
    if (dt >= 0.25) {
      st.remaining = Math.max(0, st.remaining - dt);
      st.last = now;
      if (st.remaining <= 0 && !st.done) {
        st.remaining = 0;
        st.done = true;
        st.running = false;
        playChime();
        toast(`Timer done${st.label ? `: ${st.label}` : ""}`);
      }
      renderTimers();
    }
  }, 250);

  // Automatically hide Today blocked-event banners the moment their end time passes
  setInterval(() => {
    if (state.view === "today" && state.briefing?.today_events?.length) {
      const curIds = state.briefing.today_events
        .filter((ev) => !isEventOver(ev))
        .map((ev) => ev.id)
        .join(",");
      if (state._lastActiveTodayEventIds !== undefined && curIds !== state._lastActiveTodayEventIds) {
        renderCanvas();
      }
    }
  }, 30000);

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
    if (briefing.sidebar_prefs) {
      state.sidebarPrefs = briefing.sidebar_prefs;
    }

    await loadRnaseq();
    if (state.subProject) {
      await loadProjectRnaseq(state.subProject);
    }
    if (state.subProtocol) {
      await loadProtocolDetail(state.subProtocol.slug, false);
    }
    if (state.view === "dissection" && !state.cloudLite) {
      await loadDissectionOverview();
    } else if (!state.cloudLite && !state.dissection.overview) {
      loadDissectionOverview().then(() => renderChrome()).catch(() => {});
    }
    renderChrome();
    renderCanvas();
  }

  async function loadDissectionOverview(refresh = false) {
    if (state.cloudLite) return null;
    state.dissection.loadingOverview = true;
    try {
      state.dissection.overview = await api(`/api/dissection/overview${refresh ? "?refresh=true" : ""}`);
      return state.dissection.overview;
    } finally {
      state.dissection.loadingOverview = false;
    }
  }

  async function loadProjectRnaseq(slug) {
    const sumQs = new URLSearchParams();
    if (state.projectRnaCohort) sumQs.set("cohort", state.projectRnaCohort);
    const summaryUrl = `/api/projects/${encodeURIComponent(slug)}/rnaseq-summary${sumQs.toString() ? `?${sumQs.toString()}` : ""}`;
    state.projectRnaSummary = await api(summaryUrl);
  }

  async function loadRnaseq() {
    if (!state.rnaProject) state.rnaProject = "__ALL__";
    const qs = new URLSearchParams();
    if (state.rnaType && state.rnaType !== "ALL") {
      qs.set("lib_type", state.rnaType);
    }
    if (state.rnaProject && state.rnaProject !== "__ALL__") {
      qs.set("project_slug", state.rnaProject);
    }
    if (state.rnaStatus) qs.set("status_filter", state.rnaStatus);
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
    closeDissectPopover();
    const normView = view === "rnaseq" ? "lcm" : view;
    const prevProj = state.subProject;
    if (normView !== "projects") destroyHistoOsd(true);
    if (normView !== "dissection") destroyDissectOsd(false);
    state.view = normView;
    state.subProject = opts.subProject || null;
    if (state.subProject && state.subProject !== prevProj) {
      destroyHistoOsd(true);
      state.projectTab = opts.projectTab || "overview";
      state.selectedReportIdx = 0;
      state.projectRnaType = "LCM";
      state.projectRnaTypeLocked = false;
      state.projectRnaLcmView = "blocks";
      state.projectRnaBlockFilter = opts.blockFilter || "";
      state.projectExpandedBlocks = new Set();
      state.projectRnaCohort = "";
      state.projectRnaStatus = "";
      state.projectRnaComp = "";
    } else {
      if (opts.projectTab) state.projectTab = opts.projectTab;
      if (opts.blockFilter !== undefined) state.projectRnaBlockFilter = opts.blockFilter;
    }
    if (normView !== "protocols" || !opts.keepProtocol) {
      state.subProtocol = opts.subProtocol || null;
    }
    if (opts.rnaProject !== undefined) state.rnaProject = opts.rnaProject;
    if (opts.rnaStatus !== undefined) state.rnaStatus = opts.rnaStatus;
    if (opts.rnaType !== undefined) state.rnaType = opts.rnaType;
    if (opts.dissectProject !== undefined) state.dissection.projectFilter = opts.dissectProject;
    if (opts.dissectBlockKey !== undefined) state.dissection.selectedBlockKey = opts.dissectBlockKey;
    $("#shell").classList.remove("drawer-open");
    const jobs = [loadRnaseq()];
    if (state.subProject) jobs.push(loadProjectRnaseq(state.subProject));
    if (normView === "dissection" && !state.cloudLite && !state.dissection.overview) {
      jobs.push(loadDissectionOverview());
    }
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

    const queuedPatientsTotal = (b.dissection_queue || []).reduce((acc, g) => acc + (g.patient_count || 0), 0);
    const expBadgeCount = state.experiments.length + queuedPatientsTotal;

    $("#cnt-today").textContent = openToday || "";
    $("#cnt-today").className = `nav-cnt ${openToday ? "accent" : ""}`;
    $("#cnt-experiments").textContent = expBadgeCount || "";
    $("#cnt-experiments").className = `nav-cnt ${queuedPatientsTotal ? "accent" : ""}`;
    $("#cnt-projects").textContent = state.cloudLite ? "VPN" : (hasBlockers ? `${b.blockers.length} !` : activeProjects().length || "");
    $("#cnt-projects").className = `nav-cnt ${state.cloudLite ? "" : (hasBlockers ? "warn" : "")}`;
    $("#cnt-lcm").textContent = rnaTotal ? rnaTotal.toLocaleString() : "";
    $("#cnt-lcm").className = "nav-cnt";
    const disCntEl = $("#cnt-dissection");
    if (disCntEl) {
      const disOverlaid = state.dissection.overview?.summary?.wsi_overlaid_blocks || 0;
      disCntEl.textContent = state.cloudLite ? "VPN" : (disOverlaid ? disOverlaid.toLocaleString() : "");
      disCntEl.className = "nav-cnt";
    }
    $("#cnt-protocols").textContent = b.active_runs.length ? "●" : "";
    $("#cnt-protocols").className = `nav-cnt ${b.active_runs.length ? "accent" : ""}`;

    // Sidebar active state
    $$(".nav-btn[data-nav]").forEach((btn) => {
      const active = btn.dataset.nav === state.view;
      btn.setAttribute("aria-current", active ? "true" : "false");
    });
    $$(".mob-tab").forEach((btn) => btn.classList.toggle("active", btn.dataset.nav === state.view));

    // Synced Lab Memo (update textarea only when user is not actively typing in it)
    const memoEl = $("#side-memo");
    if (memoEl && document.activeElement !== memoEl) {
      memoEl.value = state.sidebarPrefs?.scratchpad || "";
    }
    renderTimers();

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
      if (state.cloudLite) {
        crumb.innerHTML = `<strong>Projects</strong> <span class="chip amber" style="margin-left:6px">VPN Required</span>`;
        pBtn.innerHTML = `<span>Back to Tasks</span>`;
      } else if (state.subProject) {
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
    } else if (state.view === "dissection") {
      if (state.cloudLite) {
        crumb.innerHTML = `<strong>Dissection</strong> <span class="chip amber" style="margin-left:6px">VPN Required</span>`;
        pBtn.innerHTML = `<span>Back to Tasks</span>`;
      } else {
        crumb.innerHTML = `<strong>Dissection</strong>`;
        pBtn.innerHTML = `<svg class="icon"><use href="#i-sync" /></svg><span>Mapping Folders…</span>`;
      }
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
    const isHistoSplitOpen = Boolean(
      state.view === "projects" &&
        state.subProject &&
        (state.projectTab || "overview") === "lcm" &&
        state.histo.openBlockId
    );
    if (!isHistoSplitOpen && state.view !== "dissection") {
      destroyHistoOsd(false);
    }
    if (state.view !== "dissection") {
      destroyDissectOsd(false);
    }
    const isProjectsGrid = state.view === "projects" && !state.subProject;
    const isDissection = state.view === "dissection";
    const isWide =
      isProjectsGrid ||
      isDissection ||
      state.view === "lcm" ||
      (state.view === "projects" && state.subProject && (state.projectTab === "reports" || state.projectTab === "lcm")) ||
      (state.view === "protocols" && state.subProtocol?.format === "html");
    canvas.classList.toggle("wide", Boolean(isWide));
    canvas.classList.toggle("histo-split-open", isHistoSplitOpen);
    canvas.classList.toggle("dissect-wide", isDissection && !state.cloudLite);
    canvas.classList.toggle("projects-fill", Boolean(isProjectsGrid));

    if (state.view === "today") renderToday(canvas);
    else if (state.view === "experiments") renderExperiments(canvas);
    else if (state.view === "projects") {
      if (state.subProject) renderProjectDetail(canvas, state.subProject);
      else renderProjectsOverview(canvas);
    } else if (state.view === "lcm") renderLcm(canvas);
    else if (state.view === "dissection") renderDissection(canvas);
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
    const activeTodayEvents = (b.today_events || []).filter((ev) => !isEventOver(ev));
    state._lastActiveTodayEventIds = activeTodayEvents.map((ev) => ev.id).join(",");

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
                ? `${Number(rnaCounts.total || 0).toLocaleString()} made · ${Number(rnaCounts.sequenced || 0).toLocaleString()} sequenced`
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
        activeTodayEvents.length
          ? `<div class="list-rows">
              ${activeTodayEvents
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
          <button type="button" class="ghost-btn" id="btn-today-dissect-upload">Upload Dissection Record</button>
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
    canvas.querySelector("#btn-today-dissect-upload").addEventListener("click", () => openDissectionRecordSheet());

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

    const upcomingEvents = state.events.filter((ev) => !isEventOver(ev));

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
            <button type="button" class="ghost-btn" id="cal-dissect-here">Upload Dissection…</button>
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
            root.querySelector("#cal-dissect-here").addEventListener("click", () => {
              closeSheet();
              openDissectionRecordSheet(iso);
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

  function inferTaskSampleCount(task) {
    const txt = `${task?.title || ""}\n${task?.notes || ""}`;
    const m = txt.match(/\b(\d+)\s*(?:tubes?|samples?)\b/i);
    return m ? Math.max(1, Number(m[1])) : null;
  }

  function renderTaskRow(t, todayDate) {
    const subParts = [];
    if (state.taskScope !== "today" && !t.rolled_over) subParts.push(niceDate(t.scheduled_date));
    if (t.start_time) subParts.push(`${t.start_time} (${t.duration_min}m)`);
    else subParts.push(`${t.duration_min}m`);
    if (t.project_slug) subParts.push(t.project_slug.replace(/_/g, " "));
    if (t.experiment_title) subParts.push(t.experiment_title);
    if (t.rolled_over) subParts.push(`Carried over from ${t.scheduled_date}`);

    const noteLines = String(t.notes || "")
      .split(/\r?\n/)
      .map((s) => s.trim())
      .filter(Boolean);
    const firstNote = noteLines[0] || "";
    const extraLines = noteLines.slice(1);
    const stripOnlyCount = extraLines.filter((l) => l.startsWith("[")).length;
    const detailLabel = stripOnlyCount
      ? `Show strip & tube list (${stripOnlyCount} ${stripOnlyCount === 1 ? "strip" : "strips"})`
      : `Show details (${extraLines.length} ${extraLines.length === 1 ? "line" : "lines"})`;

    const conflicts = t.status !== "done" && t.status !== "skipped" ? eventsOnDate(t.scheduled_date) : [];
    return `
      <div class="list-row ${t.status === "done" ? "done" : ""}" style="align-items:flex-start" data-tid="${t.id}">
        <input type="checkbox" class="row-check" style="margin-top:3px" data-tact="toggle" ${t.status === "done" ? "checked" : ""} />
        <div class="row-main">
          <div class="row-title">${esc(t.title)}</div>
          <div class="row-sub">${esc(subParts.join("  ·  "))}</div>
          ${firstNote ? `<div class="row-sub" style="margin-top:3px;color:var(--fg);opacity:0.86">${esc(firstNote)}</div>` : ""}
          ${
            extraLines.length
              ? `<details style="margin-top:5px;font-size:12px">
                  <summary style="cursor:pointer;color:var(--accent);font-weight:550;user-select:none">${esc(detailLabel)}</summary>
                  <div style="margin-top:5px;padding:7px 9px;border-radius:8px;background:var(--sidebar);display:flex;flex-direction:column;gap:4px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;line-height:1.45">
                    ${extraLines.map((ln) => `<div>${esc(ln)}</div>`).join("")}
                  </div>
                </details>`
              : ""
          }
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
        const task = state.tasks.find((x) => x.id === tid) || state.allTasks.find((x) => x.id === tid);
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
          const inferredN = inferTaskSampleCount(task);
          const taskRun = (state.protocolRuns || []).find((r) => r.status === "active" && Number(r.task_id) === task.id);
          if (taskRun) {
            state.currentRun = taskRun;
            state.previewCalc.samples = taskRun.sample_count;
            renderCanvas();
          } else if (!state.currentRun || (state.currentRun.task_id && Number(state.currentRun.task_id) !== task.id)) {
            state.currentRun = await api("/api/runs", {
              method: "POST",
              body: {
                protocol_slug: slug,
                task_id: task.id,
                experiment_id: task.experiment_id,
                project_slug: task.project_slug,
                batch_id: task.experiment_batch || "",
                sample_count: inferredN || 8,
              },
            });
            state.previewCalc.samples = state.currentRun.sample_count;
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
    const dqGroups = (state.briefing?.dissection_queue || []).filter((g) => {
      if (!q) return true;
      const hay = [
        g.project_name,
        g.project_slug,
        ...(g.items || []).map((it) => `${it.block_id} ${formatDissectionQueueText(it.queue)} ${it.remark}`),
      ]
        .join(" ")
        .toLowerCase();
      return hay.includes(q);
    });
    const totalQueuedBlocks = dqGroups.reduce((a, g) => a + g.patient_count, 0);
    const totalQueuedCaps = dqGroups.reduce((a, g) => a + g.total_captures, 0);
    const tok = state.icsToken ? `?token=${encodeURIComponent(state.icsToken)}` : "";

    const dqHtml = `
      <div>
        <div class="section-hdr">
          <h2>Dissection Queue</h2>
          <span class="section-cnt">${
            totalQueuedBlocks
              ? `${totalQueuedBlocks} ${totalQueuedBlocks === 1 ? "patient" : "patients"} · ${totalQueuedCaps} ${totalQueuedCaps === 1 ? "capture" : "captures"}`
              : "0 queued"
          }</span>
          <div class="spacer"></div>
          <button type="button" class="ghost-btn" id="btn-exp-dissect-upload">Upload Dissection Record</button>
        </div>
        ${
          !dqGroups.length
            ? `<div class="input-card" style="margin-top:10px;color:var(--mute);font-size:13px">
                No patients queued for dissection yet — select areas in any <strong>Project &rarr; Patient</strong> tab to collate them here by project.
              </div>`
            : `<div class="dq-proj-grid" style="margin-top:12px">
                ${dqGroups
                  .map((g) => {
                    const areaChips = (g.area_totals || [])
                      .map((at) => {
                        const cls = compartmentColorClass(at.area);
                        return `<span class="comp-pill ${cls}"><span class="comp-dot"></span>${at.count}&nbsp;${esc(shortAreaLabel(at.area))}</span>`;
                      })
                      .join("");
                    const itemRows = (g.items || [])
                      .map((it) => {
                        const summaryStr = formatDissectionQueueText(it.queue);
                        return `<div class="dq-item-row ${it.priority ? "is-priority" : ""}">
                          <div style="display:flex;align-items:center;gap:8px;min-width:0;flex:1">
                            <input
                              type="checkbox"
                              class="pat-prio-chk"
                              data-dq-prio-proj="${esc(g.project_slug)}"
                              data-dq-prio-blk="${esc(it.block_id)}"
                              ${it.priority ? "checked" : ""}
                              title="Priority sample (appears first)"
                            />
                            <div style="min-width:0">
                              <span class="dq-item-code">${esc(it.block_id)}</span>
                              <span class="muted"> - </span>
                              <strong>${esc(summaryStr)}</strong>
                              ${it.priority ? `<span class="chip amber" style="margin-left:6px;font-size:10.5px;padding:1px 6px">Priority</span>` : ""}
                              ${it.remark ? `<span class="muted" style="margin-left:6px;font-size:12px">(${esc(it.remark)})</span>` : ""}
                            </div>
                          </div>
                          <button type="button" class="pat-q-clear" data-dq-done-proj="${esc(g.project_slug)}" data-dq-done-blk="${esc(it.block_id)}" title="Remove ${esc(it.block_id)} from dissection queue">&times;</button>
                        </div>`;
                      })
                      .join("");

                    return `<div class="dq-proj-card" data-dq-proj="${esc(g.project_slug)}">
                      <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:10px">
                        <div>
                          <strong style="font-size:15.5px">${esc(g.project_name)}</strong>
                          <div class="row-sub">${g.patient_count} ${g.patient_count === 1 ? "patient" : "patients"}${g.priority_count ? ` (${g.priority_count} priority)` : ""} &middot; ${g.total_captures} ${g.total_captures === 1 ? "dissection" : "dissections"}</div>
                        </div>
                        <div style="display:flex;gap:6px;align-items:center">
                          <button type="button" class="ghost-btn" data-dq-copy="${esc(g.project_slug)}" style="min-height:28px;padding:3px 9px;font-size:12px">Copy</button>
                          ${state.cloudLite ? "" : `<button type="button" class="ghost-btn" data-dq-jump="${esc(g.project_slug)}" style="min-height:28px;padding:3px 9px;font-size:12px">Open Patient &rarr;</button>`}
                        </div>
                      </div>
                      <div style="display:flex;flex-wrap:wrap;gap:6px">${areaChips}</div>
                      <div class="dq-item-list">${itemRows}</div>
                    </div>`;
                  })
                  .join("")}
              </div>`
        }
      </div>
    `;

    canvas.innerHTML = `
      <div class="page-hdr">
        <div>
          <h1>Experiments</h1>
          <p>Collated LCM dissection queue &amp; multi-day workflows</p>
        </div>
        <button type="button" class="ghost-btn" id="btn-tpl-sheet">Workflow Templates (${state.templates.length})</button>
      </div>

      ${dqHtml}

      <div>
        <div class="section-hdr">
          <h2>Scheduled Workflows</h2>
          <span class="section-cnt">${exps.length}</span>
        </div>
        ${
          !exps.length
            ? `<div class="empty" style="padding:28px 16px">
                <strong>No active multi-day experiments</strong>
                Click "New Experiment" in the top bar to schedule a multi-day workflow.
              </div>`
            : `<div style="display:flex;flex-direction:column;gap:14px;margin-top:12px">
                ${exps
                  .map((e) => {
                    const done = e.tasks.filter((t) => t.status === "done").length;
                    return `
                    <div class="dq-proj-card" style="cursor:default" data-eid="${e.id}">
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
      </div>
    `;

    canvas.querySelector("#btn-tpl-sheet").addEventListener("click", openTemplatesSheet);
    canvas.querySelector("#btn-exp-dissect-upload").addEventListener("click", () => openDissectionRecordSheet());

    canvas.querySelectorAll("[data-dq-jump]").forEach((btn) =>
      btn.addEventListener("click", () =>
        navigate("projects", { subProject: btn.dataset.dqJump, projectTab: "lcm", blockFilter: "queued" })
      )
    );

    canvas.querySelectorAll("[data-dq-copy]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const g = (state.briefing?.dissection_queue || []).find((x) => x.project_slug === btn.dataset.dqCopy);
        if (!g) return;
        const lines = [
          `${g.project_name} (${g.patient_count} patients · ${g.total_captures} dissections)`,
          ...(g.items || []).map(
            (it) => `${it.priority ? "[PRIORITY] " : ""}${it.block_id} - ${formatDissectionQueueText(it.queue)}`
          ),
        ].join("\n");
        try {
          await navigator.clipboard.writeText(lines);
          toast("Copied collated dissection list");
        } catch (_) {
          toast("Copy unavailable in this browser");
        }
      })
    );

    canvas.querySelectorAll("[data-dq-prio-blk]").forEach((chk) =>
      chk.addEventListener("change", async () => {
        const pslug = chk.dataset.dqPrioProj;
        const bid = chk.dataset.dqPrioBlk;
        const res = await api("/api/rnaseq/blocks", {
          method: "PUT",
          body: { project_slug: pslug, block_id: bid, dissection_priority: chk.checked },
        });
        if (res.collated_queue && state.briefing) {
          state.briefing.dissection_queue = res.collated_queue;
        }
        renderChrome();
        renderCanvas();
      })
    );

    canvas.querySelectorAll("[data-dq-done-blk]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const pslug = btn.dataset.dqDoneProj;
        const bid = btn.dataset.dqDoneBlk;
        const res = await api("/api/rnaseq/blocks", {
          method: "PUT",
          body: { project_slug: pslug, block_id: bid, dissection_queue: {} },
        });
        if (res.collated_queue && state.briefing) {
          state.briefing.dissection_queue = res.collated_queue;
        }
        renderChrome();
        renderCanvas();
        toast(`Cleared ${bid} from dissection queue`);
      })
    );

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
          <p>${state.cloudLite ? "Campus / School VPN required" : `${activeProjects().length} workspaces`}</p>
        </div>
        ${
          state.cloudLite
            ? ""
            : `<div style="display:flex;gap:8px;align-items:center">
                <button type="button" class="ghost-btn" id="btn-toggle-arch">${state.showArchived ? "Hide archived" : "Show archived"}</button>
                <button type="button" class="ghost-btn" id="btn-add-proj">+ Custom</button>
              </div>`
        }
      </div>

      ${
        state.cloudLite
          ? `<div class="input-card" style="padding:28px 24px;align-items:flex-start;gap:10px;max-width:640px">
              <span class="chip amber">Off-VPN · Cloud Lite Mode</span>
              <strong style="font-size:16.5px">Projects are restricted to school VPN / campus Wi-Fi</strong>
              <p style="margin:0;color:var(--mute);line-height:1.55">
                Research project overviews, patient matrices, external cohorts, and bioinformatics HTML reports stay physically on your campus server and are never stored in the cloud.
              </p>
              <p style="margin:0;color:var(--mute);line-height:1.55">
                You have full view &amp; edit access off-VPN to <strong>Tasks &amp; Calendar</strong>, <strong>Experiments &amp; Dissection Queue</strong>, <strong>RNA-Seq</strong>, <strong>Protocols</strong>, <strong>Timer</strong>, and <strong>Lab Memo</strong> — all changes sync automatically with your campus server.
              </p>
            </div>`
          : !list.length
          ? `<div class="empty"><strong>No projects found</strong>Click "Sync Workspace" in the top bar.</div>`
          : `<div class="proj-glass-stage">
              <div class="proj-glass-grid">
                ${list
                  .map((p) => {
                    const ts = p.last_updated || (p.synced_at ? p.synced_at.slice(0, 10) : "—");
                    return `
                    <button type="button" class="proj-glass-card" data-pcard="${esc(p.slug)}">
                      <div class="proj-glass-top">
                        <div class="proj-glass-icon">
                          <svg class="art"><use href="#art-folder" /></svg>
                        </div>
                        <div style="display:flex;align-items:center;gap:8px">
                          ${p.archived ? `<span class="chip">Archived</span>` : ""}
                          <svg class="icon proj-glass-chev"><use href="#i-chevron" /></svg>
                        </div>
                      </div>
                      <div>
                        <div class="proj-glass-title">${esc(p.name)}</div>
                        <div class="proj-glass-sub">Last updated ${esc(ts)}</div>
                      </div>
                    </button>`;
                  })
                  .join("")}
              </div>
            </div>`
      }
    `;

    canvas.querySelector("#btn-toggle-arch")?.addEventListener("click", async () => {
      state.showArchived = !state.showArchived;
      await loadAll();
    });
    canvas.querySelector("#btn-add-proj")?.addEventListener("click", openNewProjectSheet);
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

    const patientCount =
      (state.projectRnaSummary && state.projectRnaSummary.project_slug === p.slug
        ? (state.projectRnaSummary.patients || []).length
        : 0) ||
      (p.funnel_live && p.funnel_live.blocks) ||
      0;

    const tabs = [
      ["overview", "Overview", ""],
      ["lcm", "Patient", patientCount ? `${patientCount.toLocaleString()}` : ""],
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
                <button type="button" class="ghost-btn" id="pd-jump-rnaseq" style="min-height:30px;padding:4px 11px">Open Patient &rarr;</button>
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

  function patientTypeChipHtml(pt) {
    if (!pt) return `<span class="muted">—</span>`;
    const up = pt.toUpperCase();
    const cls = up === "NP" ? "blue" : up === "AP" ? "amber" : up === "PROSPECTIVE" ? "purple" : "";
    return `<span class="chip ${cls}">${esc(pt)}</span>`;
  }

  function projectSelectableAreas(proj, sum) {
    const cols = sum?.compartment_columns?.length
      ? sum.compartment_columns
      : [...(sum?.compartments || []), "BULK"];
    const lcm = cols.filter((c) => c !== "BULK");
    if (lcm.length) return lcm;
    const pComps = (proj?.compartments || []).map((c) => String(c).toUpperCase()).filter((c) => c && c !== "BULK");
    return pComps.length ? pComps : ["EPITHELIAL", "STROMAL"];
  }

  function buildPatientQueueCellHtml(pat, areaOrder) {
    const dq = pat.dissection_queue || {};
    const orderMap = new Map(areaOrder.map((c, idx) => [c, idx]));
    const entries = Object.entries(dq)
      .filter(([, cnt]) => Number(cnt) > 0)
      .sort(([a], [b]) => {
        const ia = orderMap.has(a) ? orderMap.get(a) : 999;
        const ib = orderMap.has(b) ? orderMap.get(b) : 999;
        return ia !== ib ? ia - ib : a.localeCompare(b);
      });
    if (!entries.length) {
      return `<button type="button" class="pat-q-add" data-q-open="${esc(pat.block_id)}">+ Queue</button>`;
    }
    const isPrio = Boolean(pat.dissection_priority);
    const pills = entries
      .map(([area, cnt]) => {
        const cls = compartmentColorClass(area);
        return `<span class="comp-pill ${cls}"><span class="comp-dot"></span>${cnt}&nbsp;${esc(shortAreaLabel(area))}</span>`;
      })
      .join("");
    return `<div class="pat-q-wrap">
      <button type="button" class="pat-q-edit" data-q-open="${esc(pat.block_id)}" title="Edit queued dissection areas for ${esc(pat.block_id)}">${pills}</button>
      <label class="pat-prio-inline ${isPrio ? "is-active" : ""}" title="Priority dissection (appears first)">
        <input type="checkbox" class="pat-prio-chk" data-q-prio="${esc(pat.block_id)}" ${isPrio ? "checked" : ""} />
        <span>Priority</span>
      </label>
      <button type="button" class="pat-q-clear" data-q-clear="${esc(pat.block_id)}" title="Remove ${esc(pat.block_id)} from dissection queue">&times;</button>
    </div>`;
  }

  function openDissectPopover(anchorEl, proj, pat, allBlocks, root, baseAreas) {
    const pop = $("#dissect-pop");
    if (!pop) return;
    if (!pop.hidden && pop.dataset.blockId === pat.block_id) {
      closeDissectPopover();
      return;
    }

    const persistQueue = async (nextQ, nextPrio = pat.dissection_priority) => {
      const cleaned = {};
      for (const [k, v] of Object.entries(nextQ)) {
        const area = String(k || "").trim().toUpperCase();
        const cnt = Number(v) || 0;
        if (area && cnt > 0) cleaned[area] = Math.min(99, Math.round(cnt));
      }
      const hadPrioActive = Boolean(pat.dissection_priority) && Object.values(pat.dissection_queue || {}).some((v) => Number(v) > 0);
      const hasAny = Object.keys(cleaned).length > 0;
      pat.dissection_queue = cleaned;
      pat.dissection_priority = hasAny ? Boolean(nextPrio) : false;
      const nowPrioActive = Boolean(pat.dissection_priority) && hasAny;
      if (hadPrioActive !== nowPrioActive) {
        pop.dataset.dirtyOrder = "1";
      }

      // Update cell in place without jumping scroll
      const cell = root.querySelector(`[data-q-cell="${CSS.escape(pat.block_id)}"]`);
      if (cell) {
        cell.innerHTML = buildPatientQueueCellHtml(pat, baseAreas);
        bindQueueCellButtons(cell, proj, allBlocks, root, baseAreas);
      }
      const tr = cell?.closest("tr");
      if (tr) tr.classList.toggle("is-priority-queued", nowPrioActive);

      const queuedCnt = allBlocks.filter((b) =>
        Object.values(b.dissection_queue || {}).some((v) => Number(v) > 0)
      ).length;
      const qBtn = root.querySelector("#flt-blk-que");
      if (qBtn) qBtn.textContent = `Queued (${queuedCnt})`;

      const res = await api("/api/rnaseq/blocks", {
        method: "PUT",
        body: {
          project_slug: proj.slug,
          block_id: pat.block_id,
          dissection_queue: cleaned,
          dissection_priority: Boolean(pat.dissection_priority),
        },
      });
      if (res.collated_queue && state.briefing) {
        state.briefing.dissection_queue = res.collated_queue;
      }
      renderChrome();
      if (state.projectRnaBlockFilter === "queued" && !hasAny) {
        closeDissectPopover();
        renderCanvas();
      }
    };

    const renderPopBody = () => {
      const curQ = pat.dissection_queue || {};
      const extraAreas = Object.keys(curQ).filter((a) => !baseAreas.includes(a));
      const allAreas = [...baseAreas, ...extraAreas];
      const cmap = pat.compartment_map || {};

      pop.innerHTML = `
        <div class="dissect-pop-hdr">
          <strong style="font-size:12.5px" class="truncate">Dissect &mdash; ${esc(pat.block_id)}</strong>
          <button type="button" class="mini-text-btn danger-text" id="dp-clear-all" style="padding:2px 6px">Clear</button>
        </div>
        <label class="dissect-prio-row">
          <input type="checkbox" class="pat-prio-chk" id="dp-prio-chk" ${pat.dissection_priority ? "checked" : ""} />
          <span>Priority sample</span>
          ${pat.dissection_priority ? `<span class="chip amber" style="margin-left:auto;font-size:10.5px;padding:1px 6px">First</span>` : ""}
        </label>
        ${allAreas
          .map((area) => {
            const cnt = Number(curQ[area] || 0);
            const cls = compartmentColorClass(area);
            const st = cmap[area];
            const haveTxt = st ? `${st.in_analysis}/${st.prepared}` : "";
            return `
            <div class="dissect-pop-row">
              <button type="button" class="dissect-area-toggle" data-dp-toggle="${esc(area)}" title="Toggle ${esc(area)}">
                <span class="comp-pill ${cls}"><span class="comp-dot"></span>${esc(shortAreaLabel(area))}</span>
                ${haveTxt ? `<span class="muted" style="font-size:11px;margin-left:auto">${esc(haveTxt)}</span>` : ""}
              </button>
              <div class="dissect-stepper">
                <button type="button" class="dissect-step-btn" data-dp-delta="-1" data-dp-area="${esc(area)}">&minus;</button>
                <span class="dissect-step-val ${cnt === 0 ? "is-zero" : ""}">${cnt}</span>
                <button type="button" class="dissect-step-btn" data-dp-delta="1" data-dp-area="${esc(area)}">+</button>
              </div>
            </div>`;
          })
          .join("")}
        <form id="dp-custom-form" style="display:flex;gap:5px;padding-top:4px;border-top:1px solid var(--line)">
          <input type="text" id="dp-custom-in" class="text-in" placeholder="Custom area…" style="min-height:27px;padding:3px 8px;font-size:12px" />
          <button type="submit" class="ghost-btn" style="min-height:27px;padding:3px 9px;font-size:12px">+1</button>
        </form>
      `;

      pop.querySelector("#dp-clear-all")?.addEventListener("click", async () => {
        pat.dissection_priority = false;
        await persistQueue({}, false);
        renderPopBody();
      });

      pop.querySelector("#dp-prio-chk")?.addEventListener("change", async (e) => {
        const wantPrio = Boolean(e.target.checked);
        pat.dissection_priority = wantPrio;
        pop.dataset.dirtyOrder = "1";
        if (Object.values(pat.dissection_queue || {}).some((v) => Number(v) > 0)) {
          await persistQueue(pat.dissection_queue || {}, wantPrio);
        }
        renderPopBody();
      });

      pop.querySelectorAll("[data-dp-toggle]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          const area = btn.dataset.dpToggle;
          const next = Object.assign({}, pat.dissection_queue || {});
          next[area] = Number(next[area] || 0) > 0 ? 0 : 1;
          await persistQueue(next);
          renderPopBody();
        })
      );

      pop.querySelectorAll("[data-dp-delta]").forEach((btn) =>
        btn.addEventListener("click", async () => {
          const area = btn.dataset.dpArea;
          const delta = Number(btn.dataset.dpDelta);
          const next = Object.assign({}, pat.dissection_queue || {});
          next[area] = Math.max(0, (Number(next[area]) || 0) + delta);
          await persistQueue(next);
          renderPopBody();
        })
      );

      pop.querySelector("#dp-custom-form")?.addEventListener("submit", async (e) => {
        e.preventDefault();
        const raw = (pop.querySelector("#dp-custom-in")?.value || "").trim().toUpperCase();
        if (!raw) return;
        const next = Object.assign({}, pat.dissection_queue || {});
        next[raw] = (Number(next[raw]) || 0) + 1;
        await persistQueue(next);
        renderPopBody();
      });
    };

    pop.dataset.blockId = pat.block_id;
    renderPopBody();
    pop.hidden = false;

    const rect = anchorEl.getBoundingClientRect();
    const popW = 262;
    const popH = pop.offsetHeight || 210;
    const left = Math.max(10, Math.min(rect.left, window.innerWidth - popW - 12));
    const spaceBelow = window.innerHeight - rect.bottom;
    const top = spaceBelow >= popH + 14 ? rect.bottom + 6 : Math.max(10, rect.top - popH - 6);
    pop.style.left = `${Math.round(left)}px`;
    pop.style.top = `${Math.round(top)}px`;
  }

  function bindQueueCellButtons(scopeEl, proj, allBlocks, root, baseAreas) {
    scopeEl.querySelectorAll("[data-q-open]").forEach((btn) =>
      btn.addEventListener("click", (e) => {
        e.stopPropagation();
        const pat = allBlocks.find((b) => b.block_id === btn.dataset.qOpen);
        if (pat) openDissectPopover(btn, proj, pat, allBlocks, root, baseAreas);
      })
    );
    scopeEl.querySelectorAll("[data-q-prio]").forEach((chk) =>
      chk.addEventListener("change", async (e) => {
        e.stopPropagation();
        closeDissectPopover();
        const bid = chk.dataset.qPrio;
        const pat = allBlocks.find((b) => b.block_id === bid);
        if (!pat) return;
        pat.dissection_priority = Boolean(chk.checked);
        const res = await api("/api/rnaseq/blocks", {
          method: "PUT",
          body: { project_slug: proj.slug, block_id: bid, dissection_priority: pat.dissection_priority },
        });
        if (res.collated_queue && state.briefing) {
          state.briefing.dissection_queue = res.collated_queue;
        }
        renderChrome();
        renderCanvas();
      })
    );
    scopeEl.querySelectorAll("[data-q-clear]").forEach((btn) =>
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        closeDissectPopover();
        const bid = btn.dataset.qClear;
        const pat = allBlocks.find((b) => b.block_id === bid);
        if (!pat) return;
        const wasPrio = Boolean(pat.dissection_priority);
        pat.dissection_queue = {};
        pat.dissection_priority = false;
        const cell = root.querySelector(`[data-q-cell="${CSS.escape(bid)}"]`);
        if (cell) {
          cell.innerHTML = buildPatientQueueCellHtml(pat, baseAreas);
          bindQueueCellButtons(cell, proj, allBlocks, root, baseAreas);
        }
        const queuedCnt = allBlocks.filter((b) =>
          Object.values(b.dissection_queue || {}).some((v) => Number(v) > 0)
        ).length;
        const qBtn = root.querySelector("#flt-blk-que");
        if (qBtn) qBtn.textContent = `Queued (${queuedCnt})`;
        const res = await api("/api/rnaseq/blocks", {
          method: "PUT",
          body: { project_slug: proj.slug, block_id: bid, dissection_queue: {}, dissection_priority: false },
        });
        if (res.collated_queue && state.briefing) {
          state.briefing.dissection_queue = res.collated_queue;
        }
        renderChrome();
        if (state.projectRnaBlockFilter === "queued" || wasPrio) renderCanvas();
      })
    );
  }

  function buildProjectRnaseqTabHtml(proj) {
    const sum = state.projectRnaSummary || {
      compartment_columns: [],
      patients: [],
    };
    const patients = sum.patients || sum.lcm_blocks || [];
    const cols = sum.compartment_columns?.length
      ? sum.compartment_columns
      : [...(sum.compartments || []), "BULK"];
    const lcmAreas = projectSelectableAreas(proj, sum);

    if (!patients.length) {
      return `
        <div class="rna-stack">
          <div class="toolbar-row" style="justify-content:flex-end">
            <button type="button" class="ghost-btn" id="btn-proj-add-rna">+ Add Library</button>
            <button type="button" class="ghost-btn" id="btn-rna-import">Import XLSX / CSV</button>
          </div>
          <div class="empty">
            <strong>No patients recorded for ${esc(proj.name)}</strong>
            Click <strong>Import XLSX / CSV</strong> or <strong>+ Add Library</strong> above to add libraries.
          </div>
        </div>
      `;
    }

    const hasQueue = (b) => Object.values(b.dissection_queue || {}).some((v) => Number(v) > 0);
    const histoSummary = sum.histo || { patient_summary: {} };
    const histoMap = histoSummary.patient_summary || {};
    const hasHisto = (b) => Boolean((histoMap[b.block_id]?.wsi_count || 0) > 0);
    const histoCnt = patients.filter(hasHisto).length;
    const completeCnt = patients.filter((b) => b.dissection_complete).length;
    const incompleteCnt = patients.length - completeCnt;
    const queuedCnt = patients.filter(hasQueue).length;
    const q = (state.query || "").toLowerCase();

    const filteredPatients = patients.filter((b) => {
      if (state.projectRnaBlockFilter === "incomplete" && b.dissection_complete) return false;
      if (state.projectRnaBlockFilter === "complete" && !b.dissection_complete) return false;
      if (state.projectRnaBlockFilter === "queued" && !hasQueue(b)) return false;
      if (state.projectRnaBlockFilter === "histo" && !hasHisto(b)) return false;
      if (q) {
        const hay = [
          b.block_id,
          b.cohort,
          String(b.block_year || ""),
          b.remark,
          formatDissectionQueueText(b.dissection_queue, lcmAreas),
          ...(b.libraries || []).map((l) => `${l.sample_id} ${l.compartment} ${l.batch_no} ${l.pooling_date} ${l.notes}`),
        ]
          .join(" ")
          .toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    filteredPatients.sort((a, b) => {
      const pa = hasQueue(a) && a.dissection_priority ? 0 : 1;
      const pb = hasQueue(b) && b.dissection_priority ? 0 : 1;
      return pa !== pb ? pa - pb : NATURAL_COLLATOR.compare(a.block_id, b.block_id);
    });

    const csvQs = new URLSearchParams();
    if (state.icsToken) csvQs.set("token", state.icsToken);

    const colSubheadersHtml = cols
      .map((c, idx) => {
        const cls = compartmentColorClass(c);
        const edge = `${idx === 0 ? "is-first" : ""} ${idx === cols.length - 1 ? "is-last" : ""}`.trim();
        return `<th class="comp-sub-th ${edge}"><span class="comp-pill ${cls}"><span class="comp-dot"></span>${esc(c)}</span></th>`;
      })
      .join("");

    const totalTableCols = 6 + cols.length;

    const rowsHtml = filteredPatients
      .map((pat) => {
        const isExp = state.projectExpandedBlocks.has(pat.block_id);
        const cmap = pat.compartment_map || {};
        const hInfo = histoMap[pat.block_id] || null;
        const isViewingHisto = state.histo.openBlockId === pat.block_id;

        const compCellsHtml = cols
          .map((c, idx) => {
            const st = cmap[c] || { in_analysis: 0, prepared: 0, sequenced: 0 };
            const edge = `${idx === 0 ? "is-first" : ""} ${idx === cols.length - 1 ? "is-last" : ""}`.trim();
            if (!st.prepared) {
              return `<td class="pat-comp-td ${edge}"><span class="pat-zero">0 / 0</span></td>`;
            }
            const tip = `${c}: ${st.in_analysis} usable / ${st.prepared} recorded (${st.sequenced} sequenced)`;
            const chipCls = st.in_analysis > 0 ? "mint" : "rna-st-hold";
            return `<td class="pat-comp-td ${edge}">
              <span class="chip ${chipCls} pat-ratio" title="${esc(tip)}"><strong>${st.in_analysis}</strong>&nbsp;/&nbsp;${st.prepared}</span>
            </td>`;
          })
          .join("");

        let subDrawer = "";
        if (isExp) {
          const subRows = (pat.libraries || [])
            .map((lib) => {
              const stMeta = RNASEQ_STATUS_META[lib.status] || RNASEQ_STATUS_META.prepped;
              const compLabel = lib.lib_type === "BULK" ? "BULK" : (proj.slug === "Nasal_Polyp" && String(lib.compartment || "").toUpperCase() === "IMMUNE" ? "STROMAL" : (lib.compartment || "ROI"));
              const cCls = compartmentColorClass(compLabel);
              const qpcr = lib.qpcr_nm != null ? Number(lib.qpcr_nm).toFixed(2) : "—";
              const tsPct = lib.ts4200_pct != null ? Number(lib.ts4200_pct).toFixed(1) : "—";
              const mapRds = fmtReads(lib.mapped_reads);
              const mapPct =
                lib.mapped_reads != null && lib.sequenced_reads > 0
                  ? `${((Number(lib.mapped_reads) / Number(lib.sequenced_reads)) * 100).toFixed(1)}%`
                  : "";
              const mapTip =
                lib.mapped_reads != null
                  ? `${Number(lib.mapped_reads).toLocaleString()} mapped reads${mapPct ? ` (${mapPct})` : ""}`
                  : "";
              const txTxt =
                lib.transcripts_detected != null ? Number(lib.transcripts_detected).toLocaleString() : "—";
              return `<tr data-proj-lib-id="${lib.id}" style="cursor:pointer">
                <td><span class="comp-pill ${cCls}"><span class="comp-dot"></span>${esc(compLabel)}</span></td>
                <td class="rna-sid">${esc(lib.sample_id)}</td>
                <td class="rna-num muted">${esc(qpcr)}</td>
                <td class="rna-num muted">${esc(tsPct)}</td>
                <td class="rna-num muted">${lib.pooling_date ? esc(lib.pooling_date) : "—"}</td>
                <td class="rna-num"${mapTip ? ` title="${esc(mapTip)}"` : ""}>${mapRds ? esc(mapRds) : `<span class="muted">—</span>`}</td>
                <td class="rna-num">${lib.transcripts_detected != null ? esc(txTxt) : `<span class="muted">—</span>`}</td>
                <td><span class="chip ${stMeta.cls}">${esc(stMeta.shortLabel)}</span></td>
                <td>${
                  lib.in_analysis
                    ? `<span class="chip mint">Yes</span>`
                    : `<span class="muted">${lib.status === "sequenced" ? "No" : "—"}</span>`
                }</td>
              </tr>`;
            })
            .join("");

          subDrawer = `<tr class="blk-sub-drawer">
            <td colspan="${totalTableCols}">
              <div class="blk-sub-inner">
                <table class="blk-sub-table">
                  <thead>
                    <tr>
                      <th>Compartment</th>
                      <th>Sample ID</th>
                      <th>qPCR (nM)</th>
                      <th>TapeStation (%)</th>
                      <th>Pooling Date</th>
                      <th>Mapped Reads</th>
                      <th>Transcripts</th>
                      <th>Status</th>
                      <th>Used in Analysis</th>
                    </tr>
                  </thead>
                  <tbody>${subRows}</tbody>
                </table>
              </div>
            </td>
          </tr>`;
        }

        const isPrioQueued = hasQueue(pat) && Boolean(pat.dissection_priority);
        const heCellHtml =
          hInfo && hInfo.wsi_count > 0
            ? `<button type="button" class="pat-he-btn ${isViewingHisto ? "is-active" : ""}" data-open-he="${esc(pat.block_id)}" title="Open H&E slide viewer for ${esc(pat.block_id)}">
                <span>&#128300; H&amp;E</span>
              </button>`
            : `<span class="pat-zero">—</span>`;

        return `<tr class="blk-row ${pat.dissection_complete ? "is-complete" : ""} ${isPrioQueued ? "is-priority-queued" : ""} ${isViewingHisto ? "is-viewing-histo" : ""}" data-blk-row="${esc(pat.block_id)}">
          <td>
            <button type="button" class="blk-expand-btn" data-blk-exp="${esc(pat.block_id)}" title="Click to inspect individual libraries for ${esc(pat.block_id)}">
              <span class="blk-caret">${isExp ? "&#9662;" : "&#9656;"}</span>
              <span class="rna-block-cell">${esc(pat.block_id)}</span>
            </button>
          </td>
          <td>${patientTypeChipHtml(pat.cohort)}</td>
          <td style="white-space:nowrap">${heCellHtml}</td>
          ${compCellsHtml}
          <td class="pat-queue-td" data-q-cell="${esc(pat.block_id)}">${buildPatientQueueCellHtml(pat, lcmAreas)}</td>
          <td style="width:76px;text-align:center">
            <input
              type="checkbox"
              class="blk-check"
              data-blk-chk="${esc(pat.block_id)}"
              ${pat.dissection_complete ? "checked" : ""}
              title="Mark complete for ${esc(pat.block_id)}"
            />
          </td>
          <td style="width:24%;min-width:190px">
            <input
              type="text"
              class="blk-remark-in"
              data-blk-rem="${esc(pat.block_id)}"
              value="${esc(pat.remark)}"
              placeholder="Add remark…"
            />
          </td>
        </tr>${subDrawer}`;
      })
      .join("");

    const showSplitViewer = Boolean(state.histo.openBlockId);

    return `
      <div class="rna-stack">
        <div class="toolbar-row" style="justify-content:space-between">
          <div class="seg-group" id="blk-filter-group">
            <button type="button" class="seg-btn ${state.projectRnaBlockFilter === "" ? "active" : ""}" data-blk-flt="" id="flt-blk-all">All (${patients.length})</button>
            <button type="button" class="seg-btn ${state.projectRnaBlockFilter === "incomplete" ? "active" : ""}" data-blk-flt="incomplete" id="flt-blk-inc">Incomplete (${incompleteCnt})</button>
            <button type="button" class="seg-btn ${state.projectRnaBlockFilter === "complete" ? "active" : ""}" data-blk-flt="complete" id="flt-blk-cmp">Complete (${completeCnt})</button>
            <button type="button" class="seg-btn ${state.projectRnaBlockFilter === "queued" ? "active" : ""}" data-blk-flt="queued" id="flt-blk-que">Queued (${queuedCnt})</button>
            <button type="button" class="seg-btn ${state.projectRnaBlockFilter === "histo" ? "active" : ""}" data-blk-flt="histo" id="flt-blk-he">H&amp;E (${histoCnt})</button>
          </div>
          <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
            <button type="button" class="ghost-btn" id="btn-proj-histo-cfg" title="Configure H&amp;E slide, GeoJSON overlay, annotation, and LMD capture folders">Slide Folders…</button>
            <button type="button" class="ghost-btn" id="btn-proj-add-rna">+ Add Library</button>
            <a class="ghost-btn" href="/api/projects/${encodeURIComponent(proj.slug)}/rnaseq-blocks.csv${csvQs.toString() ? `?${csvQs.toString()}` : ""}" download style="text-decoration:none">Export CSV</a>
          </div>
        </div>

        <div class="pat-split-wrap ${showSplitViewer ? "has-viewer" : ""}" id="pat-split-wrap">
          <div class="pat-table-pane">
            ${
              !filteredPatients.length
                ? `<div class="empty"><strong>No patients match this filter</strong>Adjust the completion filter or search query above.</div>`
                : `<div class="table-card">
                    <table class="rna-blk-table">
                      <thead>
                        <tr>
                          <th rowspan="2">Patient ID</th>
                          <th rowspan="2">Patient Type</th>
                          <th rowspan="2">H&amp;E</th>
                          <th colspan="${cols.length}" class="comp-group-th">Compartments <span class="muted" style="font-weight:450;font-size:11px">(usable / recorded)</span></th>
                          <th rowspan="2">Queue Dissection</th>
                          <th rowspan="2" style="text-align:center">Complete</th>
                          <th rowspan="2">Remark</th>
                        </tr>
                        <tr>
                          ${colSubheadersHtml}
                        </tr>
                      </thead>
                      <tbody>${rowsHtml}</tbody>
                    </table>
                  </div>`
            }
          </div>
          ${showSplitViewer ? `<div class="histo-viewer-pane ${state.histo.fullscreen ? "is-fullscreen" : ""}" id="histo-viewer-pane"></div>` : ""}
        </div>
      </div>
    `;
  }

  function bindProjectRnaseqTabControls(root, proj) {
    const sum = state.projectRnaSummary;
    const allBlocks = sum?.patients || sum?.lcm_blocks || [];

    root.querySelector("#btn-proj-add-rna")?.addEventListener("click", () =>
      openRnaseqLibrarySheet(null, proj.slug, "LCM")
    );
    root.querySelector("#btn-rna-import")?.addEventListener("click", () =>
      openRnaseqImportSheet(proj.slug)
    );

    root.querySelectorAll("[data-blk-flt]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.projectRnaBlockFilter = btn.dataset.blkFlt || "";
        renderCanvas();
      })
    );

    // Expand / collapse patient inline libraries
    root.querySelectorAll("[data-blk-exp]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const bid = btn.dataset.blkExp;
        if (state.projectExpandedBlocks.has(bid)) state.projectExpandedBlocks.delete(bid);
        else state.projectExpandedBlocks.add(bid);
        renderCanvas();
      })
    );

    // Click library row inside expanded patient drawer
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

    // Complete checkbox — instant optimistic update + persistent PUT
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

    // Patient remark input — saves automatically on change / Enter without stealing focus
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

    bindQueueCellButtons(root, proj, allBlocks, root, projectSelectableAreas(proj, sum));

    root.querySelector("#btn-proj-histo-cfg")?.addEventListener("click", () =>
      openProjectHistoConfigSheet(proj)
    );

    root.querySelectorAll("[data-open-he]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const bid = btn.dataset.openHe;
        if (state.histo.openBlockId === bid) {
          closeHistoViewer();
        } else {
          openHistoForPatient(proj, bid);
        }
      })
    );

    const vPane = root.querySelector("#histo-viewer-pane");
    if (vPane && state.histo.openBlockId) {
      mountHistoViewerPane(vPane, proj, allBlocks, root);
    } else {
      destroyHistoOsd(false);
    }
  }

  /* --- 4. RNA-SEQ LIBRARY TRACKER (Overview + All/Sequenced/Unsequenced + 6-Column List) --- */
  function buildRnaseqHtml(rnaData) {
    const {
      libraries = [],
      project_counts = [],
      status_counts = { all: 0, sequenced: 0, unsequenced: 0 },
    } = rnaData || {};

    const activeType = state.rnaType || "ALL";
    const activeProj = state.rnaProject || "__ALL__";
    const activeStatus = state.rnaStatus || "";
    const isAllProjs = activeProj === "__ALL__";

    const qs = new URLSearchParams();
    if (activeType && activeType !== "ALL") qs.set("lib_type", activeType);
    if (!isAllProjs) qs.set("project_slug", activeProj);
    if (activeStatus) qs.set("status_filter", activeStatus);
    if (state.query) qs.set("search", state.query);
    if (state.icsToken) qs.set("token", state.icsToken);

    const madeCount = status_counts.all || 0;
    const seqCount = status_counts.sequenced || 0;
    const unseqCount =
      status_counts.unsequenced !== undefined
        ? status_counts.unsequenced
        : Math.max(0, madeCount - seqCount);
    const seqPct = madeCount > 0 ? `${Math.round((seqCount / madeCount) * 100)}%` : "0%";

    const sortCol = state.rnaSortCol;
    const sortDir = state.rnaSortDir || "asc";
    let sortedLibs = libraries;
    if (sortCol === "sample_id") {
      const mul = sortDir === "desc" ? -1 : 1;
      sortedLibs = [...libraries].sort(
        (a, b) => mul * NATURAL_COLLATOR.compare(a.sample_id || "", b.sample_id || "")
      );
    } else if (sortCol === "prep_date") {
      const mul = sortDir === "desc" ? -1 : 1;
      sortedLibs = [...libraries].sort((a, b) => {
        const ap = a.prep_date || "";
        const bp = b.prep_date || "";
        if (!ap && !bp) return NATURAL_COLLATOR.compare(a.sample_id || "", b.sample_id || "");
        if (!ap) return 1;
        if (!bp) return -1;
        const cmp = ap.localeCompare(bp);
        return cmp !== 0
          ? mul * cmp
          : NATURAL_COLLATOR.compare(a.sample_id || "", b.sample_id || "");
      });
    }

    const rowCap = !state.rnaShowAll ? 500 : sortedLibs.length;
    const shownLibs = sortedLibs.slice(0, rowCap);
    const hiddenCount = sortedLibs.length - shownLibs.length;

    const sortArrow = (col) =>
      sortCol === col ? (sortDir === "asc" ? "&#8593;" : "&#8595;") : "&#8597;";

    const rowsHtml = shownLibs
      .map((lib) => {
        const qpcr = lib.qpcr_nm != null ? Number(lib.qpcr_nm).toFixed(2) : "—";
        const tsPct = lib.ts4200_pct != null ? Number(lib.ts4200_pct).toFixed(1) : "—";
        const readsLabel = fmtReads(lib.sequenced_reads);
        const isSeq = lib.status === "sequenced";

        return `<tr data-rna-id="${lib.id}">
          <td class="rna-sid">${esc(lib.sample_id)}</td>
          <td class="rna-num muted">${lib.prep_date ? esc(lib.prep_date) : "—"}</td>
          <td class="rna-num muted">${esc(qpcr)}</td>
          <td class="rna-num muted">${esc(tsPct)}</td>
          <td class="rna-num muted">${lib.pooling_date ? esc(lib.pooling_date) : "—"}</td>
          <td class="rna-num"${lib.sequenced_reads ? ` title="${Number(lib.sequenced_reads).toLocaleString()} reads"` : ""}>${readsLabel ? esc(readsLabel) : `<span class="muted">—</span>`}</td>
          <td><span class="chip ${isSeq ? "rna-st-sequenced" : "rna-st-hold"}">${isSeq ? "Sequenced" : "Unsequenced"}</span></td>
        </tr>`;
      })
      .join("");

    return `
      <div class="page-hdr">
        <div>
          <h1>RNA-Seq</h1>
        </div>
        <div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap">
          <button type="button" class="ghost-btn" id="btn-rna-import">Import XLSX / CSV</button>
          <a class="ghost-btn" href="/api/rnaseq/export.csv?${qs.toString()}" download style="text-decoration:none">Export CSV</a>
        </div>
      </div>

      <div class="rna-stack">
        <div class="rna-kpi-grid">
          <div class="rna-kpi-card">
            <span class="rna-kpi-label">Libraries Made</span>
            <strong class="rna-kpi-val">${madeCount.toLocaleString()}</strong>
            <span class="rna-kpi-sub">${unseqCount.toLocaleString()} unsequenced</span>
          </div>
          <div class="rna-kpi-card">
            <span class="rna-kpi-label">Libraries Sequenced</span>
            <strong class="rna-kpi-val is-seq">${seqCount.toLocaleString()}</strong>
            <span class="rna-kpi-sub">${seqPct} of libraries made</span>
          </div>
        </div>

        <div class="toolbar-row" style="justify-content:space-between">
          <div class="seg-group">
            ${[
              ["", `All (${madeCount.toLocaleString()})`],
              ["sequenced", `Sequenced (${seqCount.toLocaleString()})`],
              ["unsequenced", `Unsequenced (${unseqCount.toLocaleString()})`],
            ]
              .map(
                ([k, lbl]) =>
                  `<button type="button" class="seg-btn ${activeStatus === k ? "active" : ""}" data-rna-st="${k}">${esc(lbl)}</button>`
              )
              .join("")}
          </div>

          <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
            <div class="seg-group" aria-label="Library type">
              ${[
                ["ALL", "All Types"],
                ["LCM", "LCM"],
                ["BULK", "BULK"],
              ]
                .map(
                  ([k, lbl]) =>
                    `<button type="button" class="seg-btn ${activeType === k ? "active" : ""}" data-rna-type="${k}">${lbl}</button>`
                )
                .join("")}
            </div>
            ${
              project_counts.length
                ? `<select class="text-in" id="rna-proj-sel" style="width:auto;min-height:32px;padding:4px 10px;font-size:12.5px">
                    <option value="__ALL__" ${isAllProjs ? "selected" : ""}>All Projects</option>
                    ${project_counts
                      .map(
                        (pc) =>
                          `<option value="${esc(pc.slug)}" ${activeProj === pc.slug ? "selected" : ""}>${esc(pc.name)} (${pc.count.toLocaleString()})</option>`
                      )
                      .join("")}
                  </select>`
                : ""
            }
          </div>
        </div>

        ${
          !libraries.length
            ? `<div class="empty">
                <strong>No libraries match this filter</strong>
                Import <code>raw_library_prep_summary.xlsx</code> or adjust the filter above.
              </div>`
            : `<div class="table-card">
                <table class="rna-table">
                  <thead>
                    <tr>
                      <th>
                        <button type="button" class="th-sort-btn ${sortCol === "sample_id" ? "is-sorted" : ""}" data-rna-sort="sample_id" title="Toggle Sample ID ascending / descending">
                          <span>Sample ID</span><span class="th-sort-arrow">${sortArrow("sample_id")}</span>
                        </button>
                      </th>
                      <th>
                        <button type="button" class="th-sort-btn ${sortCol === "prep_date" ? "is-sorted" : ""}" data-rna-sort="prep_date" title="Toggle Prepped Date ascending / descending">
                          <span>Prepped Date</span><span class="th-sort-arrow">${sortArrow("prep_date")}</span>
                        </button>
                      </th>
                      <th>qPCR (nM)</th>
                      <th>TapeStation (%)</th>
                      <th>Pooling Date</th>
                      <th>Sequencing Depth</th>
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

  function bindRnaseqControls(root, rnaData) {
    const libraries = rnaData?.libraries || [];

    root.querySelectorAll("[data-rna-type]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        state.rnaType = btn.dataset.rnaType || "ALL";
        state.rnaShowAll = false;
        await loadRnaseq();
        renderCanvas();
      })
    );

    root.querySelector("#rna-proj-sel")?.addEventListener("change", async (e) => {
      state.rnaProject = e.target.value || "__ALL__";
      state.rnaShowAll = false;
      await loadRnaseq();
      renderCanvas();
    });

    root.querySelectorAll("[data-rna-st]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        state.rnaStatus = btn.dataset.rnaSt || "";
        state.rnaShowAll = false;
        await loadRnaseq();
        renderCanvas();
      })
    );

    root.querySelectorAll("[data-rna-sort]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const col = btn.dataset.rnaSort;
        if (state.rnaSortCol === col) {
          state.rnaSortDir = state.rnaSortDir === "asc" ? "desc" : "asc";
        } else {
          state.rnaSortCol = col;
          state.rnaSortDir = col === "prep_date" ? "desc" : "asc";
        }
        renderCanvas();
      })
    );

    root.querySelector("#btn-rna-show-all")?.addEventListener("click", () => {
      state.rnaShowAll = true;
      renderCanvas();
    });

    root.querySelector("#btn-rna-import")?.addEventListener("click", () =>
      openRnaseqImportSheet(state.rnaProject && state.rnaProject !== "__ALL__" ? state.rnaProject : "")
    );

    root.querySelectorAll("[data-rna-id]").forEach((tr) =>
      tr.addEventListener("click", () => {
        const lib = libraries.find((x) => x.id === Number(tr.dataset.rnaId));
        if (lib) openRnaseqLibrarySheet(lib);
      })
    );
  }

  function renderLcm(canvas) {
    canvas.innerHTML = buildRnaseqHtml(state.rnaseq);
    bindRnaseqControls(canvas, state.rnaseq);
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
          ? (() => {
              const linkedTask = run.task_id ? state.allTasks.find((t) => Number(t.id) === Number(run.task_id)) : null;
              const manifestLines = linkedTask
                ? String(linkedTask.notes || "")
                    .split(/\r?\n/)
                    .map((s) => s.trim())
                    .filter(Boolean)
                : [];
              return `<div class="sop-calc-card" style="padding:13px 15px;background:var(--tint);border-color:var(--ring)">
              <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
                <span class="live-dot"></span>
                <strong style="color:var(--fg)">Active Bench Run #${run.id}</strong>
                <span class="muted">${checked.size} of ${p.step_count} steps · N=${run.sample_count} samples</span>
                <div class="spacer"></div>
                <input type="text" class="text-in" id="run-batch" value="${esc(run.batch_id)}" placeholder="Batch ID" style="width:120px;min-height:30px;padding:3px 8px" />
              </div>
              ${
                manifestLines.length
                  ? `<details style="margin-top:9px;font-size:12px">
                      <summary style="cursor:pointer;color:var(--accent);font-weight:550;user-select:none">Dissected Sample Manifest — ${esc(manifestLines[0])}</summary>
                      ${
                        manifestLines.length > 1
                          ? `<div style="margin-top:6px;padding:8px 10px;border-radius:8px;background:var(--paper);display:flex;flex-direction:column;gap:4px;font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;line-height:1.45">
                              ${manifestLines.slice(1).map((ln) => `<div>${esc(ln)}</div>`).join("")}
                            </div>`
                          : ""
                      }
                    </details>`
                  : ""
              }
              <textarea class="text-in" id="run-notes" rows="2" placeholder="Run deviations, reagent lots, or observations (auto-saved)…" style="width:100%;margin-top:10px">${esc(run.deviation_notes)}</textarea>
            </div>`;
            })()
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
        <label class="field">Notes <textarea id="tk-notes" rows="3" placeholder="Optional note or sample list">${esc(t.notes || "")}</textarea></label>
        <div class="modal-btns">
          ${
            !isEdit
              ? `<button type="button" class="ghost-btn" id="tk-from-dissect" style="margin-right:auto">Upload Dissection Record…</button>`
              : ""
          }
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

      root.querySelector("#tk-from-dissect")?.addEventListener("click", () => {
        const curDate = dateIn.value || todayIso();
        closeSheet();
        openDissectionRecordSheet(curDate);
      });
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

  function arrayBufferToBase64(buf) {
    const bytes = new Uint8Array(buf);
    let bin = "";
    const chunk = 0x8000;
    for (let i = 0; i < bytes.length; i += chunk) {
      bin += String.fromCharCode(...bytes.subarray(i, i + chunk));
    }
    return btoa(bin);
  }

  function defaultSmart3SeqLmdSlug() {
    const exact = state.protocols.find((p) => p.slug === "smart_3seq2_lmd_tissue");
    if (exact) return exact.slug;
    const hit = state.protocols.find((p) => {
      const h = `${p.slug} ${p.title}`.toLowerCase();
      return h.includes("smart") && h.includes("3seq") && (h.includes("microdissect") || h.includes("lmd") || h.includes("tissue"));
    });
    return hit ? hit.slug : (state.protocols.find((p) => `${p.slug} ${p.title}`.toLowerCase().includes("3seq"))?.slug || "");
  }

  function openDissectionRecordSheet(defaultDate = null) {
    const initDate = defaultDate || todayIso();
    const defSop = defaultSmart3SeqLmdSlug();
    const projOpts =
      `<option value="">Auto-detect / None</option>` +
      activeProjects()
        .map((p) => `<option value="${esc(p.slug)}">${esc(p.name)}</option>`)
        .join("");
    const sopOpts =
      `<option value="">None</option>` +
      state.protocols
        .map((p) => `<option value="${esc(p.slug)}" ${p.slug === defSop ? "selected" : ""}>${esc(p.title)}</option>`)
        .join("");

    openSheet("Upload Dissection Record → Smart-3SEQ2 Task", `
      <form id="f-dissect-rec" class="modal-body">
        <label class="field">Filled Dissection Record (.xlsx or .csv)
          <input type="file" id="dr-file" accept=".xlsx,.csv,.tsv" required />
        </label>
        <div id="dr-preview" class="input-card" style="padding:11px 13px;font-size:12.5px;color:var(--mute)">
          Select a filled LCM dissection record sheet to parse filled strips &amp; tubes and create a <strong>Smart-3SEQ2 — Microdissected Tissue</strong> bench task.
        </div>
        <div class="field-grid">
          <label class="field">Scheduled Date <input type="date" id="dr-date" value="${esc(initDate)}" required /></label>
          <label class="field">Time (optional) <input type="time" id="dr-time" value="" /></label>
          <label class="field">Duration (min) <input type="number" id="dr-dur" min="5" step="5" value="180" /></label>
          <label class="field">Project <select id="dr-proj">${projOpts}</select></label>
        </div>
        <div id="dr-conflict" class="conflict-banner" hidden></div>
        <label class="field">Linked Protocol <select id="dr-sop">${sopOpts}</select></label>
        <label class="field">Bench Task Title
          <input type="text" id="dr-title" value="Smart-3SEQ2 — Microdissected Tissue" required />
        </label>
        <label class="field">Samples &amp; Strip Manifest
          <textarea id="dr-notes" rows="4" placeholder="Auto-filled from uploaded dissection record…"></textarea>
        </label>
        <label id="dr-q-wrap" style="display:none;align-items:center;gap:8px;font-size:12.5px;cursor:pointer;padding:6px 10px;border-radius:9px;background:var(--sidebar)">
          <input type="checkbox" id="dr-deduct-q" />
          <span id="dr-q-lbl">Also deduct matched captures from Dissection Queue</span>
        </label>
        <div class="modal-btns">
          <button type="button" class="ghost-btn" id="dr-cancel">Cancel</button>
          <button type="submit" class="primary-btn" id="dr-submit" disabled>Create Bench Task</button>
        </div>
      </form>
    `, (root) => {
      let cachedB64 = "";
      let cachedFilename = "";

      const fileIn = root.querySelector("#dr-file");
      const previewEl = root.querySelector("#dr-preview");
      const dateIn = root.querySelector("#dr-date");
      const confBox = root.querySelector("#dr-conflict");
      const projSel = root.querySelector("#dr-proj");
      const sopSel = root.querySelector("#dr-sop");
      const titleIn = root.querySelector("#dr-title");
      const notesIn = root.querySelector("#dr-notes");
      const durIn = root.querySelector("#dr-dur");
      const qWrap = root.querySelector("#dr-q-wrap");
      const qChk = root.querySelector("#dr-deduct-q");
      const qLbl = root.querySelector("#dr-q-lbl");
      const subBtn = root.querySelector("#dr-submit");

      const checkConflict = () => {
        const hits = eventsOnDate(dateIn.value);
        if (hits.length) {
          confBox.hidden = false;
          confBox.textContent = `⊘ Blocked date: ${hits.map((h) => `${h.title} (${fmtEventRange(h)})`).join(", ")}`;
        } else {
          confBox.hidden = true;
        }
      };
      dateIn.addEventListener("change", checkConflict);
      checkConflict();

      fileIn.addEventListener("change", async () => {
        const file = fileIn.files?.[0];
        cachedB64 = "";
        cachedFilename = "";
        subBtn.disabled = true;
        qWrap.style.display = "none";
        qChk.checked = false;
        if (!file) return;

        previewEl.innerHTML = `<span class="muted">Parsing <strong>${esc(file.name)}</strong>…</span>`;
        try {
          const b64 = arrayBufferToBase64(await file.arrayBuffer());
          const parsed = await api("/api/dissection-records/parse", {
            method: "POST",
            body: { filename: file.name, data_b64: b64 },
          });
          cachedB64 = b64;
          cachedFilename = file.name;
          subBtn.disabled = false;

          titleIn.value = parsed.suggested_title || "Smart-3SEQ2 — Microdissected Tissue";
          notesIn.value = parsed.suggested_notes || "";
          if (parsed.suggested_duration_min) durIn.value = parsed.suggested_duration_min;
          if (parsed.detected_project_slug && Array.from(projSel.options).some((o) => o.value === parsed.detected_project_slug)) {
            projSel.value = parsed.detected_project_slug;
          }
          if (parsed.protocol_slug && Array.from(sopSel.options).some((o) => o.value === parsed.protocol_slug)) {
            sopSel.value = parsed.protocol_slug;
          }

          if (parsed.matched_queue_captures > 0) {
            qWrap.style.display = "flex";
            qLbl.textContent = `Also deduct matched captures from Dissection Queue (${parsed.matched_queue_captures} queued ${parsed.matched_queue_captures === 1 ? "capture" : "captures"} across ${parsed.matched_queue_patients} ${parsed.matched_queue_patients === 1 ? "patient" : "patients"})`;
          }

          const srcText = (parsed.source_groups || [])
            .map((g) => `${g.sample_source} (${(g.targets || []).map((t) => `${t.count} ${t.short}`).join(", ")})`)
            .join(" · ");
          const tubeRowsHtml = (parsed.tubes || [])
            .map(
              (tb) => `<tr>
                <td>${esc(tb.strip_label)}</td>
                <td><code>${esc(tb.tube_order)}${tb.tube_number ? `#${esc(tb.tube_number)}` : ""}</code></td>
                <td><strong>${esc(tb.sample_id)}</strong></td>
                <td style="text-align:right">${tb.area ? Number(tb.area).toLocaleString() : "—"}</td>
                <td class="muted">${esc(tb.remark || "")}</td>
              </tr>`
            )
            .join("");

          previewEl.innerHTML = `
            <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;color:var(--fg)">
              <span class="chip blue">${parsed.tube_count} ${parsed.tube_count === 1 ? "tube" : "tubes"}</span>
              <span class="chip">${parsed.strip_count} ${parsed.strip_count === 1 ? "strip" : "strips"}</span>
              <span class="chip">${parsed.source_count} ${parsed.source_count === 1 ? "source" : "sources"}</span>
              ${parsed.detected_project_name ? `<span class="chip green">${esc(parsed.detected_project_name)}</span>` : ""}
            </div>
            <div style="margin-top:8px;color:var(--fg);line-height:1.45">${esc(srcText)}</div>
            <details style="margin-top:8px">
              <summary style="cursor:pointer;color:var(--accent);font-weight:550">Preview all ${parsed.tube_count} filled tubes</summary>
              <div class="table-card" style="margin-top:6px;max-height:210px;overflow:auto">
                <table class="clean-table" style="font-size:12px">
                  <thead><tr><th>Strip</th><th>Tube</th><th>Sample ID</th><th style="text-align:right">Area (µm²)</th><th>Remark</th></tr></thead>
                  <tbody>${tubeRowsHtml}</tbody>
                </table>
              </div>
            </details>
          `;
        } catch (err) {
          previewEl.innerHTML = `<span style="color:var(--rose)">${esc(err.message || "Could not parse dissection record")}</span>`;
        }
      });

      root.querySelector("#dr-cancel").addEventListener("click", closeSheet);
      root.querySelector("#f-dissect-rec").addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!cachedB64) return;
        subBtn.disabled = true;
        subBtn.textContent = "Creating…";
        try {
          const out = await api("/api/dissection-records/import", {
            method: "POST",
            body: {
              filename: cachedFilename,
              data_b64: cachedB64,
              scheduled_date: dateIn.value,
              start_time: root.querySelector("#dr-time").value,
              duration_min: Number(durIn.value || 180),
              project_slug: projSel.value || null,
              protocol_slug: sopSel.value,
              title: titleIn.value,
              notes: notesIn.value,
              deduct_dissection_queue: qChk.checked,
            },
          });
          closeSheet();
          const nTubes = out?.parsed?.tube_count || "";
          const qMsg = out?.deducted_queue_patients ? ` · updated ${out.deducted_queue_patients} queued patients` : "";
          toast(`Created Smart-3SEQ2 bench task${nTubes ? ` (${nTubes} tubes)` : ""}${qMsg}`);
          await loadAll();
        } catch (err) {
          subBtn.disabled = false;
          subBtn.textContent = "Create Bench Task";
          toast(err.message || "Failed to create bench task");
        }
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
      start_time: "",
      end_time: "",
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
        <div class="field-grid">
          <label class="field">Start Time (optional) <input type="time" id="ev-stime" value="${esc(ev.start_time || "")}" /></label>
          <label class="field">End Time (optional) <input type="time" id="ev-etime" value="${esc(ev.end_time || "")}" /></label>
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
          start_time: root.querySelector("#ev-stime").value,
          end_time: root.querySelector("#ev-etime").value,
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
      mapped_reads: "",
      transcripts_detected: "",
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
          <label class="field">Mapped Reads <input type="number" id="rl-mapped" value="${lib.mapped_reads ?? ""}" placeholder="e.g. 5300000" /></label>
          <label class="field">Transcripts Detected <input type="number" id="rl-tx" value="${lib.transcripts_detected ?? ""}" placeholder="e.g. 24500" /></label>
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
            mapped_reads: optVal("#rl-mapped"),
            transcripts_detected: optVal("#rl-tx"),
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
      <p>Signed in as <strong>${esc(u.display_name)}</strong> (${u.is_admin ? "Administrator" : "Member"})${state.cloudLite ? ` &middot; <span class="chip amber">Off-VPN Cloud Lite</span>` : ""}. Data is synced across all devices signed into this account.</p>

      ${
        state.cloudUrl && !state.cloudLite
          ? `<div class="modal-body" style="border-top:1px solid var(--line);padding-top:12px">
              <strong>Off-VPN Cloud Lite URL</strong>
              <p style="margin:2px 0 6px">Open this link on your iPhone, Mac, or Windows PC when off school VPN (Projects stay air-gapped on campus):</p>
              <div style="display:flex;gap:8px">
                <input type="text" class="text-in" value="${esc(state.cloudUrl)}" readonly style="flex:1;background:var(--field)" />
                <button type="button" class="ghost-btn" id="btn-copy-cloud-url">Copy</button>
              </div>
            </div>`
          : ""
      }

      ${
        state.cloudLite
          ? ""
          : `<form id="f-acc-pdir" class="modal-body" style="border-top:1px solid var(--line);padding-top:12px">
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
            </form>`
      }

      ${
        u.is_admin && !state.cloudLite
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
      root.querySelector("#btn-copy-cloud-url")?.addEventListener("click", async () => {
        try { await navigator.clipboard.writeText(state.cloudUrl); } catch (_) {}
        toast("Copied Off-VPN Cloud Lite URL");
      });

      root.querySelector("#f-acc-pdir")?.addEventListener("submit", async (e) => {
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

      root.querySelector("#f-acc-pw")?.addEventListener("submit", async (e) => {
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
      renderTimers();
    });
    $("#shade").addEventListener("click", () => $("#shell").classList.remove("drawer-open"));

    // Sidebar & mobile nav clicks
    document.addEventListener("click", (e) => {
      const navBtn = e.target.closest("[data-nav]");
      if (navBtn) {
        navigate(navBtn.dataset.nav);
        return;
      }
      const topTimerPill = e.target.closest("#top-side-timer-pill");
      if (topTimerPill) {
        if (window.innerWidth <= 840) $("#shell").classList.add("drawer-open");
        else $("#shell").classList.remove("folded");
        renderTimers();
        return;
      }
      if (!e.target.closest("#dissect-pop") && !e.target.closest("[data-q-open]")) {
        closeDissectPopover();
      }
    });
    $("#body-scroll")?.addEventListener("scroll", closeDissectPopover, { passive: true });

    // Top bar primary contextual button
    $("#bar-primary-btn").addEventListener("click", async () => {
      if (state.view === "today") openTaskSheet();
      else if (state.view === "experiments") openStampSheet();
      else if (state.view === "projects") {
        if (state.cloudLite) {
          navigate("today");
        } else if (state.subProject) {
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
          state.rnaType === "BULK" ? "BULK" : "LCM"
        );
      } else if (state.view === "dissection") {
        if (state.cloudLite) navigate("today");
        else openDissectionConfigSheet();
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

    // Sidebar MM:SS Timer controls (typed minutes + Start/Pause/Resume + Reset)
    const minIn = $("#side-timer-min");
    const parseTypedSeconds = () => {
      const v = parseFloat(minIn?.value || "0");
      return isFinite(v) && v > 0 ? Math.max(1, Math.round(v * 60)) : 60;
    };
    minIn?.addEventListener("input", () => {
      const st = state.sideTimer;
      if (!st.running || st.paused || st.done) {
        const sec = parseTypedSeconds();
        st.total = sec;
        st.remaining = sec;
        st.running = false;
        st.paused = false;
        st.done = false;
        renderTimers();
      }
    });
    $("#side-timer-form")?.addEventListener("submit", (e) => {
      e.preventDefault();
      const st = state.sideTimer;
      const typedSec = parseTypedSeconds();
      // If user pressed Enter directly inside the minutes input while running, apply the newly typed duration
      if (document.activeElement === minIn && (!st.running || typedSec !== st.total)) {
        st.total = typedSec;
        st.remaining = typedSec;
        st.running = true;
        st.paused = false;
        st.done = false;
        st.last = Date.now();
        minIn.blur();
        renderTimers();
        return;
      }
      if (st.done || !st.running) {
        const dur = st.done ? typedSec : (st.remaining > 0 ? st.remaining : typedSec);
        st.total = typedSec;
        st.remaining = dur;
        st.running = true;
        st.paused = false;
        st.done = false;
        st.last = Date.now();
      } else {
        st.paused = !st.paused;
        st.last = Date.now();
      }
      renderTimers();
    });
    $("#side-timer-reset")?.addEventListener("click", () => {
      const sec = parseTypedSeconds();
      state.sideTimer = {
        label: "",
        remaining: sec,
        total: sec,
        running: false,
        paused: false,
        done: false,
        last: Date.now(),
      };
      renderTimers();
    });

    // Synced Sidebar Lab Memo auto-save
    let memoDeb = null;
    let memoFade = null;
    const saveMemoNow = async (val) => {
      if ((state.sidebarPrefs?.scratchpad || "") === val) return;
      state.sidebarPrefs.scratchpad = val;
      await api("/api/sidebar-prefs", { method: "PUT", body: { scratchpad: val } });
      const st = $("#memo-status");
      if (st) {
        st.textContent = "Saved";
        clearTimeout(memoFade);
        memoFade = setTimeout(() => (st.textContent = ""), 1400);
      }
    };
    const memoEl = $("#side-memo");
    memoEl?.addEventListener("input", () => {
      clearTimeout(memoDeb);
      memoDeb = setTimeout(() => saveMemoNow(memoEl.value), 450);
    });
    memoEl?.addEventListener("blur", () => {
      clearTimeout(memoDeb);
      saveMemoNow(memoEl.value);
    });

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

    // Peek-style keyboard shortcuts: '/' to filter, 'Esc' to close modal or step back, plus H&E viewer keys
    document.addEventListener("keydown", (e) => {
      const inField = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
      const modalOpen = $("#modal-bg").classList.contains("show");
      const histoOpen =
        state.view === "projects" &&
        Boolean(state.subProject) &&
        (state.projectTab || "overview") === "lcm" &&
        Boolean(state.histo.openBlockId) &&
        !modalOpen;
      const dissectOpen =
        state.view === "dissection" &&
        !state.cloudLite &&
        !modalOpen;

      if (e.key === "/" && !inField && !modalOpen) {
        e.preventDefault();
        $("#global-search").focus();
        return;
      }

      if (histoOpen && !inField) {
        if (e.key === "Escape") {
          e.preventDefault();
          if (state.histo.hitFeature) {
            state.histo.hitFeature = null;
            redrawHistoSvgAndHud();
          } else if (state.histo.fullscreen) {
            state.histo.fullscreen = false;
            document.querySelector("#histo-viewer-pane")?.classList.remove("is-fullscreen");
            const fsBtn = document.querySelector("#hv-btn-fs");
            if (fsBtn) fsBtn.innerHTML = "&#9974; Full";
          } else {
            closeHistoViewer();
          }
          return;
        }
        if (e.key === "0" && osdViewer) {
          e.preventDefault();
          osdViewer.viewport.goHome();
          return;
        }
        if ((e.key === "f" || e.key === "F") && !e.metaKey && !e.ctrlKey) {
          e.preventDefault();
          document.querySelector("#hv-btn-fs")?.click();
          return;
        }
        if ((e.key === "h" || e.key === "H") && !e.metaKey && !e.ctrlKey) {
          e.preventDefault();
          toggleAllHistoOverlays();
          return;
        }
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault();
          stepHistoPatient(e.key === "ArrowRight" ? 1 : -1);
          return;
        }
      }

      if (dissectOpen && !inField) {
        if (e.key === "Escape") {
          e.preventDefault();
          if (state.dissection.drawMode || state.dissection.draftPts.length) {
            cancelDissectDraft();
          } else if (state.dissection.hitFeature) {
            state.dissection.hitFeature = null;
            redrawDissectSvgAndHud();
          } else if (state.dissection.fullscreen) {
            state.dissection.fullscreen = false;
            document.querySelector("#dissect-workstation")?.classList.remove("is-fullscreen");
            const fsBtn = document.querySelector("#dv-btn-fs");
            if (fsBtn) fsBtn.innerHTML = "&#9974; Full";
          }
          return;
        }
        if (e.key === "Enter" && state.dissection.drawMode && state.dissection.draftPts.length >= 3) {
          e.preventDefault();
          finishDissectDraftPolygon();
          return;
        }
        if (e.key === "0" && osdViewer) {
          e.preventDefault();
          osdViewer.viewport.goHome();
          return;
        }
        if ((e.key === "p" || e.key === "P") && !e.metaKey && !e.ctrlKey) {
          e.preventDefault();
          toggleDissectDrawMode();
          return;
        }
        if ((e.key === "v" || e.key === "V") && !e.metaKey && !e.ctrlKey) {
          e.preventDefault();
          state.dissection.showAnnotations = !state.dissection.showAnnotations;
          redrawDissectSvgAndHud();
          renderDissectRightPane();
          return;
        }
        if ((e.key === "h" || e.key === "H") && !e.metaKey && !e.ctrlKey) {
          e.preventDefault();
          toggleAllDissectOverlays();
          return;
        }
        if ((e.key === "f" || e.key === "F") && !e.metaKey && !e.ctrlKey) {
          e.preventDefault();
          document.querySelector("#dv-btn-fs")?.click();
          return;
        }
        if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
          e.preventDefault();
          stepDissectBlock(e.key === "ArrowRight" ? 1 : -1);
          return;
        }
      }

      if (e.key === "Escape") {
        if ($("#dissect-pop") && !$("#dissect-pop").hidden) {
          closeDissectPopover();
        } else if (modalOpen) {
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
    $("#account-label").textContent = state.cloudLite ? `@${user.display_name} · Off-VPN` : `@${user.display_name}`;
    $("#auth-screen").hidden = true;
    $("#shell").hidden = false;
    await loadAll();
    if (!state.cloudLite) {
      try {
        const st = await api("/api/system/update-status?check=false");
        $("#update-dot").hidden = !st.update_available;
      } catch (_) {}
    }
  }

  async function boot() {
    initTheme();
    bindShell();
    const auth = await api("/api/auth/status");
    state.serverShellVersion = auth.shell_version || 3;
    state.cloudLite = Boolean(auth.cloud_lite);
    state.cloudUrl = auth.cloud_url || "";
    if (!auth.authenticated) {
      showAuthScreen(Boolean(auth.setup_required));
      return;
    }
    await enterAuthenticatedApp(auth.user);
  }

  /* =========================================================
     SHARED OPENSEADRAGON 4.1.1 HELPERS & GEOMETRY
     ========================================================= */
  let _osdLoadPromise = null;
  let osdViewer = null;
  let osdOverlayTiledImage = null;
  let _activeOsdSlideKey = "";
  let _histoLoadSeq = 0;
  let _dissectLoadSeq = 0;
  let _osdOverlayToken = 0;
  let _histoHitSeq = 0;

  function ensureOpenSeadragon() {
    if (window.OpenSeadragon) return Promise.resolve(window.OpenSeadragon);
    if (_osdLoadPromise) return _osdLoadPromise;
    _osdLoadPromise = new Promise((resolve, reject) => {
      const s = document.createElement("script");
      s.src = "/static/vendor/openseadragon.min.js?v=0.9.1";
      s.onload = () =>
        window.OpenSeadragon ? resolve(window.OpenSeadragon) : reject(new Error("OpenSeadragon failed to initialize"));
      s.onerror = () => {
        _osdLoadPromise = null;
        reject(new Error("Failed to load OpenSeadragon viewer script"));
      };
      document.head.appendChild(s);
    });
    return _osdLoadPromise;
  }

  function _getOsdBaseItem() {
    return osdViewer && osdViewer.world && osdViewer.world.getItemCount() > 0 ? osdViewer.world.getItemAt(0) : null;
  }

  function _dropExtraOsdOverlayLayers(keepItem = null) {
    if (!osdViewer || !osdViewer.world) return;
    const base = _getOsdBaseItem();
    for (let i = osdViewer.world.getItemCount() - 1; i >= 1; i--) {
      const it = osdViewer.world.getItemAt(i);
      if (it && it !== base && it !== keepItem) {
        try {
          osdViewer.world.removeItem(it);
        } catch (_) {}
      }
    }
  }

  function urlsafeB64Json(obj) {
    const raw = btoa(unescape(encodeURIComponent(JSON.stringify(obj))));
    return raw.replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
  }

  function calcRingAreaPx2(pts) {
    if (!pts || pts.length < 3) return 0;
    let cross = 0;
    for (let i = 0; i < pts.length; i++) {
      const [x1, y1] = pts[i];
      const [x2, y2] = pts[(i + 1) % pts.length];
      cross += x1 * y2 - x2 * y1;
    }
    return 0.5 * Math.abs(cross);
  }

  function fmtAreaUm2(areaUm2, areaPx2) {
    if (areaUm2 != null && isFinite(areaUm2) && areaUm2 > 0) {
      return `${Math.round(areaUm2).toLocaleString()} µm²`;
    }
    if (areaPx2 != null && isFinite(areaPx2) && areaPx2 > 0) {
      return `${Math.round(areaPx2).toLocaleString()} px²`;
    }
    return "0 µm²";
  }

  function imagePtToScreen(ix, iy) {
    const base = _getOsdBaseItem();
    if (!base) return null;
    const pt = base.imageToViewerElementCoordinates(new window.OpenSeadragon.Point(ix, iy));
    return [pt.x, pt.y];
  }

  function screenEventToImagePt(ev, containerEl, infoObj) {
    const base = _getOsdBaseItem();
    if (!base) return null;
    const rect = containerEl.getBoundingClientRect();
    const webPt = new window.OpenSeadragon.Point(ev.clientX - rect.left, ev.clientY - rect.top);
    const imgPt = base.viewerElementToImageCoordinates(webPt);
    if (!infoObj) return [imgPt.x, imgPt.y];
    return [
      Math.max(0, Math.min(infoObj.width, imgPt.x)),
      Math.max(0, Math.min(infoObj.height, imgPt.y)),
    ];
  }

  function _ringsToSvgPath(rings) {
    const segs = [];
    for (const ring of rings || []) {
      const scr = (ring || []).map(([x, y]) => imagePtToScreen(x, y)).filter(Boolean);
      if (scr.length < 2) continue;
      segs.push(
        `M${scr[0][0].toFixed(1)},${scr[0][1].toFixed(1)}` +
          scr
            .slice(1)
            .map((p) => `L${p[0].toFixed(1)},${p[1].toFixed(1)}`)
            .join("") +
          (scr.length >= 3 ? "Z" : "")
      );
    }
    return segs.join(" ");
  }

  function _pointInRingJs(ring, x, y) {
    if (!ring || ring.length < 3) return false;
    let inside = false;
    for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
      const xi = ring[i][0], yi = ring[i][1];
      const xj = ring[j][0], yj = ring[j][1];
      const intersect = yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / ((yj - yi) || 1e-12) + xi;
      if (intersect) inside = !inside;
    }
    return inside;
  }

  function _pointInMultiPolyJs(polys, x, y) {
    for (const poly of polys || []) {
      if (!poly || !poly.length) continue;
      if (_pointInRingJs(poly[0], x, y)) {
        let inHole = false;
        for (let k = 1; k < poly.length; k++) {
          if (_pointInRingJs(poly[k], x, y)) {
            inHole = true;
            break;
          }
        }
        if (!inHole) return true;
      }
    }
    return false;
  }

  function updateScalebarOnEl(sbEl, info) {
    const base = _getOsdBaseItem();
    if (!sbEl || !osdViewer || !osdViewer.viewport || !base || !info) {
      if (sbEl) sbEl.hidden = true;
      return;
    }
    let imgZoom = 1;
    try {
      imgZoom = base.viewportToImageZoom(osdViewer.viewport.getZoom(true));
    } catch (_) {
      sbEl.hidden = true;
      return;
    }
    if (!imgZoom || !isFinite(imgZoom) || imgZoom <= 0) {
      sbEl.hidden = true;
      return;
    }
    sbEl.hidden = false;
    const zoomLabel = info.objective
      ? ` · ${(imgZoom * Number(info.objective)).toFixed(1)}&times;`
      : ` · ${(imgZoom * 100).toFixed(imgZoom < 0.1 ? 1 : 0)}%`;
    if (info.mpp_x) {
      const umPerPx = info.mpp_x / imgZoom;
      const targetUm = umPerPx * 110;
      const steps = [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2000, 5000, 10000, 20000, 50000];
      const bestUm = steps.find((v) => v >= targetUm * 0.5) || Math.max(1, Math.round(targetUm));
      const barPx = Math.max(1, Math.round(bestUm / umPerPx));
      const label = bestUm >= 1000 ? `${bestUm / 1000} mm` : `${bestUm} µm`;
      sbEl.innerHTML = `<div>${esc(label)}${zoomLabel}</div><div class="histo-scalebar-line" style="width:${barPx}px"></div>`;
    } else {
      const pxSpan = Math.max(1, Math.round(100 / imgZoom));
      sbEl.innerHTML = `<div>${pxSpan.toLocaleString()} px${zoomLabel}</div><div class="histo-scalebar-line" style="width:100px"></div>`;
    }
  }

  function flyToRoi(roi) {
    const base = _getOsdBaseItem();
    if (!osdViewer || !osdViewer.viewport || !base || !roi?.polys?.length) return;
    let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
    for (const poly of roi.polys) {
      for (const [x, y] of poly[0] || []) {
        if (x < minX) minX = x;
        if (y < minY) minY = y;
        if (x > maxX) maxX = x;
        if (y > maxY) maxY = y;
      }
    }
    if (!isFinite(minX)) return;
    const padX = Math.max(120, (maxX - minX) * 0.45);
    const padY = Math.max(120, (maxY - minY) * 0.45);
    const rect = base.imageToViewportRectangle(
      minX - padX,
      minY - padY,
      maxX - minX + padX * 2,
      maxY - minY + padY * 2
    );
    osdViewer.viewport.fitBounds(rect);
  }

  function _createStandardOsd(OSD, stageEl, projEnc, slideEnc, info) {
    return OSD({
      element: stageEl,
      showNavigationControl: false,
      showNavigator: true,
      navigatorPosition: "BOTTOM_RIGHT",
      navigatorSizeRatio: 0.145,
      navigatorMaintainSizeRatio: true,
      navigatorBackground: "#17181a",
      navigatorBorderColor: "#ffffff52",
      navigatorDisplayRegionColor: "#0a84ff",
      animationTime: 0.25,
      springStiffness: 9,
      zoomPerScroll: 1.35,
      blendTime: 0.06,
      maxZoomPixelRatio: 4,
      visibilityRatio: 0.2,
      constrainDuringPan: false,
      imageLoaderLimit: 8,
      timeout: 60000,
      smoothTileEdgesMinZoom: Infinity,
      subPixelRoundingForTransparency: OSD.SUBPIXEL_ROUNDING_OCCURRENCES?.ALWAYS,
      gestureSettingsMouse: { clickToZoom: false, dblClickToZoom: true },
      tileSources: {
        width: info.width,
        height: info.height,
        tileSize: info.tile_size,
        tileOverlap: info.overlap,
        minLevel: 0,
        maxLevel: info.max_level,
        getTileUrl: (level, x, y) =>
          `/api/projects/${projEnc}/histo/slides/${slideEnc}/tiles/${level}/${x}_${y}.jpg`,
      },
    });
  }

  /* =========================================================
     1. PROJECT -> PATIENT -> H&E VIEWER (#4A: CLEAN VIEWER + LAYERS ONLY)
     ========================================================= */

  function destroyHistoOsd(resetOpen = false) {
    ++_osdOverlayToken;
    ++_histoHitSeq;
    if (osdViewer && state.view !== "dissection") {
      try {
        osdViewer.destroy();
      } catch (_) {}
      osdViewer = null;
      osdOverlayTiledImage = null;
      _activeOsdSlideKey = "";
    }
    if (resetOpen) {
      ++_histoLoadSeq;
      state.histo.openBlockId = "";
      state.histo.slideId = "";
      state.histo.loadingSlideId = "";
      state.histo.loadError = "";
      state.histo.slideInfo = null;
      state.histo.patientSlides = [];
      state.histo.fullscreen = false;
      state.histo.hitFeature = null;
      state.histo.activeOverlays = new Set();
      state.histo.hiddenOverlayClasses = new Set();
    }
  }

  function closeHistoViewer() {
    destroyHistoOsd(true);
    renderCanvas();
  }

  async function openHistoForPatient(proj, blockId) {
    const reqSeq = ++_histoLoadSeq;
    const wasClosed = !state.histo.openBlockId;
    destroyHistoOsd(false);
    state.histo.openBlockId = blockId;
    state.histo.slideId = "";
    state.histo.loadingSlideId = "__patient__";
    state.histo.loadError = "";
    state.histo.slideInfo = null;
    state.histo.patientSlides = [];
    state.histo.hitFeature = null;
    state.histo.activeOverlays = new Set();
    state.histo.hiddenOverlayClasses = new Set();

    if (wasClosed) {
      renderCanvas();
    } else {
      document.querySelectorAll("[data-blk-row]").forEach((tr) => {
        tr.classList.toggle("is-viewing-histo", tr.dataset.blkRow === blockId);
      });
      document.querySelectorAll("[data-open-he]").forEach((btn) => {
        btn.classList.toggle("is-active", btn.dataset.openHe === blockId);
      });
      const existingPane = document.querySelector("#histo-viewer-pane");
      if (existingPane) {
        existingPane.dataset.blockId = blockId;
        existingPane.dataset.slideKey = "";
        existingPane.innerHTML = `<div style="padding:28px;color:var(--mute);font-size:13px">Loading H&amp;E slide for <strong>${esc(blockId)}</strong>…</div>`;
      }
    }

    const pane = document.querySelector("#histo-viewer-pane");
    if (!pane) return;

    try {
      const patData = await api(
        `/api/projects/${encodeURIComponent(proj.slug)}/histo/patients/${encodeURIComponent(blockId)}`
      );
      if (reqSeq !== _histoLoadSeq || state.histo.openBlockId !== blockId || state.subProject !== proj.slug) return;
      const wsiSlides = (patData.slides || []).filter((s) => s.kind === "wsi");
      state.histo.patientSlides = wsiSlides;
      if (!wsiSlides.length) {
        toast(`No H&E whole-slide scan matched for ${blockId}`);
        closeHistoViewer();
        return;
      }
      await loadHistoSlideIntoPane(proj, blockId, wsiSlides[0].slide_id, reqSeq);
    } catch (err) {
      if (reqSeq !== _histoLoadSeq) return;
      state.histo.loadingSlideId = "";
      state.histo.loadError = err.message || "Unable to load patient H&E slide";
      const errPane = document.querySelector("#histo-viewer-pane");
      if (errPane) {
        errPane.innerHTML = `<div style="padding:28px;font-size:13px"><strong class="danger-text">Unable to open H&amp;E slide</strong><div class="muted" style="margin-top:6px">${esc(state.histo.loadError)}</div></div>`;
      }
    }
  }

  async function loadHistoSlideIntoPane(proj, blockId, slideId, reqSeq = ++_histoLoadSeq) {
    destroyHistoOsd(false);
    state.histo.slideId = "";
    state.histo.loadingSlideId = slideId;
    state.histo.loadError = "";
    state.histo.slideInfo = null;
    state.histo.hitFeature = null;
    state.histo.activeOverlays = new Set();
    state.histo.hiddenOverlayClasses = new Set();

    const loadingPane = document.querySelector("#histo-viewer-pane");
    if (loadingPane) {
      loadingPane.dataset.blockId = blockId;
      loadingPane.dataset.slideKey = "";
      loadingPane.innerHTML = `<div style="padding:28px;color:var(--mute);font-size:13px">Opening H&amp;E scan for <strong>${esc(blockId)}</strong>…</div>`;
    }

    let info;
    try {
      info = await api(`/api/projects/${encodeURIComponent(proj.slug)}/histo/slides/${encodeURIComponent(slideId)}/info`);
    } catch (err) {
      if (reqSeq !== _histoLoadSeq) return;
      state.histo.loadingSlideId = "";
      state.histo.loadError = err.message || "Failed to load slide metadata";
      const errPane = document.querySelector("#histo-viewer-pane");
      if (errPane) {
        errPane.innerHTML = `<div style="padding:28px;font-size:13px"><strong class="danger-text">Failed to load H&amp;E slide</strong><div class="muted" style="margin-top:6px">${esc(state.histo.loadError)}</div></div>`;
      }
      return;
    }

    if (reqSeq !== _histoLoadSeq || state.histo.openBlockId !== blockId || state.subProject !== proj.slug) return;
    state.histo.loadingSlideId = "";
    state.histo.slideId = slideId;
    state.histo.slideInfo = info;

    const pane = document.querySelector("#histo-viewer-pane");
    const tableRoot = document.querySelector("#canvas");
    const allBlocks = state.projectRnaSummary?.patients || state.projectRnaSummary?.lcm_blocks || [];
    if (pane && tableRoot) {
      await mountHistoViewerPane(pane, proj, allBlocks);
    }
  }

  function stepHistoPatient(delta) {
    const proj = activeProjects().find((p) => p.slug === state.subProject);
    const sum = state.projectRnaSummary;
    if (!proj || !sum) return;
    const histoMap = sum.histo?.patient_summary || {};
    const rows = Array.from(document.querySelectorAll("[data-blk-row]"))
      .map((tr) => tr.dataset.blkRow)
      .filter((bid) => (histoMap[bid]?.wsi_count || 0) > 0);
    if (!rows.length) return;
    const curIdx = rows.indexOf(state.histo.openBlockId);
    const nextIdx = curIdx < 0 ? 0 : (curIdx + delta + rows.length) % rows.length;
    openHistoForPatient(proj, rows[nextIdx]);
  }

  function refreshOsdReferenceOverlayLayer(projSlug = state.subProject, ovState = state.histo) {
    const token = ++_osdOverlayToken;
    ++_histoHitSeq;
    const info = ovState === state.histo ? state.histo.slideInfo : state.dissection.detail?.wsi_info;
    if (!osdViewer || !info || !projSlug || !_getOsdBaseItem()) return;
    const activeIds = Array.from(ovState.activeOverlays).slice(0, 12);
    if (!activeIds.length) {
      osdOverlayTiledImage = null;
      _dropExtraOsdOverlayLayers(null);
      return;
    }
    const styleB64 = urlsafeB64Json({
      o: activeIds,
      h: Array.from(ovState.hiddenOverlayClasses),
      fo: ovState.overlayOpacity,
    });
    const projEnc = encodeURIComponent(projSlug);
    const slideEnc = encodeURIComponent(info.slide_id);
    osdViewer.addTiledImage({
      tileSource: {
        width: info.width,
        height: info.height,
        tileSize: info.tile_size,
        tileOverlap: info.overlap,
        minLevel: 0,
        maxLevel: info.max_level,
        getTileUrl: (level, x, y) =>
          `/api/projects/${projEnc}/histo/slides/${slideEnc}/overlay-tiles/${level}/${x}_${y}.png?s=${styleB64}`,
      },
      x: 0,
      y: 0,
      width: 1,
      opacity: 1,
      success: (ev) => {
        if (token !== _osdOverlayToken || !osdViewer) {
          try {
            osdViewer?.world?.removeItem(ev.item);
          } catch (_) {}
          return;
        }
        osdOverlayTiledImage = ev.item;
        const dropOld = () => {
          if (token === _osdOverlayToken) _dropExtraOsdOverlayLayers(ev.item);
        };
        ev.item.addOnceHandler("fully-loaded-change", dropOld);
        setTimeout(dropOld, 1800);
      },
    });
  }

  async function toggleSingleHistoOverlay(overlayId, enable) {
    if (!state.subProject) return;
    const curProj = state.subProject;
    const curSlide = state.histo.slideId;
    if (enable) {
      if (state.histo.activeOverlays.size >= 12 && !state.histo.activeOverlays.has(overlayId)) {
        toast("Maximum 12 simultaneous overlay layers");
        renderHistoInspector();
        return;
      }
      state.histo.activeOverlays.add(overlayId);
      if (!state.histo.overlayMeta[overlayId]) {
        try {
          const meta = await api(
            `/api/projects/${encodeURIComponent(curProj)}/histo/overlays/${encodeURIComponent(overlayId)}`
          );
          if (state.subProject !== curProj) return;
          state.histo.overlayMeta[overlayId] = meta;
        } catch (err) {
          if (state.subProject === curProj && state.histo.slideId === curSlide) {
            state.histo.activeOverlays.delete(overlayId);
          }
          toast(err.message || "Failed to load GeoJSON overlay");
        }
      }
    } else {
      state.histo.activeOverlays.delete(overlayId);
      state.histo.hitFeature = null;
    }
    if (state.subProject !== curProj || state.histo.slideId !== curSlide) return;
    refreshOsdReferenceOverlayLayer(curProj, state.histo);
    redrawHistoSvgAndHud();
    renderHistoInspector();
  }

  async function toggleAllHistoOverlays() {
    const ovs = (state.histo.slideInfo?.overlays || []).slice(0, 12);
    if (!ovs.length || !state.subProject) return;
    const curProj = state.subProject;
    const curSlide = state.histo.slideId;
    if (state.histo.activeOverlays.size > 0) {
      state.histo.activeOverlays.clear();
      state.histo.hitFeature = null;
      refreshOsdReferenceOverlayLayer(curProj, state.histo);
      redrawHistoSvgAndHud();
      renderHistoInspector();
    } else {
      for (const ov of ovs) state.histo.activeOverlays.add(ov.id);
      await Promise.all(
        ovs.map(async (ov) => {
          if (state.histo.overlayMeta[ov.id]) return;
          try {
            state.histo.overlayMeta[ov.id] = await api(
              `/api/projects/${encodeURIComponent(curProj)}/histo/overlays/${encodeURIComponent(ov.id)}`
            );
          } catch (_) {
            state.histo.activeOverlays.delete(ov.id);
          }
        })
      );
      if (state.subProject !== curProj || state.histo.slideId !== curSlide) return;
      refreshOsdReferenceOverlayLayer(curProj, state.histo);
      redrawHistoSvgAndHud();
      renderHistoInspector();
    }
  }

  function _renderHitFeatureSvgParts(hf) {
    const parts = [];
    if (!hf?.rings?.length) return parts;
    const hk = Number(hf.kind || 0);
    if (hk === 2) {
      for (const ring of hf.rings) {
        const sp = ring[0] ? imagePtToScreen(ring[0][0], ring[0][1]) : null;
        if (sp) {
          parts.push(`<circle cx="${sp[0].toFixed(1)}" cy="${sp[1].toFixed(1)}" r="7" fill="rgba(255,255,255,0.18)" stroke="#ffffff" stroke-width="2.4" />`);
        }
      }
    } else if (hk === 1) {
      for (const ring of hf.rings) {
        const scr = ring.map(([x, y]) => imagePtToScreen(x, y)).filter(Boolean);
        if (scr.length >= 2) {
          const ptsAttr = scr.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
          parts.push(`<polyline points="${ptsAttr}" fill="none" stroke="#ffffff" stroke-width="2.6" stroke-dasharray="5,3" />`);
        }
      }
    } else {
      const dHit = _ringsToSvgPath(hf.rings);
      if (dHit) {
        parts.push(`<path d="${dHit}" fill-rule="evenodd" fill="rgba(255,255,255,0.12)" stroke="#ffffff" stroke-width="2.4" stroke-dasharray="5,3" />`);
      }
    }
    return parts;
  }

  function _updateHitCardDom(hitCard, hf, onClear) {
    if (!hitCard) return;
    if (!hf) {
      hitCard.hidden = true;
      return;
    }
    hitCard.hidden = false;
    const mRows = (hf.measurements || [])
      .slice(0, 10)
      .map(([k, v]) => `<div style="display:flex;justify-content:space-between;gap:10px"><span style="opacity:0.75">${esc(k)}</span><strong>${esc(String(v))}</strong></div>`)
      .join("");
    hitCard.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;margin-bottom:4px">
        <span><span style="display:inline-block;width:8px;height:8px;border-radius:50%;background:${esc(hf.color)};margin-right:5px"></span><strong>${esc(hf.class)}</strong> <span style="opacity:0.7">(${esc(hf.overlay)})</span></span>
        <button type="button" class="hv-hit-close-btn" style="border:0;background:transparent;color:#fff;cursor:pointer;font-size:14px">&times;</button>
      </div>
      ${mRows || `<div style="opacity:0.7">No extra measurements</div>`}
    `;
    hitCard.querySelector(".hv-hit-close-btn")?.addEventListener("click", onClear);
  }

  function redrawHistoSvgAndHud() {
    const svg = document.querySelector("#histo-svg-layer");
    const hitCard = document.querySelector("#histo-hit-card");
    updateScalebarOnEl(document.querySelector("#histo-scalebar"), state.histo.slideInfo);
    if (!svg || !osdViewer || !osdViewer.viewport || !_getOsdBaseItem()) return;
    svg.innerHTML = _renderHitFeatureSvgParts(state.histo.hitFeature).join("");
    _updateHitCardDom(hitCard, state.histo.hitFeature, () => {
      state.histo.hitFeature = null;
      redrawHistoSvgAndHud();
    });
  }

  function renderHistoInspector() {
    const insp = document.querySelector("#histo-inspector");
    if (!insp) return;
    insp.hidden = !state.histo.sideOpen;
    if (!state.histo.sideOpen) return;

    const info = state.histo.slideInfo;
    const ovs = info?.overlays || [];
    const ovHtml = !ovs.length
      ? `<div class="muted" style="font-size:11.5px">No reference GeoJSON layers matched for this H&amp;E slide.</div>`
      : ovs
          .map((ov) => {
            const on = state.histo.activeOverlays.has(ov.id);
            const meta = state.histo.overlayMeta[ov.id];
            const clsHtml =
              on && meta?.classes?.length
                ? `<div style="margin-top:5px;padding-left:14px;display:flex;flex-direction:column;gap:3px">
                    ${meta.classes
                      .map(
                        (c) => `<label style="display:flex;align-items:center;gap:6px;font-size:11px;cursor:pointer">
                          <input type="checkbox" data-ov-cls="${esc(c.raw_name)}" ${!state.histo.hiddenOverlayClasses.has(c.raw_name) ? "checked" : ""} />
                          <span style="width:8px;height:8px;border-radius:50%;background:${esc(c.color)};flex-shrink:0"></span>
                          <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(c.name)}">${esc(c.name)}</span>
                          <span class="muted">${c.count.toLocaleString()}</span>
                        </label>`
                      )
                      .join("")}
                  </div>`
                : "";
            return `<div style="padding:6px 8px;border-radius:8px;border:1px solid var(--line);background:var(--sidebar)">
              <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-weight:560">
                <input type="checkbox" data-ov-toggle="${esc(ov.id)}" ${on ? "checked" : ""} />
                <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(ov.name)}">${esc(ov.label)}</span>
                <span class="muted" style="font-weight:450;font-size:10.5px">${ov.size_kb.toLocaleString()} KB</span>
              </label>
              ${clsHtml}
            </div>`;
          })
          .join("");

    insp.innerHTML = `
      <div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:8px">
          <strong style="font-size:12.5px">Reference Layers (${ovs.length})</strong>
          ${
            state.histo.activeOverlays.size
              ? `<label style="display:flex;align-items:center;gap:4px;font-size:10.5px" title="Overlay fill opacity">
                  Fill <input type="range" id="hv-ov-opac" min="0" max="75" step="5" value="${Math.round(state.histo.overlayOpacity * 100)}" style="width:58px" />
                </label>`
              : ""
          }
        </div>
        <div style="display:flex;flex-direction:column;gap:6px">${ovHtml}</div>
      </div>
    `;

    insp.querySelectorAll("[data-ov-toggle]").forEach((chk) =>
      chk.addEventListener("change", () => toggleSingleHistoOverlay(chk.dataset.ovToggle, chk.checked))
    );
    insp.querySelectorAll("[data-ov-cls]").forEach((chk) =>
      chk.addEventListener("change", () => {
        const cname = chk.dataset.ovCls;
        if (chk.checked) state.histo.hiddenOverlayClasses.delete(cname);
        else state.histo.hiddenOverlayClasses.add(cname);
        refreshOsdReferenceOverlayLayer(state.subProject, state.histo);
      })
    );
    insp.querySelector("#hv-ov-opac")?.addEventListener("change", (e) => {
      state.histo.overlayOpacity = Number(e.target.value) / 100;
      refreshOsdReferenceOverlayLayer(state.subProject, state.histo);
    });
  }

  async function mountHistoViewerPane(paneEl, proj, allBlocks) {
    const bid = state.histo.openBlockId;
    const pat = allBlocks.find((b) => b.block_id === bid);
    const info = state.histo.slideInfo;
    if (!pat) return;

    if (!info) {
      paneEl.innerHTML = `<div style="padding:28px;color:var(--mute);font-size:13px">Loading H&amp;E slide for <strong>${esc(bid)}</strong>…</div>`;
      return;
    }

    const targetSlideKey = `pat::${proj.slug}::${info.slide_id}`;
    const layerCnt = info.overlays?.length || 0;
    const needRebuildDom =
      !osdViewer ||
      _activeOsdSlideKey !== targetSlideKey ||
      !paneEl.querySelector("#histo-osd-stage .openseadragon-container") ||
      paneEl.dataset.blockId !== bid ||
      paneEl.dataset.slideKey !== targetSlideKey;

    if (needRebuildDom) {
      destroyHistoOsd(false);
      paneEl.dataset.blockId = bid;
      paneEl.dataset.slideKey = targetSlideKey;
      paneEl.classList.toggle("is-fullscreen", Boolean(state.histo.fullscreen));

      paneEl.innerHTML = `
        <div class="histo-top-hdr">
          <div class="histo-nav-grp">
            <button type="button" class="histo-icon-btn" id="hv-prev-pat" title="Previous patient with H&amp;E (←)">&larr;</button>
            <button type="button" class="histo-icon-btn" id="hv-next-pat" title="Next patient with H&amp;E (→)">&rarr;</button>
          </div>
          <strong style="font-size:14px">${esc(pat.block_id)}</strong>
          ${patientTypeChipHtml(pat.cohort)}
          <span class="muted" style="font-size:11.5px">${info.width.toLocaleString()}&times;${info.height.toLocaleString()}${info.mpp_x ? ` · ${Number(info.mpp_x).toFixed(3)} µm/px` : ""} · ${esc(info.engine_label)}</span>
          <div class="spacer"></div>
          <button type="button" class="histo-icon-btn ${state.histo.sideOpen ? "active" : ""}" id="hv-btn-insp" title="Toggle Reference GeoJSON Layers (H)">${layerCnt > 0 ? `Layers (${layerCnt})` : "Layers"}</button>
          <button type="button" class="histo-icon-btn" id="hv-btn-fs" title="Toggle Full Screen (F)">${state.histo.fullscreen ? "Exit Full" : "&#9974; Full"}</button>
          <button type="button" class="histo-icon-btn" id="hv-btn-close" title="Close viewer (Esc)">&times;</button>
        </div>

        <div class="histo-body-split">
          <div class="histo-stage-wrap" id="histo-stage-wrap">
            <div class="histo-osd-stage" id="histo-osd-stage"></div>
            <svg class="histo-svg-layer" id="histo-svg-layer"></svg>
            <div class="histo-hit-card" id="histo-hit-card" hidden></div>
            <div class="histo-scalebar" id="histo-scalebar" hidden></div>
            <div class="histo-zoom-dock">
              <button type="button" id="hv-z-in" title="Zoom in">+</button>
              <button type="button" id="hv-z-out" title="Zoom out">&minus;</button>
              <button type="button" id="hv-z-fit" title="Fit slide (0)">Fit</button>
            </div>
          </div>
          <div class="histo-inspector" id="histo-inspector" ${state.histo.sideOpen ? "" : "hidden"}></div>
        </div>
      `;

      paneEl.querySelector("#hv-prev-pat").addEventListener("click", () => stepHistoPatient(-1));
      paneEl.querySelector("#hv-next-pat").addEventListener("click", () => stepHistoPatient(1));
      paneEl.querySelector("#hv-btn-close").addEventListener("click", closeHistoViewer);
      paneEl.querySelector("#hv-btn-fs").addEventListener("click", () => {
        state.histo.fullscreen = !state.histo.fullscreen;
        paneEl.classList.toggle("is-fullscreen", state.histo.fullscreen);
        paneEl.querySelector("#hv-btn-fs").innerHTML = state.histo.fullscreen ? "Exit Full" : "&#9974; Full";
      });
      paneEl.querySelector("#hv-btn-insp").addEventListener("click", () => {
        state.histo.sideOpen = !state.histo.sideOpen;
        paneEl.querySelector("#hv-btn-insp").classList.toggle("active", state.histo.sideOpen);
        renderHistoInspector();
      });

      renderHistoInspector();

      let OSD;
      try {
        OSD = await ensureOpenSeadragon();
      } catch (err) {
        if (paneEl.isConnected) {
          paneEl.innerHTML = `<div style="padding:28px;font-size:13px"><strong class="danger-text">Viewer script unavailable</strong><div class="muted" style="margin-top:6px">${esc(err.message || "OpenSeadragon failed to load")}</div></div>`;
        }
        return;
      }
      if (!paneEl.isConnected || paneEl.dataset.slideKey !== targetSlideKey || state.histo.slideId !== info.slide_id) return;
      const projEnc = encodeURIComponent(proj.slug);
      const slideEnc = encodeURIComponent(info.slide_id);

      osdViewer = _createStandardOsd(OSD, paneEl.querySelector("#histo-osd-stage"), projEnc, slideEnc, info);
      _activeOsdSlideKey = targetSlideKey;

      osdViewer.addHandler("canvas-key", (e) => {
        e.preventDefaultAction = true;
      });
      osdViewer.addHandler("open", () => {
        refreshOsdReferenceOverlayLayer(proj.slug, state.histo);
        redrawHistoSvgAndHud();
      });
      osdViewer.addHandler("open-failed", (ev) => toast(ev?.message || "Failed to open slide tile pyramid"));
      osdViewer.addHandler("update-viewport", redrawHistoSvgAndHud);
      osdViewer.addHandler("animation", redrawHistoSvgAndHud);
      osdViewer.addHandler("animation-finish", redrawHistoSvgAndHud);
      osdViewer.addHandler("resize", redrawHistoSvgAndHud);
      osdViewer.addHandler("canvas-click", async (ev) => {
        if (!ev.quick || !state.histo.activeOverlays.size) return;
        const base = _getOsdBaseItem();
        if (!base) return;
        const hitSeq = ++_histoHitSeq;
        const imgPt = base.viewerElementToImageCoordinates(ev.position);
        const imgZoom = base.viewportToImageZoom(osdViewer.viewport.getZoom(true)) || 1;
        const tol = Math.max(4, 10 / imgZoom);
        const styleB64 = urlsafeB64Json({
          o: Array.from(state.histo.activeOverlays).slice(0, 12),
          h: Array.from(state.histo.hiddenOverlayClasses),
          fo: state.histo.overlayOpacity,
        });
        try {
          const hit = await api(
            `/api/projects/${projEnc}/histo/slides/${slideEnc}/overlay-hit?x=${imgPt.x.toFixed(1)}&y=${imgPt.y.toFixed(1)}&tol=${tol.toFixed(1)}&s=${styleB64}`
          );
          if (hitSeq !== _histoHitSeq || state.subProject !== proj.slug || state.histo.slideId !== info.slide_id) return;
          state.histo.hitFeature = hit && hit.class ? hit : null;
          redrawHistoSvgAndHud();
        } catch (_) {}
      });

      paneEl.querySelector("#hv-z-in").addEventListener("click", () => osdViewer?.viewport.zoomBy(1.45));
      paneEl.querySelector("#hv-z-out").addEventListener("click", () => osdViewer?.viewport.zoomBy(1 / 1.45));
      paneEl.querySelector("#hv-z-fit").addEventListener("click", () => osdViewer?.viewport.goHome());
    } else {
      renderHistoInspector();
      redrawHistoSvgAndHud();
    }
  }

  async function openProjectHistoConfigSheet(proj) {
    let histoData;
    try {
      histoData = await api(`/api/projects/${encodeURIComponent(proj.slug)}/histo`);
    } catch (err) {
      toast(err.message || "Unable to load slide folder settings");
      return;
    }
    const cfg = histoData.config || {};
    const eng = histoData.engine || {};
    const engBadge = eng.gpu_accelerated ? `GPU (${eng.gpu_name} · nvJPEG)` : "CPU Multi-thread";

    openSheet(`Slide & Layer Folders — ${proj.name}`, `
      <form id="f-histo-cfg" class="modal-body">
        <div class="input-card" style="padding:10px 12px;font-size:12.5px">
          <div><strong>${histoData.patients_with_wsi || 0}</strong> patients matched H&amp;E whole-slide scans</div>
          <div class="muted" style="margin-top:3px">Server Renderer: <strong>${esc(engBadge)}</strong></div>
        </div>
        <label class="field">H&amp;E Whole-Slide Folders (one server path per line; .ome.tif, .svs, .ndpi, .mrxs, .tif)
          <textarea id="hc-slides" rows="3" placeholder="/path/to/OME-TIFF">${esc((cfg.slide_dirs || []).join("\n"))}</textarea>
        </label>
        <label class="field">Reference GeoJSON Layer Folders (optional, one path per line)
          <textarea id="hc-ovs" rows="2" placeholder="/path/to/consensus">${esc((cfg.overlay_dirs || []).join("\n"))}</textarea>
        </label>
        <div class="modal-btns">
          <button type="button" class="ghost-btn" id="hc-reset" style="margin-right:auto">Reset Defaults</button>
          <button type="button" class="ghost-btn" id="hc-cancel">Cancel</button>
          <button type="submit" class="primary-btn" id="hc-save">Save &amp; Rescan</button>
        </div>
      </form>
    `, (root) => {
      root.querySelector("#hc-cancel").addEventListener("click", closeSheet);
      root.querySelector("#hc-reset").addEventListener("click", async () => {
        const updated = await api(`/api/projects/${encodeURIComponent(proj.slug)}/histo/config`, {
          method: "PUT",
          body: { reset_defaults: true },
        });
        if (state.projectRnaSummary && state.projectRnaSummary.project_slug === proj.slug) {
          state.projectRnaSummary.histo = updated;
        }
        state.histo.overlayMeta = {};
        const reopenBid = state.histo.openBlockId;
        closeSheet();
        toast("Reset slide folders to auto-discovered defaults");
        if (reopenBid) openHistoForPatient(proj, reopenBid);
        else renderCanvas();
      });
      root.querySelector("#f-histo-cfg").addEventListener("submit", async (e) => {
        e.preventDefault();
        const btn = root.querySelector("#hc-save");
        btn.disabled = true;
        btn.textContent = "Scanning…";
        try {
          const updated = await api(`/api/projects/${encodeURIComponent(proj.slug)}/histo/config`, {
            method: "PUT",
            body: {
              slide_dirs: root.querySelector("#hc-slides").value,
              overlay_dirs: root.querySelector("#hc-ovs").value,
              annotation_dir: cfg.annotation_dir || "",
              lmd_dirs: cfg.lmd_dirs || [],
            },
          });
          if (state.projectRnaSummary && state.projectRnaSummary.project_slug === proj.slug) {
            state.projectRnaSummary.histo = updated;
          }
          state.histo.overlayMeta = {};
          const reopenBid = state.histo.openBlockId;
          closeSheet();
          toast(`Matched ${updated.patients_with_wsi} H&E patients`);
          if (reopenBid) openHistoForPatient(proj, reopenBid);
          else renderCanvas();
        } catch (err) {
          btn.disabled = false;
          btn.textContent = "Save & Rescan";
          toast(err.message || "Failed to update slide folders");
        }
      });
    });
  }

  /* =========================================================
     2. DISSECTION WORKSTATION TAB (#2A + #3A: WSI OVERLAID CONTOURS + MAPPED LMD IMAGES + ROI EDITOR)
     ========================================================= */

  let _dissectSaveChain = Promise.resolve();

  function destroyDissectOsd(resetState = false) {
    ++_osdOverlayToken;
    ++_histoHitSeq;
    if (osdViewer && state.view !== "projects") {
      try {
        osdViewer.destroy();
      } catch (_) {}
      osdViewer = null;
      osdOverlayTiledImage = null;
      _activeOsdSlideKey = "";
    }
    if (resetState) {
      ++_dissectLoadSeq;
      state.dissection.overview = null;
      state.dissection.selectedBlockKey = "";
      state.dissection.detail = null;
      state.dissection.loadingDetailKey = "";
      state.dissection.selectedRoiId = "";
      state.dissection.selectedSampleId = "";
      state.dissection.drawMode = false;
      state.dissection.redrawTargetId = "";
      state.dissection.traceSampleId = "";
      state.dissection.draftPts = [];
      state.dissection.cursorPt = null;
      state.dissection.isFreehandDrag = false;
      state.dissection.fullscreen = false;
      state.dissection.activeOverlays = new Set();
      state.dissection.hiddenOverlayClasses = new Set();
      state.dissection.hitFeature = null;
    }
  }

  function filteredDissectionBlocks() {
    const ov = state.dissection.overview;
    if (!ov || !ov.blocks) return [];
    const pf = state.dissection.projectFilter || "__ALL__";
    const mf = state.dissection.modeFilter || "wsi_overlaid";
    const q = (state.query || "").trim().toLowerCase();

    return ov.blocks.filter((b) => {
      if (pf !== "__ALL__" && b.project_slug !== pf) return false;
      if (mf === "wsi_overlaid" && !(b.has_wsi && b.has_geojson)) return false;
      if (mf === "review" && !(b.review_count > 0)) return false;
      if (mf === "lmd_only" && b.has_wsi) return false;
      if (q) {
        const hay = `${b.block_id} ${b.short_id} ${b.project_name} ${(b.compartments || []).join(" ")} ${(b.sample_ids || []).join(" ")}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderDissection(canvas) {
    if (state.cloudLite) {
      canvas.innerHTML = `
        <div class="page-hdr">
          <div>
            <h1>Dissection</h1>
            <p>Campus / School VPN required</p>
          </div>
        </div>
        <div class="input-card" style="padding:28px 24px;align-items:flex-start;gap:10px;max-width:640px">
          <span class="chip amber">Off-VPN · Cloud Lite Mode</span>
          <strong style="font-size:16.5px">Dissection WSI overlays &amp; mapped LMD captures stay on your campus server</strong>
          <p style="margin:0;color:var(--mute);line-height:1.55">
            Whole-slide H&amp;E scans, registered GeoJSON dissection contours, and Leica LMD <code>Before / After / Cap</code> images remain physically air-gapped on your campus server.
          </p>
        </div>
      `;
      return;
    }

    const ov = state.dissection.overview;
    if (!ov) {
      canvas.innerHTML = `<div class="page-hdr"><div><h1>Dissection</h1><p>Loading mapped dissection workspace…</p></div></div>`;
      if (!state.dissection.loadingOverview) {
        loadDissectionOverview().then(() => {
          renderChrome();
          if (state.view === "dissection") renderCanvas();
        });
      }
      return;
    }

    const sum = ov.summary || {};
    let blocks = filteredDissectionBlocks();
    // If current modeFilter yields 0 on a project without WSI (e.g. Unknown_Primary), auto-widen to 'all'
    if (!blocks.length && state.dissection.modeFilter === "wsi_overlaid" && !state.query) {
      const anyForProj = ov.blocks.some((b) => state.dissection.projectFilter === "__ALL__" || b.project_slug === state.dissection.projectFilter);
      if (anyForProj) {
        state.dissection.modeFilter = "all";
        blocks = filteredDissectionBlocks();
      }
    }

    if (!state.dissection.selectedBlockKey || !blocks.some((b) => b.block_key === state.dissection.selectedBlockKey)) {
      if (blocks.length) {
        selectDissectionBlock(blocks[0].block_key, false);
      } else {
        state.dissection.selectedBlockKey = "";
        state.dissection.detail = null;
      }
    }

    const projPills = [
      `<button type="button" class="seg-btn ${state.dissection.projectFilter === "__ALL__" ? "active" : ""}" data-ds-proj="__ALL__">All (${sum.total_blocks || 0})</button>`,
      ...(ov.projects || []).map(
        (p) =>
          `<button type="button" class="seg-btn ${state.dissection.projectFilter === p.project_slug ? "active" : ""}" data-ds-proj="${esc(p.project_slug)}">${esc(p.project_name)} (${p.blocks})</button>`
      ),
    ].join("");

    const modePills = [
      ["wsi_overlaid", `WSI Overlaid (${sum.wsi_overlaid_blocks || 0})`],
      ["all", `All Slides (${sum.total_blocks || 0})`],
      ["review", `Needs Review (${sum.review_blocks || 0})`],
      ["lmd_only", "LMD Captures Only"],
    ]
      .map(
        ([k, lbl]) =>
          `<button type="button" class="seg-btn ${state.dissection.modeFilter === k ? "active" : ""}" data-ds-mode="${k}">${esc(lbl)}</button>`
      )
      .join("");

    const railItemsHtml = !blocks.length
      ? `<div class="muted" style="padding:14px 10px;font-size:12px">No blocks match the current project/search filter.</div>`
      : blocks
          .map((b) => {
            const active = b.block_key === state.dissection.selectedBlockKey;
            return `<button type="button" class="dissect-blk-btn ${active ? "active" : ""}" data-ds-blk="${esc(b.block_key)}">
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;width:100%">
                <strong style="font-size:12.5px">${esc(b.block_id)}</strong>
                <span style="display:inline-flex;gap:4px;align-items:center">
                  ${b.review_count > 0 ? `<span class="dissect-tier-badge tier-review_priority" title="${b.review_count} polygon(s) flagged for review">REV ${b.review_count}</span>` : ""}
                  ${b.has_wsi ? `<span class="chip blue" style="padding:0 5px;font-size:10px">WSI</span>` : `<span class="chip" style="padding:0 5px;font-size:10px">LMD</span>`}
                </span>
              </div>
              <div class="muted" style="font-size:11px;display:flex;justify-content:space-between;width:100%">
                <span>${state.dissection.projectFilter === "__ALL__" ? `${esc(b.project_name)} · ` : ""}${esc(b.short_id)}</span>
                <span>${b.tube_count} tube${b.tube_count === 1 ? "" : "s"}${b.polygon_count ? ` · ${b.polygon_count} ROI` : ""}</span>
              </div>
            </button>`;
          })
          .join("");

    canvas.innerHTML = `
      <div class="toolbar-row" style="justify-content:space-between;gap:10px;margin-bottom:-10px">
        <div class="seg-group" style="flex-wrap:wrap">${projPills}</div>
        <div class="seg-group">${modePills}</div>
      </div>

      <div class="dissect-kpi-strip muted" style="font-size:12px;margin-bottom:-10px">
        <span><strong>${(sum.wsi_overlaid_blocks || 0).toLocaleString()}</strong> WSI slides overlaid</span>
        <span>&middot;</span>
        <span><strong>${(sum.total_polygons || 0).toLocaleString()}</strong> registered dissection contours</span>
        <span>&middot;</span>
        <span><strong>${(sum.total_tubes || 0).toLocaleString()}</strong> dissected tubes (<strong>${(sum.total_mapped_images || 0).toLocaleString()}</strong> LMD images)</span>
        ${
          sum.review_polygons
            ? `<span>&middot;</span><span style="color:var(--amber)"><strong>${sum.review_polygons}</strong> contours flagged <code>[REVIEW]</code></span>`
            : ""
        }
      </div>

      <div class="dissect-workstation ${state.dissection.fullscreen ? "is-fullscreen" : ""}" id="dissect-workstation">
        <div class="dissect-rail">
          <div class="dissect-rail-hdr">
            <span>Slides / Blocks</span>
            <span>${blocks.length}</span>
          </div>
          <div class="dissect-rail-list" id="dissect-rail-list">${railItemsHtml}</div>
        </div>

        <div class="dissect-center-pane" id="dissect-center-pane"></div>

        <div class="dissect-right-pane" id="dissect-right-pane"></div>
      </div>
    `;

    canvas.querySelectorAll("[data-ds-proj]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.dissection.projectFilter = btn.dataset.dsProj;
        renderCanvas();
      })
    );
    canvas.querySelectorAll("[data-ds-mode]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.dissection.modeFilter = btn.dataset.dsMode;
        renderCanvas();
      })
    );
    canvas.querySelectorAll("[data-ds-blk]").forEach((btn) =>
      btn.addEventListener("click", () => selectDissectionBlock(btn.dataset.dsBlk, true))
    );

    if (state.dissection.detail && state.dissection.detail.block.block_key === state.dissection.selectedBlockKey) {
      mountDissectCenterAndRight();
    } else if (state.dissection.selectedBlockKey) {
      const cp = document.querySelector("#dissect-center-pane");
      if (cp) cp.innerHTML = `<div style="padding:28px;color:var(--mute);font-size:13px">Loading mapped dissection view…</div>`;
    } else {
      const cp = document.querySelector("#dissect-center-pane");
      if (cp) cp.innerHTML = `<div style="padding:28px;color:var(--mute);font-size:13px">Select a block on the left to inspect overlaid dissections.</div>`;
    }
  }

  async function selectDissectionBlock(blockKey, updateRail = true) {
    const reqSeq = ++_dissectLoadSeq;
    destroyDissectOsd(false);
    state.dissection.selectedBlockKey = blockKey;
    state.dissection.loadingDetailKey = blockKey;
    state.dissection.detail = null;
    state.dissection.selectedRoiId = "";
    state.dissection.selectedSampleId = "";
    state.dissection.captureIdx = 0;
    state.dissection.drawMode = false;
    state.dissection.redrawTargetId = "";
    state.dissection.traceSampleId = "";
    state.dissection.draftPts = [];
    state.dissection.cursorPt = null;
    state.dissection.isFreehandDrag = false;
    state.dissection.activeOverlays = new Set();
    state.dissection.hiddenOverlayClasses = new Set();
    state.dissection.hitFeature = null;

    if (updateRail) {
      document.querySelectorAll("[data-ds-blk]").forEach((b) => {
        b.classList.toggle("active", b.dataset.dsBlk === blockKey);
      });
      const cp = document.querySelector("#dissect-center-pane");
      if (cp) cp.innerHTML = `<div style="padding:28px;color:var(--mute);font-size:13px">Loading slide &amp; mapped LMD captures…</div>`;
      const rp = document.querySelector("#dissect-right-pane");
      if (rp) rp.innerHTML = "";
    }

    try {
      const encKey = blockKey.split("/").map(encodeURIComponent).join("/");
      const det = await api(`/api/dissection/blocks/${encKey}`);
      if (reqSeq !== _dissectLoadSeq || state.dissection.selectedBlockKey !== blockKey) return;
      det.annotations = (det.annotations || []).map((a) => ({ ...a, hidden: false }));
      state.dissection.detail = det;
      state.dissection.loadingDetailKey = "";
      const comps = det.compartments || [];
      if (!state.dissection.activeComp || !comps.some((c) => c.name === state.dissection.activeComp)) {
        state.dissection.activeComp = comps[0]?.name || "EPITHELIAL";
      }
      if (det.annotations.length) {
        const revFirst = det.annotations.find((a) => a.confidence_tier === "REVIEW_PRIORITY") || det.annotations[0];
        state.dissection.selectedRoiId = revFirst.id;
        state.dissection.selectedSampleId = revFirst.sample_id || det.tubes?.[0]?.sample_id || "";
      } else if (det.tubes?.length) {
        state.dissection.selectedSampleId = det.tubes[0].sample_id;
      }
      // Pick best default media tab for selected tube
      _pickDefaultMediaTabForSample(state.dissection.selectedSampleId);
      if (state.view === "dissection") {
        await mountDissectCenterAndRight();
      }
    } catch (err) {
      if (reqSeq !== _dissectLoadSeq) return;
      state.dissection.loadingDetailKey = "";
      const cp = document.querySelector("#dissect-center-pane");
      if (cp) {
        cp.innerHTML = `<div style="padding:28px;font-size:13px"><strong class="danger-text">Unable to load dissection block</strong><div class="muted" style="margin-top:6px">${esc(err.message || "Error")}</div></div>`;
      }
    }
  }

  const DISSECT_XF_KEY = "focal_dissect_xf_v1";
  let _dissectXfLoaded = false;

  function _ensureDissectXfLoaded() {
    if (_dissectXfLoaded) return;
    _dissectXfLoaded = true;
    try {
      const raw = sessionStorage.getItem(DISSECT_XF_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") state.dissection.imgTransforms = parsed;
      }
    } catch (_) {}
  }

  function _normDeg(val) {
    let d = Number(val);
    if (!isFinite(d)) return 0;
    if (d > 180 || d < -180) {
      d = ((((d + 180) % 360) + 360) % 360) - 180;
    }
    d = Math.round(d * 10) / 10;
    return Object.is(d, -0) ? 0 : d;
  }

  function _getDissectImgXf(blockKey) {
    _ensureDissectXfLoaded();
    const cur = state.dissection.imgTransforms[blockKey];
    return {
      deg: _normDeg(cur?.deg || 0),
      flipH: Boolean(cur?.flipH),
      flipV: Boolean(cur?.flipV),
    };
  }

  function _applyImgXfToEl(imgEl, xf) {
    if (!imgEl) return;
    const wrap = imgEl.parentElement;
    const w0 = imgEl.offsetWidth || imgEl.naturalWidth || 1;
    const h0 = imgEl.offsetHeight || imgEl.naturalHeight || 1;
    const cw = Math.max(24, (wrap?.clientWidth || w0) - 6);
    const ch = Math.max(24, (wrap?.clientHeight || h0) - 6);
    const rad = (xf.deg * Math.PI) / 180;
    const cos = Math.abs(Math.cos(rad));
    const sin = Math.abs(Math.sin(rad));
    const rotW = w0 * cos + h0 * sin;
    const rotH = w0 * sin + h0 * cos;
    const fit = rotW > 0 && rotH > 0 ? Math.min(1, cw / rotW, ch / rotH) : 1;
    const sx = xf.flipH ? -1 : 1;
    const sy = xf.flipV ? -1 : 1;
    imgEl.style.transform =
      xf.deg === 0 && sx === 1 && sy === 1
        ? ""
        : `scale(${fit.toFixed(4)}) rotate(${xf.deg}deg) scale(${sx}, ${sy})`;
  }

  function _applyAllVisibleDissectImgXf(blockKey) {
    if (!blockKey) return;
    const xf = _getDissectImgXf(blockKey);
    const isReset = xf.deg === 0 && !xf.flipH && !xf.flipV;
    document.querySelectorAll(`[data-ds-xf-img="${CSS.escape(blockKey)}"]`).forEach((img) => {
      _applyImgXfToEl(img, xf);
    });
    document.querySelectorAll(`[data-ds-xf-bar="${CSS.escape(blockKey)}"]`).forEach((bar) => {
      const rng = bar.querySelector("[data-xf-range]");
      if (rng && document.activeElement !== rng) rng.value = String(xf.deg);
      const num = bar.querySelector("[data-xf-num]");
      if (num && document.activeElement !== num) num.value = String(xf.deg);
      bar.querySelector("[data-xf-fliph]")?.classList.toggle("active", xf.flipH);
      bar.querySelector("[data-xf-flipv]")?.classList.toggle("active", xf.flipV);
      const rst = bar.querySelector("[data-xf-reset]");
      if (rst) rst.disabled = isReset;
    });
  }

  function _setDissectImgXf(blockKey, patch) {
    const prev = _getDissectImgXf(blockKey);
    const next = {
      deg: patch.deg !== undefined ? _normDeg(patch.deg) : prev.deg,
      flipH: patch.flipH !== undefined ? Boolean(patch.flipH) : prev.flipH,
      flipV: patch.flipV !== undefined ? Boolean(patch.flipV) : prev.flipV,
    };
    state.dissection.imgTransforms[blockKey] = next;
    try {
      sessionStorage.setItem(DISSECT_XF_KEY, JSON.stringify(state.dissection.imgTransforms));
    } catch (_) {}
    _applyAllVisibleDissectImgXf(blockKey);
    return next;
  }

  function _renderDissectXfBarHtml(blockKey) {
    const xf = _getDissectImgXf(blockKey);
    const isReset = xf.deg === 0 && !xf.flipH && !xf.flipV;
    return `
      <div class="dissect-xf-bar" data-ds-xf-bar="${esc(blockKey)}">
        <button type="button" class="dissect-xf-btn ${xf.flipH ? "active" : ""}" data-xf-fliph title="Flip horizontal">&#8644;</button>
        <button type="button" class="dissect-xf-btn ${xf.flipV ? "active" : ""}" data-xf-flipv title="Flip vertical">&#8645;</button>
        <input type="range" class="dissect-xf-range" data-xf-range min="-180" max="180" step="0.5" value="${xf.deg}" title="Free rotation (-180° to +180°)" />
        <label class="dissect-xf-deg-wrap" title="Free rotation angle in degrees">
          <input type="number" class="dissect-xf-num" data-xf-num min="-360" max="360" step="0.5" value="${xf.deg}" />
          <span>&deg;</span>
        </label>
        <button type="button" class="dissect-xf-btn" data-xf-reset title="Reset rotation &amp; flip" ${isReset ? "disabled" : ""}>&#8634;</button>
      </div>
    `;
  }

  function _bindDissectXfScope(scopeEl, blockKey) {
    if (!scopeEl || !blockKey) return;
    scopeEl.querySelectorAll(`[data-ds-xf-img="${CSS.escape(blockKey)}"]`).forEach((img) => {
      const applyNow = () => _applyImgXfToEl(img, _getDissectImgXf(blockKey));
      img.addEventListener("load", applyNow);
      if (img.complete) requestAnimationFrame(applyNow);
    });
    scopeEl.querySelectorAll(`[data-ds-xf-bar="${CSS.escape(blockKey)}"]`).forEach((bar) => {
      bar.querySelector("[data-xf-fliph]")?.addEventListener("click", () => {
        const cur = _getDissectImgXf(blockKey);
        _setDissectImgXf(blockKey, { flipH: !cur.flipH });
      });
      bar.querySelector("[data-xf-flipv]")?.addEventListener("click", () => {
        const cur = _getDissectImgXf(blockKey);
        _setDissectImgXf(blockKey, { flipV: !cur.flipV });
      });
      const rng = bar.querySelector("[data-xf-range]");
      const num = bar.querySelector("[data-xf-num]");
      rng?.addEventListener("input", () => {
        const next = _setDissectImgXf(blockKey, { deg: rng.value });
        if (num) num.value = String(next.deg);
      });
      num?.addEventListener("input", () => {
        if (num.value === "" || num.value === "-") return;
        const d = Number(num.value);
        if (!isFinite(d)) return;
        const next = _setDissectImgXf(blockKey, { deg: d });
        if (rng) rng.value = String(next.deg);
      });
      num?.addEventListener("change", () => {
        const next = _setDissectImgXf(blockKey, { deg: num.value || 0 });
        num.value = String(next.deg);
        if (rng) rng.value = String(next.deg);
      });
      bar.querySelector("[data-xf-reset]")?.addEventListener("click", () => {
        const next = _setDissectImgXf(blockKey, { deg: 0, flipH: false, flipV: false });
        if (rng) rng.value = String(next.deg);
        if (num) num.value = String(next.deg);
      });
    });
  }

  function _pickDefaultMediaTabForSample(sampleId) {
    const det = state.dissection.detail;
    if (!det) return;
    const tube = (det.tubes || []).find((t) => t.sample_id === sampleId) || det.tubes?.[0];
    state.dissection.captureIdx = 0;
    const curRole = String(state.dissection.mediaTab || "").split(":")[0];
    if (["before", "after", "cap"].includes(curRole) && tube?.captures?.some((c) => c.role === curRole)) {
      state.dissection.mediaTab = curRole;
      return;
    }
    for (const role of ["before", "after", "cap"]) {
      if (tube?.captures?.some((c) => c.role === role)) {
        state.dissection.mediaTab = role;
        return;
      }
    }
    state.dissection.mediaTab = "before";
  }

  function stepDissectBlock(delta) {
    const blocks = filteredDissectionBlocks();
    if (!blocks.length) return;
    const idx = blocks.findIndex((b) => b.block_key === state.dissection.selectedBlockKey);
    const next = idx < 0 ? 0 : (idx + delta + blocks.length) % blocks.length;
    selectDissectionBlock(blocks[next].block_key, true);
    document.querySelector(`[data-ds-blk="${CSS.escape(blocks[next].block_key)}"]`)?.scrollIntoView({ block: "nearest" });
  }

  function cancelDissectDraft() {
    state.dissection.draftPts = [];
    state.dissection.cursorPt = null;
    state.dissection.isFreehandDrag = false;
    state.dissection.drawMode = false;
    state.dissection.redrawTargetId = "";
    state.dissection.traceSampleId = "";
    if (osdViewer) osdViewer.setMouseNavEnabled(true);
    document.querySelector("#dv-btn-draw")?.classList.remove("active");
    document.querySelector("#dv-btn-redraw")?.classList.remove("active");
    document.querySelector("#dissect-svg-layer")?.classList.remove("is-drawing");
    redrawDissectSvgAndHud();
  }

  function toggleDissectDrawMode(forceVal = null, opts = {}) {
    const next = forceVal != null ? Boolean(forceVal) : !state.dissection.drawMode;
    state.dissection.drawMode = next;
    state.dissection.redrawTargetId = next ? (opts.redrawId || "") : "";
    state.dissection.traceSampleId = next ? (opts.traceSampleId || "") : "";
    if (opts.compartment) {
      state.dissection.activeComp = opts.compartment;
      const cSel = document.querySelector("#dv-draw-comp");
      if (cSel) cSel.value = opts.compartment;
    }
    state.dissection.draftPts = [];
    state.dissection.cursorPt = null;
    state.dissection.isFreehandDrag = false;
    if (osdViewer) osdViewer.setMouseNavEnabled(!next);
    document.querySelector("#dv-btn-draw")?.classList.toggle("active", next && !state.dissection.redrawTargetId);
    document.querySelector("#dv-btn-redraw")?.classList.toggle("active", next && Boolean(state.dissection.redrawTargetId));
    document.querySelector("#dissect-svg-layer")?.classList.toggle("is-drawing", next);
    redrawDissectSvgAndHud();
  }

  async function persistDissectAnnotations(blockKey, action = "") {
    const det = state.dissection.detail;
    if (!det || det.block.block_key !== blockKey) return;
    const payload = action
      ? { action }
      : { items: (det.annotations || []).map(({ hidden, ...rest }) => rest) };
    const encKey = blockKey.split("/").map(encodeURIComponent).join("/");

    const runSave = async () => {
      const saved = await api(`/api/dissection/blocks/${encKey}/annotations`, {
        method: "PUT",
        body: payload,
      });
      if (state.dissection.selectedBlockKey !== blockKey || !state.dissection.detail) return;
      const hiddenIds = new Set((state.dissection.detail.annotations || []).filter((a) => a.hidden).map((a) => a.id));
      saved.annotations = (saved.annotations || []).map((a) => ({ ...a, hidden: hiddenIds.has(a.id) }));
      state.dissection.detail = saved;

      // Sync rail counters cleanly without reloading full overview
      const ov = state.dissection.overview;
      if (ov && ov.blocks) {
        const idxB = ov.blocks.findIndex((b) => b.block_key === blockKey);
        if (idxB >= 0 && saved.block) {
          ov.blocks[idxB] = { ...ov.blocks[idxB], ...saved.block };
          ov.summary.total_polygons = ov.blocks.reduce((a, b) => a + (b.polygon_count || 0), 0);
          ov.summary.review_polygons = ov.blocks.reduce((a, b) => a + (b.review_count || 0), 0);
          ov.summary.review_blocks = ov.blocks.filter((b) => (b.review_count || 0) > 0).length;
          ov.summary.wsi_overlaid_blocks = ov.blocks.filter((b) => b.has_wsi && b.polygon_count > 0).length;
          const railBtn = document.querySelector(`[data-ds-blk="${CSS.escape(blockKey)}"]`);
          if (railBtn) {
            const b = ov.blocks[idxB];
            railBtn.innerHTML = `
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;width:100%">
                <strong style="font-size:12.5px">${esc(b.block_id)}</strong>
                <span style="display:inline-flex;gap:4px;align-items:center">
                  ${b.review_count > 0 ? `<span class="dissect-tier-badge tier-review_priority">REV ${b.review_count}</span>` : ""}
                  ${b.has_wsi ? `<span class="chip blue" style="padding:0 5px;font-size:10px">WSI</span>` : `<span class="chip" style="padding:0 5px;font-size:10px">LMD</span>`}
                </span>
              </div>
              <div class="muted" style="font-size:11px;display:flex;justify-content:space-between;width:100%">
                <span>${state.dissection.projectFilter === "__ALL__" ? `${esc(b.project_name)} · ` : ""}${esc(b.short_id)}</span>
                <span>${b.tube_count} tube${b.tube_count === 1 ? "" : "s"}${b.polygon_count ? ` · ${b.polygon_count} ROI` : ""}</span>
              </div>
            `;
          }
          renderChrome();
        }
      }
      redrawDissectSvgAndHud();
      renderDissectRightPane();
    };

    const p = _dissectSaveChain.then(runSave, runSave);
    _dissectSaveChain = p.catch(() => {});
    return p;
  }

  async function finishDissectDraftPolygon() {
    const det = state.dissection.detail;
    const rawPts = state.dissection.draftPts;
    if (!det || !rawPts || rawPts.length < 3) return;

    const dedup = [];
    for (const p of rawPts) {
      const rp = [Math.round(p[0] * 10) / 10, Math.round(p[1] * 10) / 10];
      const prev = dedup[dedup.length - 1];
      if (!prev || Math.hypot(rp[0] - prev[0], rp[1] - prev[1]) >= 0.5) dedup.push(rp);
    }
    if (dedup.length > 1 && Math.hypot(dedup[0][0] - dedup[dedup.length - 1][0], dedup[0][1] - dedup[dedup.length - 1][1]) < 0.5) {
      dedup.pop();
    }
    if (dedup.length < 3 || calcRingAreaPx2(dedup) < 1.0) {
      toast("Drag a larger freehand loop to save contour");
      return;
    }
    const ring = [...dedup, [...dedup[0]]];
    const targetBlk = det.block.block_key;
    const prevAnns = det.annotations.map((a) => ({ ...a }));
    const redrawId = state.dissection.redrawTargetId;
    const traceSid = state.dissection.traceSampleId;

    if (redrawId) {
      const hit = det.annotations.find((a) => a.id === redrawId);
      if (hit) {
        hit.polys = [[ring]];
        hit.confidence_tier = "VERIFIED";
        hit.name = hit.name.replace(/\s*\[REVIEW\]\s*/gi, " ").trim();
        state.dissection.selectedRoiId = hit.id;
      }
    } else {
      const compName = state.dissection.activeComp || det.compartments?.[0]?.name || "EPITHELIAL";
      const compObj = (det.compartments || []).find((c) => c.name === compName) || { name: compName, color: "#3b82f6" };
      const sameCnt = det.annotations.filter((a) => a.compartment === compName).length + 1;
      const newId = traceSid ? `${traceSid}__manual_${Date.now().toString(36)}` : `roi-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`;
      det.annotations.push({
        id: newId,
        name: traceSid || `${compName} #${sameCnt}`,
        compartment: compName,
        color: compObj.color,
        polys: [[ring]],
        sample_id: traceSid || "",
        confidence_tier: traceSid ? "VERIFIED" : "MANUAL",
        hidden: false,
      });
      state.dissection.selectedRoiId = newId;
      if (traceSid) state.dissection.selectedSampleId = traceSid;
    }

    toggleDissectDrawMode(false);
    try {
      await persistDissectAnnotations(targetBlk);
      toast(redrawId ? "Updated & verified dissection contour" : "Saved dissection ROI");
    } catch (_) {
      if (state.dissection.detail && state.dissection.selectedBlockKey === targetBlk) {
        state.dissection.detail.annotations = prevAnns;
        redrawDissectSvgAndHud();
        renderDissectRightPane();
      }
    }
  }

  async function toggleSingleDissectOverlay(overlayId, enable) {
    const det = state.dissection.detail;
    if (!det?.wsi_info) return;
    const curBlk = det.block.block_key;
    if (enable) {
      state.dissection.activeOverlays.add(overlayId);
      if (!state.dissection.overlayMeta[overlayId]) {
        try {
          state.dissection.overlayMeta[overlayId] = await api(
            `/api/projects/__DISSECT__/histo/overlays/${encodeURIComponent(overlayId)}`
          );
        } catch (err) {
          state.dissection.activeOverlays.delete(overlayId);
          toast(err.message || "Failed to load reference layer");
        }
      }
    } else {
      state.dissection.activeOverlays.delete(overlayId);
      state.dissection.hitFeature = null;
    }
    if (state.dissection.selectedBlockKey !== curBlk) return;
    refreshOsdReferenceOverlayLayer("__DISSECT__", state.dissection);
    redrawDissectSvgAndHud();
    renderDissectLayersInspector();
  }

  async function toggleAllDissectOverlays() {
    const ovs = (state.dissection.detail?.wsi_info?.overlays || []).slice(0, 12);
    if (!ovs.length) return;
    if (state.dissection.activeOverlays.size > 0) {
      state.dissection.activeOverlays.clear();
      state.dissection.hitFeature = null;
      refreshOsdReferenceOverlayLayer("__DISSECT__", state.dissection);
      redrawDissectSvgAndHud();
      renderDissectLayersInspector();
    } else {
      for (const ov of ovs) state.dissection.activeOverlays.add(ov.id);
      await Promise.all(
        ovs.map(async (ov) => {
          if (state.dissection.overlayMeta[ov.id]) return;
          try {
            state.dissection.overlayMeta[ov.id] = await api(
              `/api/projects/__DISSECT__/histo/overlays/${encodeURIComponent(ov.id)}`
            );
          } catch (_) {
            state.dissection.activeOverlays.delete(ov.id);
          }
        })
      );
      refreshOsdReferenceOverlayLayer("__DISSECT__", state.dissection);
      redrawDissectSvgAndHud();
      renderDissectLayersInspector();
    }
  }

  function redrawDissectSvgAndHud() {
    const det = state.dissection.detail;
    const info = det?.wsi_info;
    const svg = document.querySelector("#dissect-svg-layer");
    const hudDraft = document.querySelector("#dissect-hud-draft");
    const hitCard = document.querySelector("#dissect-hit-card");
    updateScalebarOnEl(document.querySelector("#dissect-scalebar"), info);
    if (!svg || !osdViewer || !osdViewer.viewport || !_getOsdBaseItem()) return;

    const parts = [];
    if (state.dissection.showAnnotations && det?.annotations) {
      for (const roi of det.annotations) {
        if (roi.hidden) continue;
        const isSel = roi.id === state.dissection.selectedRoiId;
        const isRev = roi.confidence_tier === "REVIEW_PRIORITY";
        const col = roi.color || "#3b82f6";
        for (const poly of roi.polys || []) {
          const outer = poly[0] || [];
          if (outer.length < 3) continue;
          const dPath = _ringsToSvgPath(poly);
          if (!dPath) continue;
          parts.push(
            `<path d="${dPath}" fill-rule="evenodd" fill="${esc(col)}" fill-opacity="${isSel ? "0.30" : "0.14"}" stroke="${isRev && !isSel ? "#f59e0b" : esc(col)}" stroke-width="${isSel ? "3.1" : "2.1"}" ${isRev ? 'stroke-dasharray="7,4"' : ""} />`
          );
          const scrPts = outer.map(([x, y]) => imagePtToScreen(x, y)).filter(Boolean);
          if (scrPts.length >= 3) {
            let cx = 0, cy = 0;
            const nPts = scrPts.length > 1 ? scrPts.length - 1 : scrPts.length;
            for (let i = 0; i < nPts; i++) {
              cx += scrPts[i][0];
              cy += scrPts[i][1];
            }
            cx /= Math.max(1, nPts);
            cy /= Math.max(1, nPts);
            parts.push(
              `<text x="${cx.toFixed(1)}" y="${cy.toFixed(1)}" text-anchor="middle" fill="#ffffff" font-size="11" font-weight="600" paint-order="stroke" stroke="rgba(0,0,0,0.82)" stroke-width="3">${esc(roi.name)}</text>`
            );
          }
        }
      }
    }

    parts.push(..._renderHitFeatureSvgParts(state.dissection.hitFeature));

    if (state.dissection.drawMode) {
      const dPts = state.dissection.draftPts;
      const previewImgPts =
        state.dissection.isFreehandDrag && state.dissection.cursorPt && dPts.length
          ? [...dPts, state.dissection.cursorPt]
          : [...dPts];
      const activeCol =
        (det?.compartments || []).find((c) => c.name === state.dissection.activeComp)?.color || "#3b82f6";
      if (previewImgPts.length >= 1) {
        const scr = previewImgPts.map(([x, y]) => imagePtToScreen(x, y)).filter(Boolean);
        if (scr.length >= 3) {
          const ptsAttr = scr.map((p) => `${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");
          parts.push(
            `<polygon points="${ptsAttr}" fill="${esc(activeCol)}" fill-opacity="0.20" stroke="${esc(activeCol)}" stroke-width="1.4" stroke-dasharray="4,4" />`,
            `<polyline points="${ptsAttr}" fill="none" stroke="${esc(activeCol)}" stroke-width="2.5" stroke-linejoin="round" stroke-linecap="round" />`
          );
        } else if (scr.length === 2) {
          parts.push(
            `<line x1="${scr[0][0].toFixed(1)}" y1="${scr[0][1].toFixed(1)}" x2="${scr[1][0].toFixed(1)}" y2="${scr[1][1].toFixed(1)}" stroke="${esc(activeCol)}" stroke-width="2.5" stroke-linecap="round" />`
          );
        }
        if (scr.length >= 1) {
          parts.push(
            `<circle cx="${scr[0][0].toFixed(1)}" cy="${scr[0][1].toFixed(1)}" r="4.5" fill="#ffffff" stroke="${esc(activeCol)}" stroke-width="2" />`
          );
        }
      }
      if (hudDraft) {
        hudDraft.hidden = false;
        const px2 = calcRingAreaPx2(previewImgPts);
        const um2 = info?.mpp_x && info?.mpp_y ? px2 * info.mpp_x * info.mpp_y : null;
        const targetLabel = state.dissection.redrawTargetId
          ? `Retracing selected contour`
          : state.dissection.traceSampleId
          ? `Tracing ${state.dissection.traceSampleId}`
          : `Freehand ${state.dissection.activeComp}`;
        hudDraft.textContent =
          previewImgPts.length >= 3
            ? `${targetLabel}: ${fmtAreaUm2(um2, px2)} · Release to save · Esc cancel`
            : `${targetLabel} · Press & drag freehand around contour · Esc cancel`;
      }
    } else if (hudDraft) {
      hudDraft.hidden = true;
    }

    svg.innerHTML = parts.join("");
    _updateHitCardDom(hitCard, state.dissection.hitFeature, () => {
      state.dissection.hitFeature = null;
      redrawDissectSvgAndHud();
    });
  }

  function renderDissectLayersInspector() {
    const insp = document.querySelector("#dissect-layers-drawer");
    if (!insp) return;
    insp.hidden = !state.dissection.layersOpen;
    if (!state.dissection.layersOpen) return;

    const ovs = state.dissection.detail?.wsi_info?.overlays || [];
    const ovHtml = !ovs.length
      ? `<div class="muted" style="font-size:11.5px">No consensus/histoplus layers on this slide.</div>`
      : ovs
          .map((ov) => {
            const on = state.dissection.activeOverlays.has(ov.id);
            const meta = state.dissection.overlayMeta[ov.id];
            const clsHtml =
              on && meta?.classes?.length
                ? `<div style="margin-top:5px;padding-left:14px;display:flex;flex-direction:column;gap:3px">
                    ${meta.classes
                      .map(
                        (c) => `<label style="display:flex;align-items:center;gap:6px;font-size:11px;cursor:pointer">
                          <input type="checkbox" data-dov-cls="${esc(c.raw_name)}" ${!state.dissection.hiddenOverlayClasses.has(c.raw_name) ? "checked" : ""} />
                          <span style="width:8px;height:8px;border-radius:50%;background:${esc(c.color)};flex-shrink:0"></span>
                          <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(c.name)}</span>
                          <span class="muted">${c.count.toLocaleString()}</span>
                        </label>`
                      )
                      .join("")}
                  </div>`
                : "";
            return `<div style="padding:6px 8px;border-radius:8px;border:1px solid var(--line);background:var(--sidebar)">
              <label style="display:flex;align-items:center;gap:6px;cursor:pointer;font-weight:560">
                <input type="checkbox" data-dov-toggle="${esc(ov.id)}" ${on ? "checked" : ""} />
                <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(ov.label)}</span>
                <span class="muted" style="font-size:10.5px">${ov.size_kb.toLocaleString()} KB</span>
              </label>
              ${clsHtml}
            </div>`;
          })
          .join("");

    insp.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:6px">
        <strong style="font-size:12px">Reference Layers (${ovs.length})</strong>
        ${
          state.dissection.activeOverlays.size
            ? `<label style="display:flex;align-items:center;gap:4px;font-size:10.5px">
                Fill <input type="range" id="dv-ov-opac" min="0" max="75" step="5" value="${Math.round(state.dissection.overlayOpacity * 100)}" style="width:56px" />
              </label>`
            : ""
        }
      </div>
      <div style="display:flex;flex-direction:column;gap:6px">${ovHtml}</div>
    `;

    insp.querySelectorAll("[data-dov-toggle]").forEach((chk) =>
      chk.addEventListener("change", () => toggleSingleDissectOverlay(chk.dataset.dovToggle, chk.checked))
    );
    insp.querySelectorAll("[data-dov-cls]").forEach((chk) =>
      chk.addEventListener("change", () => {
        const cname = chk.dataset.dovCls;
        if (chk.checked) state.dissection.hiddenOverlayClasses.delete(cname);
        else state.dissection.hiddenOverlayClasses.add(cname);
        refreshOsdReferenceOverlayLayer("__DISSECT__", state.dissection);
      })
    );
    insp.querySelector("#dv-ov-opac")?.addEventListener("change", (e) => {
      state.dissection.overlayOpacity = Number(e.target.value) / 100;
      refreshOsdReferenceOverlayLayer("__DISSECT__", state.dissection);
    });
  }

  async function mountDissectCenterAndRight() {
    const det = state.dissection.detail;
    const centerEl = document.querySelector("#dissect-center-pane");
    if (!det || !centerEl) return;

    renderDissectRightPane();

    const blk = det.block;
    const info = det.wsi_info;
    const comps = det.compartments || [{ name: "EPITHELIAL", color: "#3b82f6" }];
    if (!state.dissection.activeComp) state.dissection.activeComp = comps[0].name;

    // Non-WSI fallback: display high-resolution selected LMD capture in center stage
    if (!info) {
      destroyDissectOsd(false);
      const selTube = (det.tubes || []).find((t) => t.sample_id === state.dissection.selectedSampleId) || det.tubes?.[0];
      const cap = selTube?.captures?.[state.dissection.captureIdx] || selTube?.captures?.[0];
      centerEl.innerHTML = `
        <div class="histo-top-hdr">
          <div class="histo-nav-grp">
            <button type="button" class="histo-icon-btn" id="dv-prev-blk" title="Previous block (←)">&larr;</button>
            <button type="button" class="histo-icon-btn" id="dv-next-blk" title="Next block (→)">&rarr;</button>
          </div>
          <strong style="font-size:14px">${esc(blk.block_id)}</strong>
          <span class="chip">${esc(blk.project_name)}</span>
          <span class="muted" style="font-size:11.5px">LMD Microscope Captures (No H&amp;E WSI scan indexed for this block)</span>
          <div class="spacer"></div>
          <button type="button" class="histo-icon-btn" id="dv-btn-fs">${state.dissection.fullscreen ? "Exit Full" : "&#9974; Full"}</button>
        </div>
        <div style="flex:1;background:#141417;display:flex;flex-direction:column;align-items:center;justify-content:center;overflow:hidden;padding:14px;gap:10px">
          ${
            cap
              ? `<img src="${esc(cap.full_url)}" data-ds-xf-img="${esc(blk.block_key)}" alt="${esc(cap.label)}" style="max-width:100%;max-height:100%;object-fit:contain;border-radius:8px" />`
              : `<div style="color:#aaa;font-size:13px">No exported LMD TIFF image found on disk for ${esc(selTube?.sample_id || blk.block_id)}.</div>`
          }
        </div>
      `;
      _bindDissectXfScope(centerEl, blk.block_key);
      centerEl.querySelector("#dv-prev-blk")?.addEventListener("click", () => stepDissectBlock(-1));
      centerEl.querySelector("#dv-next-blk")?.addEventListener("click", () => stepDissectBlock(1));
      centerEl.querySelector("#dv-btn-fs")?.addEventListener("click", () => {
        state.dissection.fullscreen = !state.dissection.fullscreen;
        document.querySelector("#dissect-workstation")?.classList.toggle("is-fullscreen", state.dissection.fullscreen);
        centerEl.querySelector("#dv-btn-fs").innerHTML = state.dissection.fullscreen ? "Exit Full" : "&#9974; Full";
      });
      return;
    }

    const targetSlideKey = `dissect::${blk.block_key}::${info.slide_id}`;
    const needRebuildDom =
      !osdViewer ||
      _activeOsdSlideKey !== targetSlideKey ||
      !centerEl.querySelector("#dissect-osd-stage .openseadragon-container") ||
      centerEl.dataset.slideKey !== targetSlideKey;

    if (!needRebuildDom) {
      const redrawBtn = centerEl.querySelector("#dv-btn-redraw");
      if (redrawBtn) redrawBtn.disabled = !state.dissection.selectedRoiId;
      renderDissectLayersInspector();
      redrawDissectSvgAndHud();
      return;
    }

    destroyDissectOsd(false);
    centerEl.dataset.slideKey = targetSlideKey;
    const compOpts = comps
      .map((c) => `<option value="${esc(c.name)}" ${c.name === state.dissection.activeComp ? "selected" : ""}>${esc(c.name)}</option>`)
      .join("");
    const ovCnt = info.overlays?.length || 0;

    centerEl.innerHTML = `
      <div class="histo-top-hdr">
        <div class="histo-nav-grp">
          <button type="button" class="histo-icon-btn" id="dv-prev-blk" title="Previous slide (←)">&larr;</button>
          <button type="button" class="histo-icon-btn" id="dv-next-blk" title="Next slide (→)">&rarr;</button>
        </div>
        <strong style="font-size:14px">${esc(blk.block_id)}</strong>
        <span class="chip blue">${esc(blk.short_id)}</span>
        <span class="muted" style="font-size:11.5px">${info.width.toLocaleString()}&times;${info.height.toLocaleString()}${info.mpp_x ? ` · ${Number(info.mpp_x).toFixed(3)} µm/px` : ""}</span>
        <div class="spacer"></div>
        <select class="text-in" id="dv-draw-comp" title="Compartment for new ROI" style="width:auto;min-height:28px;padding:2px 8px;font-size:11.5px">
          ${compOpts}
          <option value="__CUSTOM__">+ Custom…</option>
        </select>
        <button type="button" class="histo-icon-btn ${state.dissection.drawMode && !state.dissection.redrawTargetId ? "active" : ""}" id="dv-btn-draw" title="Press &amp; drag freehand to trace new dissected ROI (P)">&#9998; Draw ROI</button>
        <button type="button" class="histo-icon-btn ${state.dissection.redrawTargetId ? "active" : ""}" id="dv-btn-redraw" title="Press &amp; drag freehand to retrace contour for selected tube while keeping its Sample ID &amp; metadata" ${state.dissection.selectedRoiId ? "" : "disabled"}>&#8635; Retrace</button>
        <button type="button" class="histo-icon-btn ${state.dissection.layersOpen ? "active" : ""}" id="dv-btn-layers" title="Toggle consensus / histoplus layers (H)">${ovCnt ? `Layers (${ovCnt})` : "Layers"}</button>
        <button type="button" class="histo-icon-btn" id="dv-btn-fs" title="Toggle Full Screen (F)">${state.dissection.fullscreen ? "Exit Full" : "&#9974; Full"}</button>
      </div>

      <div class="histo-body-split">
        <div class="histo-stage-wrap" id="dissect-stage-wrap">
          <div class="histo-osd-stage" id="dissect-osd-stage"></div>
          <svg class="histo-svg-layer ${state.dissection.drawMode ? "is-drawing" : ""}" id="dissect-svg-layer"></svg>
          <div class="histo-hud-tl">
            <div class="histo-hud-pill" id="dissect-hud-draft" hidden></div>
          </div>
          <div class="histo-hit-card" id="dissect-hit-card" hidden></div>
          <div class="histo-scalebar" id="dissect-scalebar" hidden></div>
          <div class="histo-zoom-dock">
            <button type="button" id="dv-z-in" title="Zoom in">+</button>
            <button type="button" id="dv-z-out" title="Zoom out">&minus;</button>
            <button type="button" id="dv-z-fit" title="Fit slide (0)">Fit</button>
          </div>
        </div>
        <div class="histo-inspector" id="dissect-layers-drawer" ${state.dissection.layersOpen ? "" : "hidden"}></div>
      </div>
    `;

    centerEl.querySelector("#dv-prev-blk").addEventListener("click", () => stepDissectBlock(-1));
    centerEl.querySelector("#dv-next-blk").addEventListener("click", () => stepDissectBlock(1));
    centerEl.querySelector("#dv-btn-fs").addEventListener("click", () => {
      state.dissection.fullscreen = !state.dissection.fullscreen;
      document.querySelector("#dissect-workstation")?.classList.toggle("is-fullscreen", state.dissection.fullscreen);
      centerEl.querySelector("#dv-btn-fs").innerHTML = state.dissection.fullscreen ? "Exit Full" : "&#9974; Full";
    });
    centerEl.querySelector("#dv-btn-layers").addEventListener("click", () => {
      state.dissection.layersOpen = !state.dissection.layersOpen;
      centerEl.querySelector("#dv-btn-layers").classList.toggle("active", state.dissection.layersOpen);
      renderDissectLayersInspector();
    });
    centerEl.querySelector("#dv-btn-draw").addEventListener("click", () => {
      if (state.dissection.drawMode && !state.dissection.redrawTargetId) toggleDissectDrawMode(false);
      else toggleDissectDrawMode(true);
    });
    centerEl.querySelector("#dv-btn-redraw").addEventListener("click", () => {
      if (!state.dissection.selectedRoiId) return;
      if (state.dissection.redrawTargetId === state.dissection.selectedRoiId) toggleDissectDrawMode(false);
      else toggleDissectDrawMode(true, { redrawId: state.dissection.selectedRoiId });
    });
    centerEl.querySelector("#dv-draw-comp").addEventListener("change", (e) => {
      if (e.target.value === "__CUSTOM__") {
        const typed = (window.prompt("Custom compartment / region label:", state.dissection.activeComp) || "").trim().toUpperCase();
        if (typed) {
          if (!det.compartments.some((c) => c.name.toUpperCase() === typed)) {
            det.compartments.push({ name: typed, color: "#eab308" });
            const opt = document.createElement("option");
            opt.value = typed;
            opt.textContent = typed;
            e.target.insertBefore(opt, e.target.lastElementChild);
          }
          state.dissection.activeComp = typed;
          e.target.value = typed;
        } else {
          e.target.value = state.dissection.activeComp;
        }
      } else {
        state.dissection.activeComp = e.target.value;
      }
    });

    const svgEl = centerEl.querySelector("#dissect-svg-layer");
    const stageWrap = centerEl.querySelector("#dissect-stage-wrap");
    let activePtrId = null;

    svgEl.addEventListener("pointerdown", (e) => {
      if (!state.dissection.drawMode || e.button !== 0) return;
      const pt = screenEventToImagePt(e, stageWrap, info);
      if (!pt) return;
      e.preventDefault();
      activePtrId = e.pointerId;
      try {
        svgEl.setPointerCapture(e.pointerId);
      } catch (_) {}
      state.dissection.isFreehandDrag = true;
      state.dissection.draftPts = [pt];
      state.dissection.cursorPt = pt;
      redrawDissectSvgAndHud();
    });

    svgEl.addEventListener("pointermove", (e) => {
      if (!state.dissection.drawMode) return;
      const pt = screenEventToImagePt(e, stageWrap, info);
      if (!pt) return;
      state.dissection.cursorPt = pt;
      if (state.dissection.isFreehandDrag && (activePtrId == null || e.pointerId === activePtrId)) {
        const last = state.dissection.draftPts[state.dissection.draftPts.length - 1];
        const rect = stageWrap.getBoundingClientRect();
        const lastScr = last ? imagePtToScreen(last[0], last[1]) : null;
        const scrDist = lastScr
          ? Math.hypot(e.clientX - rect.left - lastScr[0], e.clientY - rect.top - lastScr[1])
          : Infinity;
        const imgDist = last ? Math.hypot(pt[0] - last[0], pt[1] - last[1]) : Infinity;
        if (scrDist >= 2.5 && imgDist >= 0.5) {
          state.dissection.draftPts.push(pt);
        }
      }
      redrawDissectSvgAndHud();
    });

    const finishFreehandPointer = (e, cancelled = false) => {
      if (!state.dissection.isFreehandDrag) return;
      if (activePtrId != null && e.pointerId !== activePtrId) return;
      try {
        if (svgEl.hasPointerCapture(e.pointerId)) svgEl.releasePointerCapture(e.pointerId);
      } catch (_) {}
      activePtrId = null;
      state.dissection.isFreehandDrag = false;
      if (cancelled || !state.dissection.drawMode) {
        state.dissection.draftPts = [];
        state.dissection.cursorPt = null;
        redrawDissectSvgAndHud();
        return;
      }
      const pt = screenEventToImagePt(e, stageWrap, info);
      if (pt && state.dissection.draftPts.length) {
        const last = state.dissection.draftPts[state.dissection.draftPts.length - 1];
        if (Math.hypot(pt[0] - last[0], pt[1] - last[1]) >= 0.5) {
          state.dissection.draftPts.push(pt);
        }
      }
      if (state.dissection.draftPts.length >= 3 && calcRingAreaPx2(state.dissection.draftPts) >= 1.0) {
        finishDissectDraftPolygon();
      } else {
        state.dissection.draftPts = [];
        state.dissection.cursorPt = null;
        redrawDissectSvgAndHud();
        toast("Press and drag freehand around the contour to trace");
      }
    };

    svgEl.addEventListener("pointerup", (e) => finishFreehandPointer(e, false));
    svgEl.addEventListener("pointercancel", (e) => finishFreehandPointer(e, true));

    renderDissectLayersInspector();

    let OSD;
    try {
      OSD = await ensureOpenSeadragon();
    } catch (err) {
      if (centerEl.isConnected) {
        centerEl.innerHTML = `<div style="padding:28px;font-size:13px"><strong class="danger-text">Viewer script unavailable</strong><div class="muted" style="margin-top:6px">${esc(err.message)}</div></div>`;
      }
      return;
    }
    if (!centerEl.isConnected || centerEl.dataset.slideKey !== targetSlideKey) return;

    const slideEnc = encodeURIComponent(info.slide_id);
    osdViewer = _createStandardOsd(OSD, centerEl.querySelector("#dissect-osd-stage"), "__DISSECT__", slideEnc, info);
    _activeOsdSlideKey = targetSlideKey;
    osdViewer.setMouseNavEnabled(!state.dissection.drawMode);

    osdViewer.addHandler("canvas-key", (e) => {
      e.preventDefaultAction = true;
    });
    osdViewer.addHandler("open", () => {
      refreshOsdReferenceOverlayLayer("__DISSECT__", state.dissection);
      redrawDissectSvgAndHud();
    });
    osdViewer.addHandler("update-viewport", redrawDissectSvgAndHud);
    osdViewer.addHandler("animation", redrawDissectSvgAndHud);
    osdViewer.addHandler("animation-finish", redrawDissectSvgAndHud);
    osdViewer.addHandler("resize", redrawDissectSvgAndHud);
    osdViewer.addHandler("canvas-click", async (ev) => {
      if (state.dissection.drawMode || !ev.quick) return;
      const base = _getOsdBaseItem();
      if (!base) return;
      const imgPt = base.viewerElementToImageCoordinates(ev.position);

      // 1. Hit-test overlaid dissected tube polygons first so clicking any contour selects its LMD images!
      const curDet = state.dissection.detail;
      if (state.dissection.showAnnotations && curDet?.annotations?.length) {
        let hitRoi = null;
        let bestArea = Infinity;
        for (const roi of curDet.annotations) {
          if (roi.hidden) continue;
          if (_pointInMultiPolyJs(roi.polys, imgPt.x, imgPt.y)) {
            const ar = Number(roi.area_px2) || 1e18;
            if (ar < bestArea) {
              bestArea = ar;
              hitRoi = roi;
            }
          }
        }
        if (hitRoi) {
          state.dissection.selectedRoiId = hitRoi.id;
          if (hitRoi.sample_id && hitRoi.sample_id !== state.dissection.selectedSampleId) {
            state.dissection.selectedSampleId = hitRoi.sample_id;
            _pickDefaultMediaTabForSample(hitRoi.sample_id);
          }
          const redrawBtn = document.querySelector("#dv-btn-redraw");
          if (redrawBtn) redrawBtn.disabled = false;
          redrawDissectSvgAndHud();
          renderDissectRightPane();
          document.querySelector(`[data-droi-card="${CSS.escape(hitRoi.id)}"]`)?.scrollIntoView({ block: "nearest" });
          return;
        }
      }

      // 2. Otherwise inspect active reference GeoJSON layer if enabled
      if (!state.dissection.activeOverlays.size) return;
      const hitSeq = ++_histoHitSeq;
      const imgZoom = base.viewportToImageZoom(osdViewer.viewport.getZoom(true)) || 1;
      const tol = Math.max(4, 10 / imgZoom);
      const styleB64 = urlsafeB64Json({
        o: Array.from(state.dissection.activeOverlays).slice(0, 12),
        h: Array.from(state.dissection.hiddenOverlayClasses),
        fo: state.dissection.overlayOpacity,
      });
      try {
        const hit = await api(
          `/api/projects/__DISSECT__/histo/slides/${slideEnc}/overlay-hit?x=${imgPt.x.toFixed(1)}&y=${imgPt.y.toFixed(1)}&tol=${tol.toFixed(1)}&s=${styleB64}`
        );
        if (hitSeq !== _histoHitSeq) return;
        state.dissection.hitFeature = hit && hit.class ? hit : null;
        redrawDissectSvgAndHud();
      } catch (_) {}
    });

    centerEl.querySelector("#dv-z-in").addEventListener("click", () => osdViewer?.viewport.zoomBy(1.45));
    centerEl.querySelector("#dv-z-out").addEventListener("click", () => osdViewer?.viewport.zoomBy(1 / 1.45));
    centerEl.querySelector("#dv-z-fit").addEventListener("click", () => osdViewer?.viewport.goHome());
  }

  function renderDissectRightPane() {
    const rp = document.querySelector("#dissect-right-pane");
    const det = state.dissection.detail;
    if (!rp || !det) return;

    const rois = det.annotations || [];
    const tubes = det.tubes || [];
    const comps = det.compartments || [];
    const selRoi = rois.find((r) => r.id === state.dissection.selectedRoiId) || null;
    const activeSid = state.dissection.selectedSampleId || selRoi?.sample_id || tubes[0]?.sample_id || "";
    const selTube = tubes.find((t) => t.sample_id === activeSid) || tubes[0] || null;

    // Build available media tabs for selected tube (Before / After / Cap only)
    const bkey = det.block.block_key;
    const mediaOpts = [];
    for (const role of ["before", "after", "cap"]) {
      const roleCaps = (selTube?.captures || []).filter((c) => c.role === role);
      roleCaps.forEach((c, idx) => {
        mediaOpts.push({
          key: `${role}:${idx}`,
          label: c.label,
          url: c.url,
          fullUrl: c.full_url,
        });
      });
    }

    let activeMedia = mediaOpts.find((m) => m.key === state.dissection.mediaTab || m.key.startsWith(`${state.dissection.mediaTab}:`));
    if (!activeMedia && mediaOpts.length) {
      activeMedia = mediaOpts[0];
      state.dissection.mediaTab = activeMedia.key;
    }

    const tierVal = (selRoi?.confidence_tier || selTube?.confidence_tier || "").toUpperCase();
    const tierCls = `tier-${tierVal.toLowerCase()}`;

    const tubeSelectHtml =
      tubes.length > 1
        ? `<select class="text-in" id="ds-tube-sel" style="width:100%;min-height:27px;padding:2px 8px;font-size:11.5px;font-weight:560">
            ${tubes
              .map(
                (t) =>
                  `<option value="${esc(t.sample_id)}" ${t.sample_id === selTube?.sample_id ? "selected" : ""}>${esc(t.sample_id)} (${esc(t.compartment)}${t.captures?.length ? ` · ${t.captures.length} img` : ""})</option>`
              )
              .join("")}
          </select>`
        : selTube
        ? `<div style="font-weight:600;font-size:12px">${esc(selTube.sample_id)}</div>`
        : "";

    const mediaCardHtml = `
      <div>
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px;margin-bottom:6px">
          <strong style="font-size:12.5px">Mapped Dissected Images</strong>
          ${tierVal ? `<span class="dissect-tier-badge ${esc(tierCls)}">${esc(tierVal.replace("_PRIORITY", ""))}</span>` : ""}
        </div>
        ${tubeSelectHtml ? `<div style="margin-bottom:6px">${tubeSelectHtml}</div>` : ""}
        ${
          activeMedia
            ? `<div class="dissect-media-box">
                <div class="dissect-media-tabs">
                  ${mediaOpts
                    .map(
                      (m) =>
                        `<button type="button" class="histo-slide-pill ${m.key === activeMedia.key ? "active" : ""}" data-ds-mtab="${esc(m.key)}" style="padding:2px 8px;font-size:11px">${esc(m.label)}</button>`
                    )
                    .join("")}
                </div>
                <div class="dissect-media-img-wrap" id="ds-media-zoom" title="Click to enlarge full-resolution capture">
                  <img src="${esc(activeMedia.url)}" data-ds-xf-img="${esc(bkey)}" alt="${esc(activeMedia.label)}" />
                </div>
                ${_renderDissectXfBarHtml(bkey)}
              </div>`
            : `<div class="muted" style="padding:10px;border-radius:8px;background:var(--sidebar);font-size:11.5px">No exported LMD Before/After/Cap images matched for this block yet.</div>`
        }
        ${
          selTube
            ? `<div class="muted" style="margin-top:6px;font-size:11px;display:flex;flex-wrap:wrap;gap:6px 10px">
                ${selTube.freedom_stt ? `<span>STT <strong>${esc(selTube.freedom_stt)}</strong></span>` : ""}
                ${selTube.batch_date ? `<span>Cut <strong>${esc(selTube.batch_date)}</strong></span>` : ""}
                ${selTube.strip_tube ? `<span>${esc(selTube.strip_tube)}</span>` : ""}
                ${selTube.excel_area_um2 ? `<span>LMD <strong>${Math.round(selTube.excel_area_um2).toLocaleString()} µm²</strong></span>` : ""}
              </div>`
            : ""
        }
      </div>
    `;

    // Un-contoured tubes on a WSI block that can be traced in 1 click
    const contouredSids = new Set(rois.map((r) => r.sample_id).filter(Boolean));
    const untracedTubes = det.wsi_info ? tubes.filter((t) => t.sample_id && !contouredSids.has(t.sample_id)) : [];
    const untracedHtml = untracedTubes.length
      ? `<div style="display:flex;flex-direction:column;gap:4px;margin-bottom:6px">
          ${untracedTubes
            .map(
              (ut) => `<div style="display:flex;align-items:center;justify-content:space-between;gap:6px;padding:5px 8px;border-radius:7px;border:1px dashed var(--edge);font-size:11px">
                <span style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${esc(ut.sample_id)}"><strong>${esc(ut.sample_id)}</strong> <span class="muted">(${esc(ut.compartment)})</span></span>
                <button type="button" class="mini-btn" data-ds-trace="${esc(ut.sample_id)}" data-ds-tcomp="${esc(ut.compartment)}" style="min-height:21px;padding:1px 6px">+ Trace</button>
              </div>`
            )
            .join("")}
        </div>`
      : "";

    const roiCardsHtml = !rois.length
      ? `<div class="muted" style="font-size:11.5px;padding:4px 0">${det.wsi_info ? "No polygons on this WSI yet. Click <strong>Draw ROI (P)</strong> or <strong>+ Trace</strong> above." : "No WSI scan available for polygon overlay."}</div>`
      : rois
          .map((r) => {
            const isSel = r.id === state.dissection.selectedRoiId;
            const isRev = r.confidence_tier === "REVIEW_PRIORITY";
            const compOpts = comps
              .map((c) => `<option value="${esc(c.name)}" ${c.name === r.compartment ? "selected" : ""}>${esc(c.name)}</option>`)
              .join("");
            return `<div class="histo-roi-item ${isSel ? "is-selected" : ""}" data-droi-card="${esc(r.id)}">
              <div style="display:flex;align-items:center;gap:5px">
                <input type="checkbox" data-droi-vis="${esc(r.id)}" ${!r.hidden ? "checked" : ""} title="Show/hide contour" />
                <span style="width:9px;height:9px;border-radius:50%;background:${esc(r.color)};flex-shrink:0"></span>
                <input type="text" class="histo-roi-name-in" data-droi-rename="${esc(r.id)}" value="${esc(r.name)}" title="Click to rename annotation" />
                ${
                  isRev
                    ? `<button type="button" class="mini-btn" data-droi-verify="${esc(r.id)}" title="Mark contour verified" style="padding:2px 5px;min-height:22px;color:var(--green)">&#10003;</button>`
                    : ""
                }
                <button type="button" class="mini-btn" data-droi-fly="${esc(r.id)}" title="Zoom to contour &amp; show LMD images" style="padding:2px 5px;min-height:22px">&#8982;</button>
                <button type="button" class="mini-btn" data-droi-redraw="${esc(r.id)}" title="Freehand retrace contour on WSI" style="padding:2px 5px;min-height:22px">&#8635;</button>
                <button type="button" class="mini-btn" data-droi-del="${esc(r.id)}" title="Delete contour" style="padding:2px 5px;min-height:22px">&times;</button>
              </div>
              <div style="display:flex;align-items:center;justify-content:space-between;gap:6px">
                <select class="text-in" data-droi-comp="${esc(r.id)}" style="min-height:22px;padding:1px 6px;font-size:11px;width:auto;max-width:138px">
                  ${compOpts}
                  <option value="__CUSTOM__">+ Custom…</option>
                </select>
                <span class="muted" style="font-variant-numeric:tabular-nums;font-size:11px">${esc(fmtAreaUm2(r.area_um2, r.area_px2))}</span>
              </div>
              ${
                r.review_flags?.length
                  ? `<div style="font-size:10.5px;color:var(--amber)">Flags: ${esc(r.review_flags.join(", "))}</div>`
                  : ""
              }
            </div>`;
          })
          .join("");

    rp.innerHTML = `
      ${mediaCardHtml}

      <div style="border-top:1px solid var(--line);padding-top:10px;display:flex;flex-direction:column;gap:6px">
        <div style="display:flex;align-items:center;justify-content:space-between;gap:6px">
          <strong style="font-size:12.5px">WSI Contours (${rois.length})</strong>
          <label style="display:flex;align-items:center;gap:4px;font-size:11px;cursor:pointer" title="Show/hide all contours (V)">
            <input type="checkbox" id="ds-all-vis" ${state.dissection.showAnnotations ? "checked" : ""} />
            Show
          </label>
        </div>
        ${untracedHtml}
        <div style="display:flex;flex-direction:column;gap:6px">${roiCardsHtml}</div>
        ${
          det.has_pipeline_backup
            ? `<button type="button" class="ghost-btn" id="ds-restore-bak" style="margin-top:4px;min-height:27px;font-size:11.5px">Restore Pipeline Original</button>`
            : ""
        }
      </div>
    `;

    rp.querySelector("#ds-tube-sel")?.addEventListener("change", (e) => {
      state.dissection.selectedSampleId = e.target.value;
      const matchRoi = rois.find((r) => r.sample_id === e.target.value);
      if (matchRoi) {
        state.dissection.selectedRoiId = matchRoi.id;
        flyToRoi(matchRoi);
        redrawDissectSvgAndHud();
      }
      _pickDefaultMediaTabForSample(e.target.value);
      if (!det.wsi_info) mountDissectCenterAndRight();
      else renderDissectRightPane();
    });

    rp.querySelectorAll("[data-ds-mtab]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.dissection.mediaTab = btn.dataset.dsMtab;
        if (!det.wsi_info && btn.dataset.dsMtab.includes(":")) {
          const [role, idxStr] = btn.dataset.dsMtab.split(":");
          const roleCaps = (selTube?.captures || []).filter((c) => c.role === role);
          const targetCap = roleCaps[Number(idxStr) || 0];
          const fullIdx = (selTube?.captures || []).indexOf(targetCap);
          if (fullIdx >= 0) state.dissection.captureIdx = fullIdx;
          mountDissectCenterAndRight();
        } else {
          renderDissectRightPane();
        }
      })
    );

    rp.querySelector("#ds-media-zoom")?.addEventListener("click", () => {
      if (!activeMedia) return;
      openSheet(
        `${selTube?.sample_id || det.block.block_id} — ${activeMedia.label}`,
        `<div class="dissect-modal-media">
          <div class="dissect-modal-img-stage">
            <img src="${esc(activeMedia.fullUrl)}" data-ds-xf-img="${esc(bkey)}" alt="${esc(activeMedia.label)}" />
          </div>
          ${_renderDissectXfBarHtml(bkey)}
        </div>`,
        (root) => _bindDissectXfScope(root, bkey),
        true
      );
    });
    _bindDissectXfScope(rp, bkey);

    rp.querySelector("#ds-all-vis")?.addEventListener("change", (e) => {
      state.dissection.showAnnotations = e.target.checked;
      redrawDissectSvgAndHud();
    });

    rp.querySelectorAll("[data-ds-trace]").forEach((btn) =>
      btn.addEventListener("click", () => {
        state.dissection.selectedSampleId = btn.dataset.dsTrace;
        toggleDissectDrawMode(true, {
          traceSampleId: btn.dataset.dsTrace,
          compartment: btn.dataset.dsTcomp || state.dissection.activeComp,
        });
        toast(`Drag freehand on the H&E slide to trace ${btn.dataset.dsTrace}`);
      })
    );

    rp.querySelectorAll("[data-droi-vis]").forEach((chk) =>
      chk.addEventListener("change", () => {
        const hit = rois.find((x) => x.id === chk.dataset.droiVis);
        if (hit) {
          hit.hidden = !chk.checked;
          redrawDissectSvgAndHud();
        }
      })
    );

    rp.querySelectorAll("[data-droi-fly]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const hit = rois.find((x) => x.id === btn.dataset.droiFly);
        if (!hit) return;
        state.dissection.selectedRoiId = hit.id;
        if (hit.sample_id) {
          state.dissection.selectedSampleId = hit.sample_id;
          _pickDefaultMediaTabForSample(hit.sample_id);
        }
        const redrawBtn = document.querySelector("#dv-btn-redraw");
        if (redrawBtn) redrawBtn.disabled = false;
        flyToRoi(hit);
        redrawDissectSvgAndHud();
        renderDissectRightPane();
      })
    );

    rp.querySelectorAll("[data-droi-redraw]").forEach((btn) =>
      btn.addEventListener("click", () => {
        const hit = rois.find((x) => x.id === btn.dataset.droiRedraw);
        if (!hit) return;
        state.dissection.selectedRoiId = hit.id;
        flyToRoi(hit);
        toggleDissectDrawMode(true, { redrawId: hit.id, compartment: hit.compartment });
        toast(`Drag freehand on the H&E slide to retrace ${hit.name}`);
      })
    );

    rp.querySelectorAll("[data-droi-verify]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const hit = rois.find((x) => x.id === btn.dataset.droiVerify);
        if (!hit) return;
        hit.confidence_tier = "VERIFIED";
        hit.review_flags = [];
        hit.name = hit.name.replace(/\s*\[REVIEW\]\s*/gi, " ").trim();
        await persistDissectAnnotations(det.block.block_key);
        toast("Marked contour verified");
      })
    );

    rp.querySelectorAll("[data-droi-rename]").forEach((inp) => {
      inp.addEventListener("focus", () => {
        const hit = rois.find((x) => x.id === inp.dataset.droiRename);
        if (hit) {
          state.dissection.selectedRoiId = hit.id;
          if (hit.sample_id && hit.sample_id !== state.dissection.selectedSampleId) {
            state.dissection.selectedSampleId = hit.sample_id;
            _pickDefaultMediaTabForSample(hit.sample_id);
          }
          const redrawBtn = document.querySelector("#dv-btn-redraw");
          if (redrawBtn) redrawBtn.disabled = false;
          redrawDissectSvgAndHud();
        }
      });
      inp.addEventListener("change", async () => {
        const hit = rois.find((x) => x.id === inp.dataset.droiRename);
        const val = inp.value.trim();
        if (!hit || !val || hit.name === val) {
          if (hit) inp.value = hit.name;
          return;
        }
        const prev = hit.name;
        hit.name = val;
        try {
          await persistDissectAnnotations(det.block.block_key);
        } catch (_) {
          hit.name = prev;
          renderDissectRightPane();
        }
      });
      inp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          inp.blur();
        }
      });
    });

    rp.querySelectorAll("[data-droi-comp]").forEach((sel) =>
      sel.addEventListener("change", async () => {
        const hit = rois.find((x) => x.id === sel.dataset.droiComp);
        if (!hit) return;
        let nextComp = sel.value;
        if (nextComp === "__CUSTOM__") {
          const typed = (window.prompt("Custom compartment label:", hit.compartment) || "").trim().toUpperCase();
          if (!typed) {
            sel.value = hit.compartment;
            return;
          }
          nextComp = typed;
        }
        const prevC = hit.compartment;
        hit.compartment = nextComp;
        const cMatch = comps.find((c) => c.name.toUpperCase() === nextComp.toUpperCase());
        if (cMatch) hit.color = cMatch.color;
        try {
          await persistDissectAnnotations(det.block.block_key);
        } catch (_) {
          hit.compartment = prevC;
          renderDissectRightPane();
        }
      })
    );

    rp.querySelectorAll("[data-droi-del]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        const prev = det.annotations.map((a) => ({ ...a }));
        det.annotations = det.annotations.filter((x) => x.id !== btn.dataset.droiDel);
        if (state.dissection.selectedRoiId === btn.dataset.droiDel) state.dissection.selectedRoiId = "";
        try {
          await persistDissectAnnotations(det.block.block_key);
          toast("Removed dissection contour");
        } catch (_) {
          det.annotations = prev;
          redrawDissectSvgAndHud();
          renderDissectRightPane();
        }
      })
    );

    rp.querySelector("#ds-restore-bak")?.addEventListener("click", () => {
      openConfirmSheet(
        "Restore pipeline original contours?",
        `This resets ${det.geojson_file} back to the original pipeline registration output (a backup of your current edits is saved automatically).`,
        async () => {
          await persistDissectAnnotations(det.block.block_key, "restore_pipeline_backup");
          toast("Restored original pipeline GeoJSON");
        }
      );
    });
  }

  async function openDissectionConfigSheet() {
    let ov = state.dissection.overview;
    if (!ov) ov = await loadDissectionOverview(true);
    const cfg = ov?.config || {};
    const sum = ov?.summary || {};
    const eng = ov?.engine || {};
    const engBadge = eng.gpu_accelerated ? `GPU (${eng.gpu_name} · nvJPEG)` : "CPU Multi-thread";

    openSheet("Dissection Mapping Folders", `
      <form id="f-dissect-cfg" class="modal-body">
        <div class="input-card" style="padding:10px 12px;font-size:12.5px">
          <div><strong>${sum.wsi_overlaid_blocks || 0}</strong> WSI slides overlaid &middot; <strong>${sum.total_tubes || 0}</strong> dissected tubes &middot; <strong>${(sum.total_mapped_images || 0).toLocaleString()}</strong> LMD captures</div>
          <div class="muted" style="margin-top:3px">Server Renderer: <strong>${esc(engBadge)}</strong></div>
        </div>
        <label class="field">Dissection Mapping Root Folder
          <input type="text" id="dc-root" value="${esc(cfg.root_dir || "")}" placeholder="/path/to/Dissection_Mapping" />
        </label>
        <label class="field">Master Dissection Mapping Workbook (.xlsx)
          <input type="text" id="dc-xlsx" value="${esc(cfg.master_xlsx || "")}" placeholder="/path/to/Master_Dissection_Image_Mapping.xlsx" />
        </label>
        <label class="field">WSI Registered GeoJSON Folder (editable working contours)
          <input type="text" id="dc-geo" value="${esc(cfg.geojson_dir || "")}" placeholder="/path/to/WSI_GeoJSON_Annotations/geojson" />
        </label>
        <label class="field">Mapped LMD TIFF Images Folder (Before / After / Cap)
          <input type="text" id="dc-map" value="${esc(cfg.mapped_images_dir || "")}" placeholder="/path/to/Mapped_Images" />
        </label>
        <div class="modal-btns">
          <button type="button" class="ghost-btn" id="dc-reset" style="margin-right:auto">Reset Defaults</button>
          <button type="button" class="ghost-btn" id="dc-cancel">Cancel</button>
          <button type="submit" class="primary-btn" id="dc-save">Save &amp; Rescan</button>
        </div>
      </form>
    `, (root) => {
      root.querySelector("#dc-cancel").addEventListener("click", closeSheet);
      root.querySelector("#dc-reset").addEventListener("click", async () => {
        state.dissection.overview = await api("/api/dissection/config", {
          method: "PUT",
          body: { reset_defaults: true },
        });
        state.dissection.selectedBlockKey = "";
        state.dissection.detail = null;
        closeSheet();
        toast("Reset Dissection folders to defaults");
        renderChrome();
        renderCanvas();
      });
      root.querySelector("#f-dissect-cfg").addEventListener("submit", async (e) => {
        e.preventDefault();
        const btn = root.querySelector("#dc-save");
        btn.disabled = true;
        btn.textContent = "Scanning…";
        try {
          state.dissection.overview = await api("/api/dissection/config", {
            method: "PUT",
            body: {
              root_dir: root.querySelector("#dc-root").value,
              master_xlsx: root.querySelector("#dc-xlsx").value,
              geojson_dir: root.querySelector("#dc-geo").value,
              mapped_images_dir: root.querySelector("#dc-map").value,
            },
          });
          state.dissection.selectedBlockKey = "";
          state.dissection.detail = null;
          closeSheet();
          toast("Rescanned dissection mapping workspace");
          renderChrome();
          renderCanvas();
        } catch (err) {
          btn.disabled = false;
          btn.textContent = "Save & Rescan";
          toast(err.message || "Failed to update dissection folders");
        }
      });
    });
  }

  boot();
})();
