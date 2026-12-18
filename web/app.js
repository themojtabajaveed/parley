// DocsDue client entry. Picks the voice backend from /api/config:
//   fallback (default): turn-based loop in fallback.js
//   live: Gemini Live relay over /ws/live (mic 0x01 PCM16 16 kHz up, 0x11 PCM16 24 kHz down)
import { $, Latency, caption, commonEvent, fillClients, refreshState, setStatus, timeline } from "./ui.js";
import { initFallback } from "./fallback.js";

const TAG_AUDIO_IN = 0x01;
const TAG_AUDIO_OUT = 0x11;
const VOICED_RMS = 500; // same threshold as the relay default (VOICED_RMS)

const live = {
  ws: null, micCtx: null, playCtx: null, mic: null, player: null, stream: null,
  sessionId: null, lastVoicedAt: null, lastStartAt: 0, lat: new Latency(),
};

function onPlaybackStarted() {
  const now = performance.now();
  // Only a start that follows fresh speech is a voice-to-voice sample.
  if (live.lastVoicedAt != null && live.lastVoicedAt > live.lastStartAt) live.lat.add(now - live.lastVoicedAt);
  live.lastStartAt = now;
}

function onLiveEvent(ev) {
  if (commonEvent(ev, live.sessionId)) return;
  switch (ev.t) {
    case "ready":
      live.sessionId = ev.session_id;
      timeline("session", ev.session_id);
      refreshState(live.sessionId);
      break;
    case "status":
      setStatus(ev.state);
      timeline("status", ev.state);
      break;
    case "transcript":
      caption(ev.role, ev.text, true);
      break;
    case "interrupted":
      live.player?.port.postMessage({ type: "flush" });
      timeline("interrupted", `dropped ${ev.dropped_chunks ?? 0}`);
      break;
    case "turn":
      if (!ev.complete) timeline(`turn ${ev.n}`, "relay", ev.latency_ms);
      break;
  }
}

async function startLive() {
  $("start").disabled = true;
  const [clientId, period] = $("client-select").value.split("|");
  live.stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
  });
  live.micCtx = new AudioContext({ sampleRate: 16000 });
  live.playCtx = new AudioContext({ sampleRate: 24000 });
  await live.micCtx.audioWorklet.addModule("/web/worklets/mic.js");
  await live.playCtx.audioWorklet.addModule("/web/worklets/player.js");
  live.mic = new AudioWorkletNode(live.micCtx, "mic-processor", { numberOfOutputs: 0 });
  live.player = new AudioWorkletNode(live.playCtx, "player-processor", { outputChannelCount: [1] });
  live.player.connect(live.playCtx.destination);
  live.player.port.onmessage = (e) => { if (e.data.type === "started") onPlaybackStarted(); };
  live.micCtx.createMediaStreamSource(live.stream).connect(live.mic);

  // wss on an https page (browsers block plain ws there as mixed content); location.host keeps the port
  const wsScheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${wsScheme}://${location.host}/ws/live`);
  ws.binaryType = "arraybuffer";
  live.ws = ws;
  ws.onopen = () => ws.send(JSON.stringify({ t: "start", client_id: clientId, period }));
  ws.onmessage = (e) => {
    if (typeof e.data === "string") return onLiveEvent(JSON.parse(e.data));
    const bytes = new Uint8Array(e.data);
    if (bytes[0] === TAG_AUDIO_OUT) {
      const pcm = e.data.slice(1);
      live.player.port.postMessage({ type: "pcm", buf: pcm }, [pcm]);
    }
  };
  ws.onclose = (e) => { setStatus(`closed (${e.code})`); stopLive(false); };

  live.mic.port.onmessage = (e) => {
    const { buf, rms } = e.data;
    $("meter-bar").style.width = `${Math.min(100, (rms / 8000) * 100)}%`;
    if (rms > VOICED_RMS) live.lastVoicedAt = performance.now();
    if (ws.readyState !== WebSocket.OPEN || !live.sessionId) return;
    const frame = new Uint8Array(1 + buf.byteLength);
    frame[0] = TAG_AUDIO_IN;
    frame.set(new Uint8Array(buf), 1);
    ws.send(frame);
  };
  $("stop").disabled = false;
  $("client-select").disabled = true;
  setStatus("connecting");
}

function stopLive(sendStop = true) {
  if (sendStop && live.ws?.readyState === WebSocket.OPEN) live.ws.send(JSON.stringify({ t: "stop" }));
  live.stream?.getTracks().forEach((t) => t.stop());
  live.micCtx?.close();
  live.playCtx?.close();
  Object.assign(live, { ws: null, micCtx: null, playCtx: null, mic: null, player: null, stream: null });
  $("start").disabled = false;
  $("stop").disabled = true;
  $("client-select").disabled = false;
  setStatus("idle");
}

async function init() {
  await fillClients();
  const cfg = await (await fetch("/api/config")).json();
  // Say plainly which pipeline is live, so a screenshot cannot mislead.
  const LABELS = { live: "Gemini Live · native audio", fallback: "Turn-based · browser speech + Gemini" };
  $("backend").textContent = LABELS[cfg.voice_backend] ?? `backend: ${cfg.voice_backend}`;
  document.body.dataset.backend = cfg.voice_backend;
  if (cfg.voice_backend === "fallback") return initFallback();
  for (const el of document.querySelectorAll("[data-mode=live]")) el.hidden = false;
  const empty = document.querySelector(".transcript-empty");  // Live has no typed input
  if (empty) empty.textContent = "The conversation shows here as the client and the agent speak.";
  for (const el of document.querySelectorAll("[data-mode=fallback]")) el.hidden = true;
  $("start").onclick = () => startLive().catch((err) => { setStatus(`error: ${err.message}`); stopLive(false); });
  $("stop").onclick = () => stopLive(true);
}

init();
