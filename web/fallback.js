// Fallback voice loop (PLAN Appendix B): turn-based.
// Browser speech recognition in -> relay brain (gemini-3.8-flash + tools) -> Gemini TTS out,
// browser speech synthesis if TTS fails. Recognition is OFF unless phase === "listening",
// so the agent never hears itself. A reply counts as spoken (for the read-back guard) only
// after it has actually played; the client then acknowledges it to the relay.
import { $, Latency, caption, commonEvent, notify, refreshState, setStatus, timeline } from "./ui.js";

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
const fb = { sid: null, phase: "idle", rec: null, heardAt: null, audio: null, lat: new Latency() };

function postJSON(url, body) {
  return fetch(url, { method: "POST", headers: { "content-type": "application/json" },
                      body: JSON.stringify(body) });
}

function setPhase(p) {
  fb.phase = p;
  setStatus(p);
  $("phase").textContent = p;
  $("phase").dataset.phase = p;
  $("typed-submit").disabled = !(p === "listening");
  if (p === "listening") listen(); else hush();
}

function listen() {
  if (!SR || fb.rec || fb.phase !== "listening") return;
  const rec = new SR();
  rec.lang = $("lang").value;
  rec.interimResults = true;
  rec.continuous = false;
  rec.onresult = (e) => {
    if (fb.phase !== "listening") return;          // mute guard, second line of defence
    let interim = "", final = "";
    for (const r of e.results) (r.isFinal ? (final += r[0].transcript) : (interim += r[0].transcript));
    $("interim").textContent = interim;
    if (final.trim()) {
      fb.heardAt = performance.now();
      userSaid(final.trim(), rec.lang);
    }
  };
  rec.onerror = (e) => {
    if (e.error === "not-allowed" || e.error === "service-not-allowed") {
      timeline("mic", "blocked: use typed input");
      fb.rec = null;
    }
  };
  rec.onend = () => {
    if (fb.rec === rec) fb.rec = null;
    if (fb.phase === "listening") setTimeout(listen, 150);  // keep listening between turns
  };
  fb.rec = rec;
  try { rec.start(); } catch { fb.rec = null; }
}

function hush() {
  const r = fb.rec;
  fb.rec = null;
  if (r) { r.onresult = null; r.onend = null; try { r.abort(); } catch { /* already stopped */ } }
  $("interim").textContent = "";
}

function handle(body) {
  for (const ev of body.events || []) commonEvent(ev, fb.sid);
  timeline("brain turn", "ok", body.ms);
}

async function userSaid(text, lang) {
  if (fb.phase !== "listening") return;
  setPhase("thinking");
  notify("");
  caption("user", text);
  const r = await postJSON(`/api/fallback/sessions/${fb.sid}/turn`, { text, lang });
  await afterTurn(r);
}

async function afterTurn(r) {
  if (!r.ok) {
    const err = await r.json().catch(() => ({}));
    timeline("brain", `error: ${err.error ?? r.status}`);
    // shown, not spoken, never a read-back
    const busy = r.status === 503 || r.status === 429;
    notify(err.message ?? "The assistant could not answer. Check the Audit trail before trying again.",
           busy ? "busy" : "error", `${err.error ?? "error"} · HTTP ${r.status}`);
    setPhase("listening");
    return;
  }
  const body = await r.json();
  handle(body);
  caption("agent", body.reply);
  await speak(body.reply, body.utterance_id);
  if (fb.phase !== "idle") setPhase("listening");
}

function playWav(url) {
  return new Promise((resolve) => {
    const a = new Audio(url);
    fb.audio = a;
    a.onplaying = () => { if (fb.heardAt != null) fb.lat.add(performance.now() - fb.heardAt); fb.heardAt = null; };
    a.onended = () => resolve(true);
    a.onerror = () => resolve(false);
    a.play().catch(() => resolve(false));
  });
}

function browserSay(text) {
  return new Promise((resolve) => {
    if (!window.speechSynthesis) return resolve(false);
    const u = new SpeechSynthesisUtterance(text);
    u.lang = $("lang").value;
    u.onstart = () => { if (fb.heardAt != null) fb.lat.add(performance.now() - fb.heardAt); fb.heardAt = null; };
    u.onend = () => resolve(true);
    u.onerror = () => resolve(false);
    speechSynthesis.speak(u);
  });
}

async function speak(text, utteranceId) {
  setPhase("speaking");                              // recognition is now stopped
  let played = false;
  try {
    const r = await postJSON("/api/fallback/tts", { text });
    if (r.ok) {
      const url = URL.createObjectURL(await r.blob());
      played = await playWav(url);
      URL.revokeObjectURL(url);
      timeline("tts", played ? "gemini" : "play failed");
    } else {
      timeline("tts", `browser voice (${r.status})`);
    }
  } catch { timeline("tts", "browser voice (network)"); }
  const viaGemini = played;
  if (!played && fb.phase !== "idle") played = await browserSay(text);
  $("voice-out").textContent = `audio: ${viaGemini ? "Gemini TTS" : played ? "browser voice" : "not played"}`;
  if (played && fb.phase !== "idle") {
    await postJSON(`/api/fallback/sessions/${fb.sid}/spoken`, { utterance_id: utteranceId });
  }
}

async function start() {
  $("start").disabled = true;
  const [client_id, period] = $("client-select").value.split("|");
  const r = await postJSON("/api/fallback/sessions", { client_id, period });
  if (!r.ok) { setStatus("could not start"); $("start").disabled = false; return; }
  fb.sid = (await r.json()).session_id;
  timeline("session", fb.sid);
  refreshState(fb.sid);
  $("stop").disabled = false;
  $("photo").disabled = false;
  $("client-select").disabled = true;
  if (!SR) timeline("mic", "no speech recognition in this browser: type instead");
  setPhase("listening");
}

function stop() {
  setPhase("idle");
  fb.audio?.pause();
  window.speechSynthesis?.cancel();
  $("start").disabled = false;
  $("stop").disabled = true;
  $("photo").disabled = true;
  $("client-select").disabled = false;
}

async function photoChosen() {
  const f = $("photo").files[0];
  $("photo").value = "";
  if (!f || fb.phase !== "listening") return;
  setPhase("thinking");
  notify("");
  caption("user", `[photo: ${f.name}]`);
  fb.heardAt = performance.now();
  const r = await fetch(`/api/fallback/sessions/${fb.sid}/photo`, {
    method: "POST", headers: { "content-type": f.type }, body: f });
  await afterTurn(r);
}

export function initFallback() {
  for (const el of document.querySelectorAll("[data-mode=fallback]")) el.hidden = false;
  for (const el of document.querySelectorAll("[data-mode=live]")) el.hidden = true;
  $("start").onclick = () => start().catch((e) => { setStatus(`error: ${e.message}`); stop(); });
  $("stop").onclick = stop;
  $("photo").onchange = () => photoChosen();
  $("typed").onsubmit = (e) => {
    e.preventDefault();
    const text = $("typed-text").value.trim();
    if (!text) return;
    $("typed-text").value = "";
    fb.heardAt = performance.now();
    userSaid(text, "typed");
  };
  setPhase("idle");
}
