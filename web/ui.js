// Shared UI helpers for both voice backends. Server data only ever goes in via textContent.
export const $ = (id) => document.getElementById(id);

const el = (tag, cls, text) => {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text != null) n.textContent = text;
  return n;
};

export function percentile(xs, p) {
  if (!xs.length) return null;
  const s = [...xs].sort((a, b) => a - b);
  const k = (s.length - 1) * p / 100;
  const lo = Math.floor(k), hi = Math.ceil(k);
  return s[lo] + (s[hi] - s[lo]) * (k - lo);
}

export const fmt = (ms) => (ms == null ? "—" : `${Math.round(ms)}`);

const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August",
                "September", "October", "November", "December"];
export function fmtPeriod(start, end) {
  const [y1, m1] = (start || "").split("-").map(Number);
  const [y2, m2] = (end || start || "").split("-").map(Number);
  if (!y1 || !m1) return start || "";
  if (y1 === y2 && m1 === m2) return `${MONTHS[m1 - 1]} ${y1}`;
  return `${MONTHS[m1 - 1].slice(0, 3)}–${MONTHS[m2 - 1].slice(0, 3)} ${y2}`;
}
const REGIME = { gst: "GST monthly", uk_vat: "UK VAT quarterly" };

// ---- call state ---------------------------------------------------------------------
const STATES = {
  idle: ["Ready", "Start the call when the client is on the line."],
  connecting: ["Connecting", "Opening the voice session."],
  listening: ["Listening", "The client can speak now. The mic is open."],
  thinking: ["Thinking", "Checking the checklist and the ledger."],
  speaking: ["Agent speaking", "The mic is muted so the agent never hears itself."],
  error: ["Something went wrong", "See the message below."],
};

export function setStatus(text) {
  const raw = String(text || "idle");
  const key = raw.startsWith("error") ? "error" : (STATES[raw] ? raw : "live");
  const [title, sub] = STATES[key] ?? [raw.charAt(0).toUpperCase() + raw.slice(1), ""];
  document.body.dataset.call = key === "live" ? raw.replace(/\W+/g, "-") : key;
  $("state-text").textContent = title;
  $("state-sub").textContent = key === "error" ? raw.replace(/^error:?\s*/, "") || sub : sub;
  $("mini-state-text").textContent = title;
  $("status").textContent = title;
}

// kind: "busy" (model overloaded or rate-limited: retry later) or "error" (the turn failed)
const ALERT_TITLE = { busy: "Assistant busy", error: "No reply this turn" };
export function notify(text, kind = "error", detail = "") {
  const box = $("alert");
  box.hidden = !text;
  if (!text) { box.replaceChildren(); return; }
  box.dataset.kind = kind;
  const body = el("span", "alert-body");
  body.append(el("strong", "alert-title", ALERT_TITLE[kind] ?? "Notice"), el("span", "alert-text", text));
  if (detail) body.append(el("span", "alert-detail", detail));
  box.replaceChildren(el("span", "alert-icon"), body);
}

const STAGES = ["stt_finalize_ms", "brain_ms", "tts_first_audio_ms"];
const round1 = (v) => (v == null || Number.isNaN(v) ? null : Math.round(v * 10) / 10);
const stat = (xs, p) => (xs.length ? Math.round(percentile(xs, p) * 10) / 10 : null);

// One record per turn. `total_ms` is the client's last speech to the agent's first audio out;
// the stage fields say where that time went. Nothing here is estimated: a stage with no
// measurement stays null and is reported as null, never as zero.
export class Latency {
  constructor() { this.records = []; }
  add(ms, stages = {}) {
    const rec = { turn: this.records.length + 1, total_ms: round1(ms) };
    for (const k of STAGES) rec[k] = round1(stages[k]);
    for (const [k, v] of Object.entries(stages)) {
      if (!STAGES.includes(k) && k !== "total_ms") rec[k] = typeof v === "number" ? round1(v) : v;
    }
    this.records.push(rec);
    const totals = this.records.map((r) => r.total_ms).filter((v) => v != null);
    $("latency-chip").textContent = `turn ${fmt(ms)} ms`;
    $("latency-stats").textContent =
      `p50 ${fmt(stat(totals, 50))} · p95 ${fmt(stat(totals, 95))} · n ${totals.length}`;
    return rec;
  }
  summary() {
    const out = {};
    for (const k of ["total_ms", ...STAGES]) {
      const xs = this.records.map((r) => r[k]).filter((v) => typeof v === "number");
      out[k] = { n: xs.length, p50: stat(xs, 50), p95: stat(xs, 95), min: xs.length ? Math.min(...xs) : null, max: xs.length ? Math.max(...xs) : null };
    }
    return out;
  }
  toJSON(meta = {}) {
    return { meta, turns: this.records, summary: this.summary() };
  }
}

// Save any object as a JSON file in the browser. Used by the per-call export.
export function downloadJSON(obj, filename) {
  const blob = new Blob([JSON.stringify(obj, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = filename;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}

// ---- transcript ---------------------------------------------------------------------
// No inner scroll box: the latest lines stay whole and older ones fold behind "Show N earlier lines".
const KEEP = () => (matchMedia("(max-width: 759px)").matches ? 4 : 6);
function foldOlder() {
  const box = $("captions");
  const msgs = [...box.querySelectorAll(".msg")];
  const hidden = Math.max(0, msgs.length - KEEP());
  msgs.forEach((m, i) => m.classList.toggle("older", i < hidden));
  const btn = $("earlier");
  btn.hidden = hidden === 0;
  btn.setAttribute("aria-expanded", String(box.classList.contains("show-all")));
  btn.textContent = box.classList.contains("show-all")
    ? "Hide earlier lines" : `Show ${hidden} earlier line${hidden === 1 ? "" : "s"}`;
}
$("earlier")?.addEventListener("click", () => { $("captions").classList.toggle("show-all"); foldOlder(); });
let readbackNext = false;   // the agent line that follows a fresh proposal is its read-back

export function caption(role, text, append = false) {
  const box = $("captions");
  box.querySelector(".transcript-empty")?.remove();
  const last = box.lastElementChild;
  if (append && last && last.dataset.role === role) {
    last.querySelector(".text").textContent += text;
  } else {
    const row = el("div", `msg ${role}`);
    row.dataset.role = role;
    if (role === "agent" && readbackNext) { row.classList.add("readback"); readbackNext = false; }
    row.append(el("span", "who", role === "user" ? "Client" : "Agent"), el("span", "text", text));
    box.append(row);
  }
  foldOlder();
}

// ---- audit timeline -----------------------------------------------------------------
export function timeline(what, status = "", ms = null, hash = "", kind = "") {
  const li = el("li", "ev");
  if (kind) li.dataset.kind = kind;
  li.append(el("span", "ev-what", what),
            el("time", "ev-time", new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })));
  const st = el("span", "ev-status", [status, ms == null ? "" : `${fmt(ms)} ms`].filter(Boolean).join(" · "));
  if (hash) {
    const code = el("code", "", hash.slice(0, 8));
    code.title = hash;
    st.append(code);
  }
  if (st.textContent) li.append(st);
  $("timeline-body").prepend(li);
  $("audit-count").textContent = String($("timeline-body").children.length);
}

// ---- checklist ----------------------------------------------------------------------
const LABELS = {
  missing: "Missing",
  promised_pending: "Promised",
  received_pending_review: "Received · review",
  client_says_none_pending_review: "None this period · review",
  client_no_update_pending_review: "No update yet",
  accepted: "Accepted",
  rejected: "Rejected",
};
const IN = new Set(["received_pending_review", "client_says_none_pending_review", "accepted"]);
// A promise is still outstanding: it shows its date and never counts as received.
function pillText(it) {
  const base = LABELS[it.status] ?? it.status.replaceAll("_", " ");
  if (it.status !== "promised_pending" || !it.promised_for) return base;
  const d = new Date(`${it.promised_for}T12:00:00`);
  return `${base} · ${d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" })}`;
}
const tags = new Map();     // item_id -> {tag, hash}: what this session did to each row
let lastItems = [];
let flashItem = null;
let flashKind = "";

export function renderChecklist(items) {
  lastItems = items;
  const body = $("checklist-body");
  const bar = $("progress-bar");
  body.replaceChildren();
  bar.replaceChildren();
  for (const it of items) {
    const t = tags.get(it.item_id);
    const li = el("li", "item");
    li.dataset.status = it.status;
    if (t?.tag === "proposed") li.dataset.tag = "proposed";
    if (flashItem === it.item_id) li.dataset.flash = flashKind;
    li.append(el("span", "glyph"), el("span", "item-label", it.label),
              el("span", "pill", pillText(it)));
    if (t) {
      const sub = el("span", "item-sub");
      if (t.tag === "proposed") sub.append(el("span", "tag-proposed", "Proposed"), "Waiting for the client's yes");
      if (t.tag === "recorded") {
        sub.append("Recorded on this call");
        const code = el("code", "", t.hash.slice(0, 8));
        code.title = t.hash;
        sub.append(code);
      }
      if (t.tag === "undone") sub.append("Undone on this call");
      li.append(sub);
    }
    body.append(li);
    const seg = el("span");
    seg.dataset.status = it.status;
    if (t?.tag === "proposed") seg.dataset.tag = "proposed";
    bar.append(seg);
  }
  flashItem = null;
  // One wording for the counts, used in both the masthead and the Documents card.
  const got = items.filter((i) => IN.has(i.status)).length;
  const out = items.length - got;
  const outText = out === 0 ? "nothing outstanding" : `${out} outstanding`;
  const p = $("progress-text");
  p.replaceChildren(el("strong", "", `Received ${got} of ${items.length}`), el("span", "sep", "·"),
                    el("span", out ? "out" : "out none", outText));
  const s = $("summary");
  s.replaceChildren();
  if (!items.length) return;
  s.append(el("b", "", `Received ${got} of ${items.length} · ${outText}.`),
           out === 0 ? " The accountant reviews each document next."
                     : " The agent asks, proposes, and records only after the client says yes.");
}

export async function refreshState(sessionId) {
  if (!sessionId) return;
  const r = await fetch(`/api/sessions/${sessionId}/state`);
  if (!r.ok) return;
  const s = await r.json();
  $("notice").textContent = s.notice;
  renderChecklist(s.checklist);
}

// ---- confirm bar ----------------------------------------------------------------------
let barTimer = null;
const OUTCOME = {
  EXECUTED: ["Recorded", "Recorded, pending the accountant's review. Say \"undo\" to reverse it."],
  CANCELLED: ["Cancelled", "Nothing was recorded."],
  EXPIRED: ["Expired", "No yes in time, so nothing was recorded."],
  UNDONE: ["Undone", "The item is back to where it was."],
};

// One line per kind, so the default can stay neutral: an unknown kind must never
// announce a receipt it cannot back.
const EXECUTED_HINT = {
  record_receipt: "Marked received, pending the accountant's review. Say \"undo\" to reverse it.",
  record_promise: "Noted as a promise. Nothing has arrived yet. Say \"undo\" to reverse it.",
  record_client_no_update: "Noted that there is no update yet. It is still outstanding. Say \"undo\" to reverse it.",
  record_client_says_none: "Noted as not applying this period, pending the accountant's review. Say \"undo\" to reverse it.",
};

// Screen readers hear the proposal and its outcome, not only the call state.
function announce(text) { const a = $("announce"); if (a) a.textContent = text; }

export function showPending(action) {
  const bar = $("pending");
  clearTimeout(barTimer);
  if (action.status === "PROPOSED") {
    bar.dataset.variant = "proposed";
    bar.dataset.outcome = "proposed";
    bar.dataset.actionId = action.id;
    $("confirm-kicker").textContent = "Waiting for the client's yes";
    $("pending-readback").textContent = action.readback;
    const hint = $("confirm-hint");
    hint.replaceChildren("The client says ", el("b", "", "haan"), " to record or ", el("b", "", "nahi"),
                         " to cancel. Nothing is recorded until then.");
    $("confirm-hash").hidden = true;
    document.body.dataset.pending = "1";
    bar.hidden = false;
    announce(`Proposed, waiting for the client's yes: ${action.readback}`);
    return;
  }
  delete document.body.dataset.pending;
  const [kicker, hint] = (action.status === "EXECUTED" && EXECUTED_HINT[action.kind])
    ? [OUTCOME.EXECUTED[0], EXECUTED_HINT[action.kind]]
    : OUTCOME[action.status] ?? [action.status, ""];
  bar.dataset.variant = action.status === "EXECUTED" ? "executed" : "closed";
  bar.dataset.actionId = action.id;
  $("confirm-kicker").textContent = kicker;
  $("pending-readback").textContent = action.summary || action.readback;
  $("confirm-hint").textContent = hint;
  const h = $("confirm-hash");
  bar.dataset.outcome = action.status.toLowerCase();
  // executed and undone both change the checklist, so both show their audit hash
  h.hidden = !(["EXECUTED", "UNDONE"].includes(action.status) && action.hash);
  if (!h.hidden) { h.textContent = `sha256 ${action.hash.slice(0, 12)}…`; h.title = action.hash; }
  bar.hidden = false;
  announce(`${kicker}: ${action.summary || action.readback}. ${hint}`);
  barTimer = setTimeout(() => { if (bar.dataset.actionId === action.id) bar.hidden = true; }, 9000);
}

function tagAction(a) {
  if (a.status === "PROPOSED") { tags.set(a.item_id, { tag: "proposed" }); readbackNext = true; }
  else if (a.status === "EXECUTED") { tags.set(a.item_id, { tag: "recorded", hash: a.hash || "" }); flashItem = a.item_id; flashKind = "executed"; }
  else if (a.status === "UNDONE") { tags.set(a.item_id, { tag: "undone" }); flashItem = a.item_id; flashKind = "undone"; }
  else tags.delete(a.item_id);
  // once the proposal is settled its read-back bubble stops looking like it is waiting
  if (a.status !== "PROPOSED") document.querySelectorAll(".msg.readback:not([data-settled])")
    .forEach((r) => { r.dataset.settled = a.status.toLowerCase(); });
  renderChecklist(lastItems);
}

// Events shared by both backends: tool, ledger, checklist, error.
export function commonEvent(ev, sessionId) {
  switch (ev.t) {
    case "tool":
      if (ev.phase === "end") timeline(ev.name.replaceAll("_", " "), ev.result?.status ?? "ok", ev.ms);
      if (ev.phase === "cancelled") timeline(`tool ${ev.call_id}`, "cancelled");
      return true;
    case "ledger":
      timeline(`${ev.action.status.toLowerCase()} · ${ev.action.item_id.replaceAll("_", " ")}`,
               ev.action.kind.replaceAll("_", " "), null, ev.action.hash, ev.action.status);
      tagAction(ev.action);
      showPending(ev.action);
      refreshState(sessionId);
      return true;
    case "checklist":
      renderChecklist(ev.items);
      return true;
    case "error":
      timeline("error", `${ev.code}: ${ev.message}`, null, "", "error");
      notify(ev.message || ev.code);
      setStatus(`error: ${ev.code}`);
      return true;
  }
  return false;
}

function showClient(opt) {
  if (!opt) return;
  $("client-name").textContent = opt.dataset.name;
  $("kicker").textContent = `${opt.dataset.regime} · ${opt.dataset.period}`;
  $("period-label").textContent = opt.dataset.period;
}

export async function fillClients() {
  const clients = await (await fetch("/api/clients")).json();
  for (const c of clients) {
    const opt = document.createElement("option");
    opt.value = `${c.client_id}|${c.period}`;
    const period = fmtPeriod(c.period_start || c.period, c.period_end);
    opt.textContent = `${c.name} · ${period}`;
    Object.assign(opt.dataset, { name: c.name, period, regime: REGIME[c.regime] ?? "Month-end collection" });
    $("client-select").append(opt);
  }
  showClient($("client-select").selectedOptions[0]);
  $("client-select").addEventListener("change", () => showClient($("client-select").selectedOptions[0]));
}
