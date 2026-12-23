// Focal Cloud Lite — Off-VPN Cloudflare Worker + SQLite Durable Object
// Serves Tasks, Calendar, Experiments (with Dissection Queue), RNA-Seq, Protocols,
// Timer, and Lab Memo off-VPN while keeping Projects physically air-gapped on campus.

import { scryptSync, timingSafeEqual, randomBytes, createHash } from "node:crypto";
import { ASSETS } from "./assets.js";

const APP_VERSION = "0.7.6";
const SHELL_VERSION = 3;
const SESSION_COOKIE = "focal_session";

function jsonResp(data, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(data), {
    status,
    headers: {
      "Content-Type": "application/json; charset=utf-8",
      "Cache-Control": "no-store",
      ...extraHeaders,
    },
  });
}

function textResp(body, contentType = "text/plain; charset=utf-8", status = 200, extraHeaders = {}) {
  return new Response(body, {
    status,
    headers: {
      "Content-Type": contentType,
      "Cache-Control": "no-cache",
      ...extraHeaders,
    },
  });
}

function parseCookies(cookieHeader) {
  const out = {};
  if (!cookieHeader) return out;
  for (const part of cookieHeader.split(";")) {
    const eq = part.indexOf("=");
    if (eq > 0) {
      out[part.slice(0, eq).trim()] = decodeURIComponent(part.slice(eq + 1).trim());
    }
  }
  return out;
}

function verifyScryptPassword(password, stored) {
  try {
    const parts = String(stored || "").split("$");
    if (parts.length !== 3 || parts[0] !== "scrypt") return false;
    const salt = Buffer.from(parts[1], "hex");
    const expected = Buffer.from(parts[2], "hex");
    const actual = scryptSync(Buffer.from(String(password), "utf-8"), salt, expected.length, {
      N: 16384,
      r: 8,
      p: 1,
    });
    return actual.length === expected.length && timingSafeEqual(actual, expected);
  } catch (_) {
    return false;
  }
}

function verifyBearerSecret(authHeader, expectedSecret) {
  if (!expectedSecret || !authHeader || !authHeader.toLowerCase().startsWith("bearer ")) return false;
  const given = Buffer.from(authHeader.slice(7).trim(), "utf-8");
  const exp = Buffer.from(String(expectedSecret), "utf-8");
  return given.length === exp.length && timingSafeEqual(given, exp);
}

function hashSessionToken(rawToken) {
  return createHash("sha256").update(`focal-cloud-sess:${rawToken}`).digest("hex");
}

function todayIsoInTz(tz = "Asia/Singapore") {
  try {
    return new Intl.DateTimeFormat("en-CA", {
      timeZone: tz,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
    }).format(new Date());
  } catch (_) {
    return new Date().toISOString().slice(0, 10);
  }
}

function nowMinutesInTz(tz = "Asia/Singapore") {
  try {
    const parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: tz,
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).formatToParts(new Date());
    const hr = Number(parts.find((p) => p.type === "hour")?.value || 0) % 24;
    const mn = Number(parts.find((p) => p.type === "minute")?.value || 0);
    return hr * 60 + mn;
  } catch (_) {
    const d = new Date();
    return d.getUTCHours() * 60 + d.getUTCMinutes();
  }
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

function isEventOverInTz(ev, refToday, nowMin) {
  const edate = String(ev?.end_date || "");
  if (edate < refToday) return true;
  if (edate > refToday) return false;
  const endMin = parseEventEndMinutes(ev);
  return endMin != null && nowMin >= endMin;
}

function addDaysIso(isoDate, deltaDays) {
  const [y, m, d] = isoDate.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + deltaDays));
  return dt.toISOString().slice(0, 10);
}

function naturalCompare(a, b) {
  return String(a || "").localeCompare(String(b || ""), undefined, { numeric: true, sensitivity: "base" });
}

function escHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function slugifyProtocol(name) {
  const s = String(name || "")
    .trim()
    .replace(/[^a-zA-Z0-9_-]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase();
  if (!s) throw new Error("Invalid protocol title or slug");
  return s;
}

// Lightweight Markdown SOP parser for protocols created/edited while off-VPN
// (re-parsed canonically by app/markdown_sop.py once synced to the Lab Server)
function parseProtocolLite(slug, content) {
  const lines = String(content || "").split(/\r?\n/);
  let idx = 0;
  const meta = {};
  if (lines[0]?.trim() === "---") {
    idx = 1;
    while (idx < lines.length && lines[idx].trim() !== "---") {
      const m = lines[idx].match(/^([A-Za-z0-9_-]+)\s*:\s*(.*)$/);
      if (m) meta[m[1].toLowerCase()] = m[2].trim();
      idx++;
    }
    if (idx < lines.length) idx++;
  }
  const bodyLines = lines.slice(idx);
  const h1 = bodyLines.find((l) => /^#\s+/.test(l.trim()));
  const title = meta.title || (h1 ? h1.trim().replace(/^#\s+/, "") : slug);
  const category = meta.category || "General";
  const version = meta.version || "1.0";
  const tags = meta.tags
    ? meta.tags.split(",").map((t) => t.trim()).filter(Boolean)
    : [];
  const ovMatch = content.match(/<!--\s*(?:calculator:\s*)?overage\s*=\s*(\d+(?:\.\d+)?)%?\s*-->/i);
  const defaultOverage = ovMatch ? Number(ovMatch[1]) : 10;

  const steps = [];
  let stepSeq = 0;
  const htmlParts = [];
  for (const raw of bodyLines) {
    const t = raw.trim();
    if (!t || t.startsWith("<!--")) continue;
    const chk = t.match(/^-\s*\[( |x|X)\]\s+(.*)$/);
    if (chk) {
      stepSeq++;
      const sid = `step-${stepSeq}`;
      const defaultChecked = chk[1].toLowerCase() === "x";
      steps.push({ id: sid, text: chk[2], timers: [], default_checked: defaultChecked });
      htmlParts.push(
        `<div class="sop-step" data-step-id="${sid}"><label class="sop-step-label"><input type="checkbox" class="sop-check" data-step="${sid}" ${defaultChecked ? "checked" : ""}/> <span>${escHtml(chk[2])}</span></label></div>`
      );
    } else if (t.startsWith("### ")) {
      htmlParts.push(`<h3>${escHtml(t.slice(4))}</h3>`);
    } else if (t.startsWith("## ")) {
      htmlParts.push(`<h2>${escHtml(t.slice(3))}</h2>`);
    } else if (t.startsWith("# ")) {
      htmlParts.push(`<h1>${escHtml(t.slice(2))}</h1>`);
    } else if (t.startsWith("> ")) {
      htmlParts.push(`<blockquote>${escHtml(t.slice(2))}</blockquote>`);
    } else {
      htmlParts.push(`<p>${escHtml(t)}</p>`);
    }
  }
  return {
    slug,
    title,
    version,
    category,
    tags,
    format: "markdown",
    step_count: steps.length,
    timer_count: 0,
    calc_table_count: 0,
    has_pcr_calc: /pcr_cycles/i.test(content),
    default_overage_pct: defaultOverage,
    updated_at: new Date().toISOString().slice(0, 19),
    steps,
    tables: [],
    html: `<div class="sop-doc">${htmlParts.join("\n")}</div>`,
    raw: content,
  };
}

function icsEscape(v) {
  return String(v || "")
    .replace(/\\/g, "\\\\")
    .replace(/;/g, "\\;")
    .replace(/,/g, "\\,")
    .replace(/\r?\n/g, "\\n");
}

function buildIcs(tasks, calName = "Focal", events = []) {
  const stamp = new Date().toISOString().replace(/[-:]/g, "").replace(/\.\d+Z$/, "Z");
  const lines = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//Focal Cloud Lite//EN",
    "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH",
    `X-WR-CALNAME:${icsEscape(calName)}`,
  ];
  for (const t of tasks || []) {
    if (t.status === "skipped") continue;
    const dStr = (t.effective_date || t.scheduled_date || "").replace(/-/g, "");
    if (dStr.length !== 8) continue;
    const nextStr = addDaysIso(t.effective_date || t.scheduled_date, 1).replace(/-/g, "");
    const prefix = t.project_slug ? `[${t.project_slug}] ` : "";
    const doneMark = t.status === "done" ? "✓ " : "";
    lines.push("BEGIN:VEVENT");
    lines.push(`UID:focal-task-${t.id}@focal.local`);
    lines.push(`DTSTAMP:${stamp}`);
    lines.push(`DTSTART;VALUE=DATE:${dStr}`);
    lines.push(`DTEND;VALUE=DATE:${nextStr}`);
    lines.push(`SUMMARY:${icsEscape(doneMark + prefix + t.title)}`);
    if (t.notes) lines.push(`DESCRIPTION:${icsEscape(t.notes)}`);
    lines.push("STATUS:CONFIRMED");
    lines.push("END:VEVENT");
  }
  for (const ev of events || []) {
    const sStr = (ev.start_date || "").replace(/-/g, "");
    if (sStr.length !== 8) continue;
    const eStr = addDaysIso(ev.end_date || ev.start_date, 1).replace(/-/g, "");
    lines.push("BEGIN:VEVENT");
    lines.push(`UID:focal-event-${ev.id}@focal.local`);
    lines.push(`DTSTAMP:${stamp}`);
    lines.push(`DTSTART;VALUE=DATE:${sStr}`);
    lines.push(`DTEND;VALUE=DATE:${eStr}`);
    lines.push(`SUMMARY:${icsEscape("Blocked: " + ev.title)}`);
    lines.push("TRANSP:OPAQUE");
    lines.push("STATUS:CONFIRMED");
    lines.push("END:VEVENT");
  }
  lines.push("END:VCALENDAR");
  return lines.join("\r\n") + "\r\n";
}

function emptyUserState() {
  return {
    tz: "Asia/Singapore",
    tasks: [],
    events: [],
    templates: [],
    experiments: [],
    block_statuses: [], // [{project_slug, project_name, comp_order, block_id, dissection_complete, dissection_queue, dissection_priority, remark}]
    rnaseq_libraries: [],
    protocols: {},      // slug -> full parsed protocol object + .raw
    runs: [],
    sidebar_prefs: { scratchpad: "", pinned_protocols: [], pins_customized: false },
  };
}

function decorateTasks(tasks, experiments, refToday) {
  const expMap = new Map((experiments || []).map((e) => [Number(e.id), e]));
  return (tasks || []).map((t) => {
    const exp = t.experiment_id ? expMap.get(Number(t.experiment_id)) : null;
    const rolled = (t.status === "planned" || t.status === "in_progress") && t.scheduled_date < refToday;
    return {
      ...t,
      experiment_title: exp ? exp.title : (t.experiment_title || null),
      experiment_batch: exp ? exp.batch_id : (t.experiment_batch || null),
      rolled_over: rolled,
      effective_date: rolled ? refToday : t.scheduled_date,
    };
  });
}

function filterTasksByScope(allDecorated, scope, refToday) {
  const weekEnd = addDaysIso(refToday, 6);
  let rows = allDecorated;
  if (scope === "today") {
    rows = allDecorated.filter(
      (t) => t.scheduled_date === refToday || (t.scheduled_date < refToday && (t.status === "planned" || t.status === "in_progress"))
    );
  } else if (scope === "week") {
    rows = allDecorated.filter(
      (t) =>
        (t.scheduled_date >= refToday && t.scheduled_date <= weekEnd) ||
        (t.scheduled_date < refToday && (t.status === "planned" || t.status === "in_progress"))
    );
  }
  return rows.slice().sort((a, b) => {
    if (a.scheduled_date !== b.scheduled_date) return a.scheduled_date.localeCompare(b.scheduled_date);
    const ta = a.start_time || "99:99";
    const tb = b.start_time || "99:99";
    if (ta !== tb) return ta.localeCompare(tb);
    return Number(a.id) - Number(b.id);
  });
}

function buildCollatedDissectionQueue(blockStatuses) {
  const byProj = new Map();
  for (const bs of blockStatuses || []) {
    const q = bs.dissection_queue || {};
    const entries = Object.entries(q).filter(([, c]) => Number(c) > 0);
    if (!entries.length) continue;
    if (!byProj.has(bs.project_slug)) {
      byProj.set(bs.project_slug, {
        project_slug: bs.project_slug,
        project_name: bs.project_name || bs.project_slug.replace(/_/g, " "),
        comp_order: bs.comp_order || ["STROMAL", "EPITHELIAL", "SEROMUCOGLAND"],
        items: [],
      });
    }
    byProj.get(bs.project_slug).items.push({
      block_id: bs.block_id,
      queue: Object.fromEntries(entries.map(([k, v]) => [String(k).toUpperCase(), Number(v)])),
      priority: Boolean(bs.dissection_priority),
      remark: bs.remark || "",
    });
  }
  const out = [];
  const sortedProjs = Array.from(byProj.values()).sort((a, b) => a.project_name.toLowerCase().localeCompare(b.project_name.toLowerCase()));
  for (const pdata of sortedProjs) {
    const orderIdx = new Map((pdata.comp_order || []).map((c, i) => [c, i]));
    const itemsSorted = pdata.items.slice().sort((a, b) => {
      const pa = a.priority ? 0 : 1;
      const pb = b.priority ? 0 : 1;
      return pa !== pb ? pa - pb : naturalCompare(a.block_id, b.block_id);
    });
    const areaTotalsMap = new Map();
    const normItems = itemsSorted.map((it) => {
      const orderedEntries = Object.entries(it.queue).sort(([a], [b]) => {
        const ia = orderIdx.has(a) ? orderIdx.get(a) : 999;
        const ib = orderIdx.has(b) ? orderIdx.get(b) : 999;
        return ia !== ib ? ia - ib : a.localeCompare(b);
      });
      for (const [area, cnt] of orderedEntries) {
        areaTotalsMap.set(area, (areaTotalsMap.get(area) || 0) + cnt);
      }
      return {
        block_id: it.block_id,
        queue: Object.fromEntries(orderedEntries),
        priority: it.priority,
        remark: it.remark,
      };
    });
    const areaTotals = Array.from(areaTotalsMap.entries())
      .sort(([a], [b]) => {
        const ia = orderIdx.has(a) ? orderIdx.get(a) : 999;
        const ib = orderIdx.has(b) ? orderIdx.get(b) : 999;
        return ia !== ib ? ia - ib : a.localeCompare(b);
      })
      .map(([area, count]) => ({ area, count }));
    out.push({
      project_slug: pdata.project_slug,
      project_name: pdata.project_name,
      patient_count: normItems.length,
      priority_count: normItems.filter((x) => x.priority).length,
      total_captures: areaTotals.reduce((a, x) => a + x.count, 0),
      area_totals: areaTotals,
      items: normItems,
    });
  }
  return out;
}

function buildRnaseqView(libs, urlObj) {
  const libType = (urlObj.searchParams.get("lib_type") || "").toUpperCase();
  const projSlug = urlObj.searchParams.get("project_slug") || "";
  const statusFlt = (urlObj.searchParams.get("status_filter") || "").toLowerCase();
  const search = (urlObj.searchParams.get("search") || "").trim().toLowerCase();

  const all = libs || [];
  const counts = {
    total: all.length,
    lcm: all.filter((x) => x.lib_type === "LCM").length,
    bulk: all.filter((x) => x.lib_type === "BULK").length,
    sequenced: all.filter((x) => x.status === "sequenced").length,
    prepped: all.filter((x) => x.status === "prepped").length,
    hold: all.filter((x) => x.status === "hold").length,
    in_analysis: all.filter((x) => x.in_analysis).length,
  };

  const projCountsMap = new Map();
  for (const x of all) {
    if (!x.project_slug) continue;
    projCountsMap.set(x.project_slug, (projCountsMap.get(x.project_slug) || 0) + 1);
  }
  const projects = Array.from(projCountsMap.entries())
    .sort((a, b) => a[0].localeCompare(b[0]))
    .map(([slug, count]) => ({ project_slug: slug, project_name: slug.replace(/_/g, " "), count }));

  const filtered = all.filter((x) => {
    if (libType && libType !== "ALL" && x.lib_type !== libType) return false;
    if (projSlug && projSlug !== "__ALL__" && x.project_slug !== projSlug) return false;
    if (statusFlt === "sequenced" && x.status !== "sequenced") return false;
    if (statusFlt === "unsequenced" && x.status === "sequenced") return false;
    if (statusFlt && !["sequenced", "unsequenced"].includes(statusFlt) && x.status !== statusFlt) return false;
    if (search) {
      const hay = `${x.sample_id} ${x.block_id} ${x.project_slug} ${x.compartment} ${x.batch_no || ""} ${x.pooling_date || ""} ${x.notes || ""}`.toLowerCase();
      if (!hay.includes(search)) return false;
    }
    return true;
  });

  return {
    counts,
    projects,
    cohorts: [],
    compartments: [],
    batches: [],
    libraries: filtered,
  };
}

// Apply a mutation op onto a mutable user state object (used both on live off-VPN requests
// and when re-applying un-acked ops after a Lab Server snapshot push!)
function applyMutationOp(st, op, nextIdFn) {
  const act = op.action;
  const p = op.payload || {};
  const nowIso = op.ts || new Date().toISOString().slice(0, 19);
  const today = todayIsoInTz(st.tz);

  if (act === "task.create") {
    const id = op.assigned_id || nextIdFn();
    op.assigned_id = id;
    const item = {
      id,
      experiment_id: p.experiment_id ? Number(p.experiment_id) : null,
      project_slug: p.project_slug || null,
      protocol_slug: String(p.protocol_slug || "").trim(),
      title: String(p.title || "").trim(),
      scheduled_date: p.scheduled_date || today,
      start_time: String(p.start_time || "").trim(),
      duration_min: Math.max(5, Number(p.duration_min) || 60),
      status: "planned",
      notes: String(p.notes || "").trim(),
      completed_at: "",
      created_at: nowIso,
    };
    st.tasks.push(item);
    return item;
  }

  if (act === "task.update") {
    const t = st.tasks.find((x) => Number(x.id) === Number(op.id));
    if (!t) return null;
    for (const k of ["title", "start_time", "protocol_slug", "notes", "scheduled_date"]) {
      if (p[k] !== undefined && p[k] !== null) t[k] = String(p[k]).trim();
    }
    if ("project_slug" in p) t.project_slug = p.project_slug ? String(p.project_slug).trim() : null;
    if (p.duration_min !== undefined) t.duration_min = Math.max(5, Number(p.duration_min) || 60);
    if (p.status) {
      t.status = String(p.status);
      t.completed_at = t.status === "done" ? nowIso : "";
    }
    return t;
  }

  if (act === "task.delete") {
    st.tasks = st.tasks.filter((x) => Number(x.id) !== Number(op.id));
    return { ok: true };
  }

  if (act === "event.create") {
    const id = op.assigned_id || nextIdFn();
    op.assigned_id = id;
    const sdate = p.start_date || today;
    const ev = {
      id,
      title: String(p.title || "").trim(),
      start_date: sdate,
      end_date: p.end_date || sdate,
      start_time: String(p.start_time || "").trim(),
      end_time: String(p.end_time || "").trim(),
      category: String(p.category || "event").toLowerCase(),
      notes: String(p.notes || "").trim(),
      created_at: nowIso,
    };
    st.events.push(ev);
    return ev;
  }

  if (act === "event.update") {
    const ev = st.events.find((x) => Number(x.id) === Number(op.id));
    if (!ev) return null;
    for (const k of ["title", "start_date", "end_date", "start_time", "end_time", "category", "notes"]) {
      if (p[k] !== undefined && p[k] !== null) ev[k] = String(p[k]).trim();
    }
    return ev;
  }

  if (act === "event.delete") {
    st.events = st.events.filter((x) => Number(x.id) !== Number(op.id));
    return { ok: true };
  }

  if (act === "template.save") {
    const cleanSteps = (p.steps || [])
      .filter((s) => String(s.title || "").trim())
      .map((s) => ({
        day_offset: Number(s.day_offset || 0),
        title: String(s.title).trim(),
        duration_min: Math.max(5, Number(s.duration_min) || 60),
        start_time: String(s.start_time || "").trim(),
        protocol_slug: String(s.protocol_slug || "").trim(),
      }));
    if (op.id) {
      const existing = st.templates.find((x) => Number(x.id) === Number(op.id));
      if (existing) {
        existing.name = String(p.name || "").trim();
        existing.description = String(p.description || "").trim();
        existing.steps = cleanSteps;
        return existing;
      }
    }
    const id = op.assigned_id || nextIdFn();
    op.assigned_id = id;
    const tpl = {
      id,
      name: String(p.name || "").trim(),
      description: String(p.description || "").trim(),
      steps: cleanSteps,
      created_at: nowIso,
    };
    st.templates.push(tpl);
    return tpl;
  }

  if (act === "template.delete") {
    st.templates = st.templates.filter((x) => Number(x.id) !== Number(op.id));
    return { ok: true };
  }

  if (act === "experiment.create") {
    const id = op.assigned_id || nextIdFn();
    op.assigned_id = id;
    const startDate = p.start_date || today;
    let steps = p.steps;
    if (!steps && p.template_id) {
      const tpl = st.templates.find((x) => Number(x.id) === Number(p.template_id));
      steps = tpl ? tpl.steps : [];
    }
    const exp = {
      id,
      project_slug: p.project_slug || null,
      title: String(p.title || "").trim(),
      batch_id: String(p.batch_id || "").trim(),
      start_date: startDate,
      status: "active",
      notes: String(p.notes || "").trim(),
      created_at: nowIso,
    };
    st.experiments.push(exp);
    const expTasks = [];
    for (const s of steps || []) {
      const stitle = String(s.title || "").trim();
      if (!stitle) continue;
      const tid = nextIdFn();
      const t = {
        id: tid,
        experiment_id: id,
        project_slug: exp.project_slug,
        protocol_slug: String(s.protocol_slug || "").trim(),
        title: stitle,
        scheduled_date: addDaysIso(startDate, Number(s.day_offset || 0)),
        start_time: String(s.start_time || "").trim(),
        duration_min: Math.max(5, Number(s.duration_min) || 60),
        status: "planned",
        notes: String(s.notes || "").trim(),
        completed_at: "",
        created_at: nowIso,
      };
      st.tasks.push(t);
      expTasks.push(t);
    }
    return { ...exp, tasks: expTasks };
  }

  if (act === "experiment.update") {
    const exp = st.experiments.find((x) => Number(x.id) === Number(op.id));
    if (!exp) return null;
    for (const k of ["title", "batch_id", "status", "notes"]) {
      if (p[k] !== undefined) exp[k] = String(p[k] || "").trim();
    }
    if ("project_slug" in p) exp.project_slug = p.project_slug ? String(p.project_slug).trim() : null;
    return exp;
  }

  if (act === "experiment.shift") {
    const delta = Number(p.delta_days || 0);
    for (const t of st.tasks) {
      if (Number(t.experiment_id) === Number(op.id) && (t.status === "planned" || t.status === "in_progress")) {
        t.scheduled_date = addDaysIso(t.scheduled_date, delta);
      }
    }
    return st.experiments.find((x) => Number(x.id) === Number(op.id)) || { ok: true };
  }

  if (act === "experiment.delete") {
    st.experiments = st.experiments.filter((x) => Number(x.id) !== Number(op.id));
    st.tasks = st.tasks.filter((x) => Number(x.experiment_id) !== Number(op.id));
    return { ok: true };
  }

  if (act === "block.upsert") {
    const ps = String(p.project_slug || "").trim();
    const bid = String(p.block_id || "").trim();
    if (!ps || !bid) return null;
    let rec = st.block_statuses.find((x) => x.project_slug === ps && x.block_id === bid);
    if (!rec) {
      rec = {
        project_slug: ps,
        project_name: ps.replace(/_/g, " "),
        comp_order: ps === "Nasal_Polyp" ? ["STROMAL", "EPITHELIAL", "SEROMUCOGLAND"] : [],
        block_id: bid,
        dissection_complete: false,
        dissection_queue: {},
        dissection_priority: false,
        remark: "",
      };
      st.block_statuses.push(rec);
    }
    if ("dissection_complete" in p && p.dissection_complete !== null) {
      rec.dissection_complete = Boolean(p.dissection_complete);
    }
    if ("remark" in p && p.remark !== null) {
      rec.remark = String(p.remark).trim();
    }
    if ("dissection_queue" in p && p.dissection_queue !== null) {
      const cleaned = {};
      for (const [k, v] of Object.entries(p.dissection_queue || {})) {
        const area = String(k || "").trim().toUpperCase();
        const cnt = Number(v) || 0;
        if (area && cnt > 0) cleaned[area] = Math.min(99, Math.round(cnt));
      }
      rec.dissection_queue = cleaned;
      if (!Object.keys(cleaned).length && !("dissection_priority" in p)) {
        rec.dissection_priority = false;
      }
    }
    if ("dissection_priority" in p && p.dissection_priority !== null) {
      rec.dissection_priority = Boolean(p.dissection_priority);
    }
    return {
      ...rec,
      collated_queue: buildCollatedDissectionQueue(st.block_statuses),
    };
  }

  if (act === "prefs.update") {
    if ("scratchpad" in p && p.scratchpad !== null) {
      st.sidebar_prefs.scratchpad = String(p.scratchpad).slice(0, 20000);
    }
    if ("pinned_protocols" in p && Array.isArray(p.pinned_protocols)) {
      st.sidebar_prefs.pinned_protocols = p.pinned_protocols.map((x) => String(x).trim()).filter(Boolean);
      st.sidebar_prefs.pins_customized = true;
    }
    return st.sidebar_prefs;
  }

  if (act === "protocol.save") {
    const slug = slugifyProtocol(op.slug || p.slug || p.title);
    const content = String(p.content || "");
    const parsed = parseProtocolLite(slug, content);
    st.protocols[slug] = parsed;
    return parsed;
  }

  if (act === "protocol.delete") {
    const slug = String(op.slug || "").trim();
    delete st.protocols[slug];
    for (const r of st.runs) {
      if (r.protocol_slug === slug && r.status === "active") r.status = "cancelled";
    }
    for (const t of st.tasks) {
      if (t.protocol_slug === slug) t.protocol_slug = "";
    }
    return { ok: true };
  }

  if (act === "run.create") {
    const slug = String(p.protocol_slug || "").trim();
    const prot = st.protocols[slug];
    if (!prot) throw new Error(`Unknown protocol: ${slug}`);
    const id = op.assigned_id || nextIdFn();
    op.assigned_id = id;
    const run = {
      id,
      protocol_slug: slug,
      protocol_title: prot.title,
      experiment_id: p.experiment_id ? Number(p.experiment_id) : null,
      task_id: p.task_id ? Number(p.task_id) : null,
      project_slug: p.project_slug || null,
      batch_id: String(p.batch_id || "").trim(),
      sample_count: Math.max(1, Number(p.sample_count) || 8),
      overage_pct: p.overage_pct !== undefined && p.overage_pct !== null ? Number(p.overage_pct) : (prot.default_overage_pct || 10),
      checked_steps: [],
      deviation_notes: "",
      status: "active",
      started_at: nowIso,
      completed_at: "",
    };
    st.runs.unshift(run);
    return run;
  }

  if (act === "run.update") {
    const r = st.runs.find((x) => Number(x.id) === Number(op.id));
    if (!r) return null;
    if (p.sample_count !== undefined) r.sample_count = Math.max(1, Number(p.sample_count));
    if (p.overage_pct !== undefined) r.overage_pct = Math.max(0, Number(p.overage_pct));
    if (Array.isArray(p.checked_steps)) r.checked_steps = p.checked_steps.map(String);
    if (p.deviation_notes !== undefined) r.deviation_notes = String(p.deviation_notes);
    if (p.batch_id !== undefined) r.batch_id = String(p.batch_id).trim();
    if (p.status) {
      r.status = String(p.status);
      if (r.status === "completed") {
        r.completed_at = nowIso;
        if (r.task_id) {
          const linked = st.tasks.find((t) => Number(t.id) === Number(r.task_id));
          if (linked && linked.status !== "done") {
            linked.status = "done";
            linked.completed_at = nowIso;
          }
        }
      }
    }
    return r;
  }

  if (act === "rnaseq.create") {
    const id = op.assigned_id || nextIdFn();
    op.assigned_id = id;
    const lib = {
      id,
      project_slug: String(p.project_slug || "").trim(),
      sample_id: String(p.sample_id || "").trim(),
      block_id: String(p.block_id || "").trim(),
      lib_type: String(p.lib_type || "LCM").toUpperCase(),
      cohort: String(p.cohort || "").trim(),
      compartment: String(p.compartment || "").trim().toUpperCase(),
      prep_date: String(p.prep_date || "").trim(),
      batch_no: String(p.batch_no || "").trim(),
      ts4200_pct: p.ts4200_pct != null && p.ts4200_pct !== "" ? Number(p.ts4200_pct) : null,
      fragment_bp: p.fragment_bp != null && p.fragment_bp !== "" ? Number(p.fragment_bp) : null,
      qpcr_nm: p.qpcr_nm != null && p.qpcr_nm !== "" ? Number(p.qpcr_nm) : null,
      pooling_date: String(p.pooling_date || "").trim(),
      sequenced_reads: p.sequenced_reads != null && p.sequenced_reads !== "" ? Number(p.sequenced_reads) : null,
      mapped_reads: p.mapped_reads != null && p.mapped_reads !== "" ? Number(p.mapped_reads) : null,
      transcripts_detected: p.transcripts_detected != null && p.transcripts_detected !== "" ? Number(p.transcripts_detected) : null,
      status: String(p.status || "prepped").toLowerCase(),
      in_analysis: Boolean(p.in_analysis),
      notes: String(p.notes || "").trim(),
    };
    st.rnaseq_libraries.unshift(lib);
    return lib;
  }

  if (act === "rnaseq.update") {
    const lib = st.rnaseq_libraries.find((x) => Number(x.id) === Number(op.id));
    if (!lib) return null;
    Object.assign(lib, p);
    return lib;
  }

  if (act === "rnaseq.delete") {
    st.rnaseq_libraries = st.rnaseq_libraries.filter((x) => Number(x.id) !== Number(op.id));
    return { ok: true };
  }

  return null;
}

export class FocalLiteStore {
  constructor(ctx, env) {
    this.ctx = ctx;
    this.env = env;
    this.sql = ctx.storage.sql;
    this.sql.exec(`
      CREATE TABLE IF NOT EXISTS kv (
        k TEXT PRIMARY KEY,
        v TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS sessions (
        token_hash TEXT PRIMARY KEY,
        username TEXT NOT NULL,
        expires_at TEXT NOT NULL
      );
      CREATE TABLE IF NOT EXISTS pending_ops (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT NOT NULL,
        op_json TEXT NOT NULL,
        created_at TEXT NOT NULL
      );
    `);
  }

  getKv(key, fallback = null) {
    const rows = this.sql.exec("SELECT v FROM kv WHERE k = ?", key).toArray();
    if (!rows.length) return fallback;
    try {
      return JSON.parse(rows[0].v);
    } catch (_) {
      return fallback;
    }
  }

  setKv(key, val) {
    this.sql.exec(
      "INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
      key,
      JSON.stringify(val)
    );
  }

  nextTempId() {
    const cur = Number(this.getKv("next_temp_id", 900000)) + 1;
    this.setKv("next_temp_id", cur);
    return cur;
  }

  getAuthUsers() {
    return this.getKv("auth_users", []);
  }

  getUserState(username) {
    return this.getKv(`state:${username}`, emptyUserState());
  }

  saveUserState(username, st) {
    this.setKv(`state:${username}`, st);
  }

  recordAndApplyOp(username, opSpec) {
    const st = this.getUserState(username);
    const op = { ...opSpec, ts: new Date().toISOString().slice(0, 19) };
    const result = applyMutationOp(st, op, () => this.nextTempId());
    this.saveUserState(username, st);
    this.sql.exec(
      "INSERT INTO pending_ops (username, op_json, created_at) VALUES (?, ?, ?)",
      username,
      JSON.stringify(op),
      op.ts
    );
    return result;
  }

  resolveUser(request, urlObj) {
    const cookies = parseCookies(request.headers.get("Cookie") || "");
    let rawTok = cookies[SESSION_COOKIE] || "";
    if (!rawTok) {
      const ah = request.headers.get("Authorization") || "";
      if (ah.toLowerCase().startsWith("bearer ")) rawTok = ah.slice(7).trim();
    }
    const users = this.getAuthUsers();
    if (rawTok) {
      const th = hashSessionToken(rawTok);
      const nowIso = new Date().toISOString();
      const rows = this.sql
        .exec("SELECT username FROM sessions WHERE token_hash = ? AND expires_at >= ?", th, nowIso)
        .toArray();
      if (rows.length) {
        const u = users.find((x) => x.username === rows[0].username);
        if (u) return u;
      }
    }
    if (urlObj.pathname.endsWith(".ics")) {
      const icsTok = (urlObj.searchParams.get("token") || "").trim();
      if (icsTok) {
        const u = users.find((x) => x.ics_token === icsTok);
        if (u) return u;
      }
    }
    return null;
  }

  async fetch(request) {
    const url = new URL(request.url);
    const path = url.pathname;
    const method = request.method.toUpperCase();

    // --- 1. Lab Server Outbound Sync Endpoints ---
    if (path.startsWith("/api/_sync/")) {
      if (!verifyBearerSecret(request.headers.get("Authorization") || "", this.env.FOCAL_SYNC_KEY)) {
        return jsonResp({ detail: "Forbidden" }, 403);
      }
      if (path === "/api/_sync/pull" && method === "GET") {
        const ops = this.sql
          .exec("SELECT id, username, op_json, created_at FROM pending_ops ORDER BY id ASC LIMIT 200")
          .toArray()
          .map((r) => ({ id: r.id, username: r.username, op: JSON.parse(r.op_json), created_at: r.created_at }));
        const hashes = this.getKv("snapshot_hashes", {});
        const authHash = this.getKv("auth_hash", "");
        return jsonResp({ ops, snapshot_hashes: hashes, auth_hash: authHash });
      }
      if (path === "/api/_sync/push" && method === "POST") {
        const body = await request.json();
        if (body.acked_op_id != null) {
          this.sql.exec("DELETE FROM pending_ops WHERE id <= ?", Number(body.acked_op_id));
        }
        if (Array.isArray(body.auth_users)) {
          this.setKv("auth_users", body.auth_users);
          if (body.auth_hash) this.setKv("auth_hash", body.auth_hash);
        }
        if (body.snapshots && typeof body.snapshots === "object") {
          const hashes = this.getKv("snapshot_hashes", {});
          for (const [uname, bundle] of Object.entries(body.snapshots)) {
            const baseState = { ...emptyUserState(), ...(bundle.data || {}) };
            // Re-apply any brand-new cloud ops that arrived after acked_op_id
            const tailOps = this.sql
              .exec("SELECT op_json FROM pending_ops WHERE username = ? ORDER BY id ASC", uname)
              .toArray();
            for (const row of tailOps) {
              try {
                applyMutationOp(baseState, JSON.parse(row.op_json), () => this.nextTempId());
              } catch (_) {}
            }
            this.saveUserState(uname, baseState);
            if (bundle.hash) hashes[uname] = bundle.hash;
          }
          this.setKv("snapshot_hashes", hashes);
        }
        return jsonResp({ ok: true });
      }
      return jsonResp({ detail: "Not found" }, 404);
    }

    // --- 2. Public Auth Endpoints ---
    if (path === "/api/auth/status" && method === "GET") {
      const user = this.resolveUser(request, url);
      if (!user) {
        return jsonResp({
          authenticated: false,
          setup_required: false,
          cloud_lite: true,
          app_version: APP_VERSION,
          shell_version: SHELL_VERSION,
        });
      }
      return jsonResp({
        authenticated: true,
        setup_required: false,
        cloud_lite: true,
        app_version: APP_VERSION,
        shell_version: SHELL_VERSION,
        user: {
          username: user.username,
          display_name: user.display_name,
          is_admin: Boolean(user.is_admin),
          projects_dir: "",
          ics_token: user.ics_token,
        },
      });
    }

    if (path === "/api/auth/login" && method === "POST") {
      const body = await request.json();
      const uname = String(body.username || "").trim().toLowerCase();
      const pw = String(body.password || "");
      const users = this.getAuthUsers();
      if (!users.length) {
        return jsonResp({ detail: "Initial sync from Lab Server pending — wait ~15 seconds and retry." }, 503);
      }
      const hit = users.find((u) => u.username === uname);
      if (!hit || !verifyScryptPassword(pw, hit.password_hash)) {
        return jsonResp({ detail: "Invalid username or password" }, 401);
      }
      const rawTok = randomBytes(32).toString("base64url");
      const tokHash = hashSessionToken(rawTok);
      const now = new Date();
      const exp = new Date(now.getTime() + 30 * 86400 * 1000).toISOString();
      this.sql.exec("DELETE FROM sessions WHERE expires_at < ?", now.toISOString());
      this.sql.exec("INSERT INTO sessions (token_hash, username, expires_at) VALUES (?, ?, ?)", tokHash, hit.username, exp);
      const cookie = `${SESSION_COOKIE}=${encodeURIComponent(rawTok)}; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=2592000`;
      return jsonResp(
        {
          authenticated: true,
          cloud_lite: true,
          user: {
            username: hit.username,
            display_name: hit.display_name,
            is_admin: Boolean(hit.is_admin),
            projects_dir: "",
            ics_token: hit.ics_token,
          },
        },
        200,
        { "Set-Cookie": cookie }
      );
    }

    if (path === "/api/auth/logout" && method === "POST") {
      const cookies = parseCookies(request.headers.get("Cookie") || "");
      const rawTok = cookies[SESSION_COOKIE] || "";
      if (rawTok) {
        this.sql.exec("DELETE FROM sessions WHERE token_hash = ?", hashSessionToken(rawTok));
      }
      return jsonResp({ ok: true }, 200, {
        "Set-Cookie": `${SESSION_COOKIE}=; HttpOnly; Secure; SameSite=Lax; Path=/; Max-Age=0`,
      });
    }

    if (path === "/api/auth/setup") {
      return jsonResp({ detail: "Accounts are managed on your campus Focal server." }, 403);
    }

    // --- 3. Authenticated API Routes ---
    const user = this.resolveUser(request, url);
    if (!user) {
      return jsonResp({ detail: "Sign in required" }, 401);
    }
    const uname = user.username;
    const st = this.getUserState(uname);
    const refToday = todayIsoInTz(st.tz);

    try {
      if (path === "/api/system/update-status" && method === "GET") {
        return jsonResp({
          app_version: APP_VERSION,
          shell_version: SHELL_VERSION,
          git_enabled: false,
          update_available: false,
          cloud_lite: true,
        });
      }

      // Hard Air-Gap for Projects on Cloud Lite
      if (path === "/api/projects" && method === "GET") {
        return jsonResp([]);
      }
      if (path.startsWith("/api/projects")) {
        return jsonResp({ detail: "Projects are restricted to school VPN / campus network." }, 403);
      }

      // Briefing
      if (path === "/api/briefing" && method === "GET") {
        const decTasks = decorateTasks(st.tasks, st.experiments, refToday);
        const todayTasks = filterTasksByScope(decTasks, "today", refToday);
        const nowMin = nowMinutesInTz(st.tz);
        const todayEvents = (st.events || []).filter(
          (ev) => ev.start_date <= refToday && ev.end_date >= refToday && !isEventOverInTz(ev, refToday, nowMin)
        );
        const dq = buildCollatedDissectionQueue(st.block_statuses);
        const rnaView = buildRnaseqView(st.rnaseq_libraries, new URL("https://x/api/rnaseq"));
        const activeRuns = (st.runs || []).filter((r) => r.status === "active");
        return jsonResp({
          date: refToday,
          cloud_lite: true,
          projects_locked: true,
          today_tasks: todayTasks,
          today_events: todayEvents,
          rolled_over_count: todayTasks.filter((t) => t.rolled_over).length,
          blockers: [],
          dissection_queue: dq,
          rnaseq_counts: rnaView.counts,
          lcm_counts: { queued: 0, redo: 0, need: 0, have: 0 },
          lcm_priority: [],
          active_runs: activeRuns,
          sidebar_prefs: st.sidebar_prefs,
        });
      }

      // Tasks
      if (path === "/api/tasks" && method === "GET") {
        const scope = url.searchParams.get("scope") || "week";
        const dec = decorateTasks(st.tasks, st.experiments, refToday);
        return jsonResp(filterTasksByScope(dec, scope, refToday));
      }
      if (path === "/api/tasks" && method === "POST") {
        const body = await request.json();
        const created = this.recordAndApplyOp(uname, { action: "task.create", payload: body });
        const [dec] = decorateTasks([created], st.experiments, refToday);
        return jsonResp(dec);
      }
      const mTask = path.match(/^\/api\/tasks\/(\d+)$/);
      if (mTask) {
        const tid = Number(mTask[1]);
        if (method === "PATCH") {
          const body = await request.json();
          const updated = this.recordAndApplyOp(uname, { action: "task.update", id: tid, payload: body });
          if (!updated) return jsonResp({ detail: "Task not found" }, 404);
          const [dec] = decorateTasks([updated], st.experiments, refToday);
          return jsonResp(dec);
        }
        if (method === "DELETE") {
          return jsonResp(this.recordAndApplyOp(uname, { action: "task.delete", id: tid }));
        }
      }
      const mTaskIcs = path.match(/^\/api\/tasks\/(\d+)\/calendar\.ics$/);
      if (mTaskIcs && method === "GET") {
        const tid = Number(mTaskIcs[1]);
        const hit = st.tasks.find((t) => Number(t.id) === tid);
        if (!hit) return jsonResp({ detail: "Task not found" }, 404);
        return textResp(buildIcs(decorateTasks([hit], st.experiments, refToday), `Focal: ${hit.title}`), "text/calendar; charset=utf-8");
      }

      // Events (Blocked Calendar Dates)
      if (path === "/api/events" && method === "GET") {
        const sorted = (st.events || []).slice().sort((a, b) => a.start_date.localeCompare(b.start_date));
        return jsonResp(sorted);
      }
      if (path === "/api/events" && method === "POST") {
        const body = await request.json();
        return jsonResp(this.recordAndApplyOp(uname, { action: "event.create", payload: body }));
      }
      const mEv = path.match(/^\/api\/events\/(\d+)$/);
      if (mEv) {
        const eid = Number(mEv[1]);
        if (method === "PATCH") {
          const body = await request.json();
          const updated = this.recordAndApplyOp(uname, { action: "event.update", id: eid, payload: body });
          return updated ? jsonResp(updated) : jsonResp({ detail: "Event not found" }, 404);
        }
        if (method === "DELETE") {
          return jsonResp(this.recordAndApplyOp(uname, { action: "event.delete", id: eid }));
        }
      }

      // Full Calendar ICS
      if (path === "/api/calendar.ics" && method === "GET") {
        const dec = decorateTasks(st.tasks, st.experiments, refToday);
        return textResp(buildIcs(dec, `Focal (${user.display_name})`, st.events), "text/calendar; charset=utf-8");
      }

      // Templates
      if (path === "/api/templates" && method === "GET") {
        return jsonResp(st.templates || []);
      }
      if (path === "/api/templates" && method === "POST") {
        const body = await request.json();
        return jsonResp(this.recordAndApplyOp(uname, { action: "template.save", payload: body }));
      }
      const mTpl = path.match(/^\/api\/templates\/(\d+)$/);
      if (mTpl) {
        const tid = Number(mTpl[1]);
        if (method === "PUT") {
          const body = await request.json();
          return jsonResp(this.recordAndApplyOp(uname, { action: "template.save", id: tid, payload: body }));
        }
        if (method === "DELETE") {
          return jsonResp(this.recordAndApplyOp(uname, { action: "template.delete", id: tid }));
        }
      }

      // Experiments
      if (path === "/api/experiments" && method === "GET") {
        const incComp = url.searchParams.get("include_completed") === "true";
        const exps = (st.experiments || [])
          .filter((e) => incComp || e.status !== "completed")
          .map((e) => ({
            ...e,
            tasks: (st.tasks || [])
              .filter((t) => Number(t.experiment_id) === Number(e.id))
              .sort((a, b) => a.scheduled_date.localeCompare(b.scheduled_date) || Number(a.id) - Number(b.id)),
          }));
        return jsonResp(exps);
      }
      if (path === "/api/experiments" && method === "POST") {
        const body = await request.json();
        return jsonResp(this.recordAndApplyOp(uname, { action: "experiment.create", payload: body }));
      }
      const mExpShift = path.match(/^\/api\/experiments\/(\d+)\/shift$/);
      if (mExpShift && method === "POST") {
        const body = await request.json();
        return jsonResp(this.recordAndApplyOp(uname, { action: "experiment.shift", id: Number(mExpShift[1]), payload: body }));
      }
      const mExpIcs = path.match(/^\/api\/experiments\/(\d+)\/calendar\.ics$/);
      if (mExpIcs && method === "GET") {
        const eid = Number(mExpIcs[1]);
        const exp = (st.experiments || []).find((e) => Number(e.id) === eid);
        if (!exp) return jsonResp({ detail: "Experiment not found" }, 404);
        const etasks = (st.tasks || []).filter((t) => Number(t.experiment_id) === eid);
        return textResp(buildIcs(etasks, `Focal: ${exp.title}`), "text/calendar; charset=utf-8");
      }
      const mExp = path.match(/^\/api\/experiments\/(\d+)$/);
      if (mExp) {
        const eid = Number(mExp[1]);
        if (method === "PATCH") {
          const body = await request.json();
          return jsonResp(this.recordAndApplyOp(uname, { action: "experiment.update", id: eid, payload: body }));
        }
        if (method === "DELETE") {
          return jsonResp(this.recordAndApplyOp(uname, { action: "experiment.delete", id: eid }));
        }
      }

      // Dissection Queue Block Updates (Priority / Clear / Queue edits)
      if (path === "/api/rnaseq/blocks" && method === "PUT") {
        const body = await request.json();
        return jsonResp(this.recordAndApplyOp(uname, { action: "block.upsert", payload: body }));
      }

      // RNA-Seq Library Tracker
      if (path === "/api/rnaseq" && method === "GET") {
        return jsonResp(buildRnaseqView(st.rnaseq_libraries, url));
      }
      if (path === "/api/rnaseq/libraries" && method === "POST") {
        const body = await request.json();
        return jsonResp(this.recordAndApplyOp(uname, { action: "rnaseq.create", payload: body }));
      }
      const mLib = path.match(/^\/api\/rnaseq\/libraries\/(\d+)$/);
      if (mLib) {
        const lid = Number(mLib[1]);
        if (method === "PATCH") {
          const body = await request.json();
          return jsonResp(this.recordAndApplyOp(uname, { action: "rnaseq.update", id: lid, payload: body }));
        }
        if (method === "DELETE") {
          return jsonResp(this.recordAndApplyOp(uname, { action: "rnaseq.delete", id: lid }));
        }
      }

      // Sidebar Lab Memo & Prefs
      if (path === "/api/sidebar-prefs" && method === "GET") {
        return jsonResp(st.sidebar_prefs);
      }
      if (path === "/api/sidebar-prefs" && method === "PUT") {
        const body = await request.json();
        return jsonResp(this.recordAndApplyOp(uname, { action: "prefs.update", payload: body }));
      }

      // Protocols & Bench Runs
      if (path === "/api/protocols" && method === "GET") {
        const list = Object.values(st.protocols || {})
          .map(({ html, steps, tables, raw, ...summary }) => summary)
          .sort((a, b) => String(a.category || "").localeCompare(String(b.category || "")) || String(a.title || "").localeCompare(String(b.title || "")));
        return jsonResp(list);
      }
      if (path === "/api/protocols" && method === "POST") {
        const body = await request.json();
        return jsonResp(this.recordAndApplyOp(uname, { action: "protocol.save", payload: body }));
      }
      const mProtRaw = path.match(/^\/api\/protocols\/([^/]+)\/raw$/);
      if (mProtRaw && method === "GET") {
        const slug = decodeURIComponent(mProtRaw[1]);
        const hit = (st.protocols || {})[slug];
        if (!hit) return jsonResp({ detail: "Protocol not found" }, 404);
        const ct = hit.format === "html" ? "text/html; charset=utf-8" : "text/plain; charset=utf-8";
        return textResp(hit.raw ?? hit.html ?? "", ct);
      }
      const mProt = path.match(/^\/api\/protocols\/([^/]+)$/);
      if (mProt) {
        const slug = decodeURIComponent(mProt[1]);
        if (method === "GET") {
          const hit = (st.protocols || {})[slug];
          return hit ? jsonResp(hit) : jsonResp({ detail: "Protocol not found" }, 404);
        }
        if (method === "PUT") {
          const body = await request.json();
          return jsonResp(this.recordAndApplyOp(uname, { action: "protocol.save", slug, payload: body }));
        }
        if (method === "DELETE") {
          return jsonResp(this.recordAndApplyOp(uname, { action: "protocol.delete", slug }));
        }
      }

      if (path === "/api/runs" && method === "GET") {
        const pSlug = url.searchParams.get("protocol_slug") || "";
        const actOnly = url.searchParams.get("active_only") === "true";
        const rows = (st.runs || []).filter((r) => (!pSlug || r.protocol_slug === pSlug) && (!actOnly || r.status === "active"));
        return jsonResp(rows);
      }
      if (path === "/api/runs" && method === "POST") {
        const body = await request.json();
        return jsonResp(this.recordAndApplyOp(uname, { action: "run.create", payload: body }));
      }
      const mRun = path.match(/^\/api\/runs\/(\d+)$/);
      if (mRun) {
        const rid = Number(mRun[1]);
        if (method === "GET") {
          const hit = (st.runs || []).find((r) => Number(r.id) === rid);
          return hit ? jsonResp(hit) : jsonResp({ detail: "Run not found" }, 404);
        }
        if (method === "PATCH") {
          const body = await request.json();
          const updated = this.recordAndApplyOp(uname, { action: "run.update", id: rid, payload: body });
          return updated ? jsonResp(updated) : jsonResp({ detail: "Run not found" }, 404);
        }
      }

      return jsonResp({ detail: `Unavailable in Off-VPN Cloud Lite mode (${path})` }, 403);
    } catch (err) {
      return jsonResp({ detail: err.message || String(err) }, 400);
    }
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const path = url.pathname;

    // Serve bundled Focal static UI assets directly at the edge
    if (!path.startsWith("/api/")) {
      const key = path === "/" ? "/static/index.html" : path;
      const asset = ASSETS[key];
      if (asset) {
        if (asset.b64) {
          const bytes = Uint8Array.from(atob(asset.body), (c) => c.charCodeAt(0));
          return new Response(bytes, {
            status: 200,
            headers: { "Content-Type": asset.type, "Cache-Control": "public, max-age=300" },
          });
        }
        return textResp(asset.body, asset.type);
      }
      return textResp("Not Found", "text/plain; charset=utf-8", 404);
    }

    // Route all API & Sync requests through the strongly-consistent singleton Durable Object
    const id = env.FOCAL_STORE.idFromName("focal-primary");
    const stub = env.FOCAL_STORE.get(id);
    return stub.fetch(request);
  },
};
