"use strict";

const $ = (sel) => document.querySelector(sel);
const TARGET_RATE = 16000;
const SEND_EVERY_SAMPLES = 4096; // ~0.25 s of audio per WebSocket frame
const BARS = 72;

const LANGS = {
  kn: { name: "Kannada", glyph: "ಕ", hint: "ಮಾತನಾಡಲು ಪ್ರಾರಂಭಿಸಿ…" },
  hi: { name: "Hindi", glyph: "अ", hint: "बोलना शुरू करें…" },
  en: { name: "English", glyph: "A", hint: "Start speaking…" },
  auto: { name: "Auto-detect", glyph: "ಕअA", hint: "Start speaking in any language…" },
};

const state = { page: 0, limit: 8, q: "", total: 0, openId: null, editingId: null, rec: null };

// ---------------------------------------------------------------- helpers
function el(tag, props = {}, ...kids) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (value !== false && value != null) node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...kids); // strings become text nodes, so stored text can never inject HTML
  return node;
}

function langInfo(code) {
  return LANGS[code] || { name: code === "unknown" ? "Other" : code, glyph: (code || "?").slice(0, 1).toUpperCase() };
}

function toast(message) {
  const node = $("#toast");
  node.textContent = message;
  node.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => (node.hidden = true), 3200);
}

async function api(path, options = {}) {
  const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...options });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.error || `Request failed (${res.status})`);
  return body;
}

function fmtDuration(seconds) {
  if (!seconds) return "";
  const s = Math.round(seconds);
  return s >= 60 ? `${Math.floor(s / 60)} min ${s % 60} s` : `${s} s`;
}

function fmtDate(iso) {
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" });
}

function selectedLanguage() {
  return document.querySelector('input[name="lang"]:checked').value;
}

// ---------------------------------------------------------------- stats
async function loadStats() {
  try {
    const s = await api("/api/stats");
    $("#statTotal").textContent = s.total.toLocaleString();
    const minutes = s.total_seconds / 60;
    $("#statMinutes").textContent =
      minutes === 0 ? "0 min" : minutes >= 10 ? `${Math.round(minutes)} min` : `${minutes.toFixed(1)} min`;
    const box = $("#statLangs");
    box.replaceChildren();
    const entries = Object.entries(s.languages);
    if (!entries.length) box.textContent = "–";
    for (const [code, count] of entries.slice(0, 4)) {
      box.append(el("span", { title: langInfo(code).name }, langInfo(code).glyph, el("small", {}, String(count))));
    }
  } catch {
    /* stats are decorative; ignore failures */
  }
}

// ---------------------------------------------------------------- history
async function loadList() {
  const params = new URLSearchParams({ limit: state.limit, offset: state.page * state.limit, q: state.q });
  try {
    const data = await api(`/api/transcriptions?${params}`);
    state.total = data.total;
    renderList(data.items);
  } catch (err) {
    toast(err.message);
  }
}

function refresh() {
  loadList();
  loadStats();
}

function chip(code) {
  const info = langInfo(code);
  return el("span", { class: "chip" }, el("span", { class: "g", "aria-hidden": "true" }, info.glyph), info.name);
}

function renderList(items) {
  const list = $("#list");
  list.replaceChildren();
  for (const item of items) {
    const open = item.id === state.openId;
    const bodyId = `body-${item.id}`;
    const head = el(
      "button",
      { class: "item-head", type: "button", "aria-expanded": String(open), "aria-controls": bodyId,
        onclick: () => { state.openId = open ? null : item.id; renderList(items); } },
      el("span", { class: "item-title" }, item.title || "Untitled"),
      el("span", { class: "item-snippet", lang: item.language }, item.text),
      el("span", { class: "item-meta" }, chip(item.language),
        ...(item.duration_seconds ? [fmtDuration(item.duration_seconds)] : []), fmtDate(item.created_at))
    );
    const li = el("li", { class: "item" + (open ? " open" : "") }, head);
    if (open) {
      li.append(
        el("div", { class: "item-body", id: bodyId },
          el("p", { class: "item-text", lang: item.language }, item.text),
          el("div", { class: "item-actions" },
            el("button", { class: "ghost", type: "button", onclick: () => copyText(item) }, "Copy"),
            el("button", { class: "ghost", type: "button", onclick: () => downloadText(item) }, "Download"),
            el("button", { class: "ghost", type: "button", onclick: () => openEditor(item) }, "Edit"),
            el("button", { class: "ghost danger", type: "button", onclick: () => removeItem(item) }, "Delete")
          )
        )
      );
    }
    list.append(li);
  }

  const empty = $("#empty");
  empty.hidden = items.length > 0;
  if (!items.length) {
    empty.textContent = state.q
      ? `No transcripts match “${state.q}”. Try a different word.`
      : "No transcripts yet. Choose a language and press Start recording.";
  }
  const pages = Math.max(1, Math.ceil(state.total / state.limit));
  $("#pageInfo").textContent = state.total ? `Page ${state.page + 1} of ${pages}, ${state.total} total` : "";
  $("#prev").disabled = state.page === 0;
  $("#next").disabled = state.page + 1 >= pages;
}

async function copyText(item) {
  try {
    await navigator.clipboard.writeText(item.text);
    toast("Copied");
  } catch {
    toast("Copy is blocked by the browser. Select the text and copy it manually.");
  }
}

function downloadText(item) {
  const name = (item.title || "transcript").replace(/[\\/:*?"<>|]+/g, "").trim().slice(0, 80) || "transcript";
  const blob = new Blob(["﻿" + item.text], { type: "text/plain;charset=utf-8" }); // BOM keeps Kannada/Hindi intact in Notepad
  const url = URL.createObjectURL(blob);
  const link = el("a", { href: url, download: `${name}.txt` });
  document.body.append(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

async function removeItem(item) {
  if (!confirm(`Delete “${item.title || "this transcript"}”? This can't be undone.`)) return;
  try {
    await api(`/api/transcriptions/${item.id}`, { method: "DELETE" });
    toast("Deleted");
    state.openId = null;
    if (state.page > 0 && $("#list").children.length === 1) state.page--;
    refresh();
  } catch (err) {
    toast(err.message);
  }
}

// ---------------------------------------------------------------- editor dialog
function openEditor(item) {
  state.editingId = item ? item.id : null;
  $("#editHeading").textContent = item ? "Edit transcript" : "New entry";
  $("#editTitle").value = item ? item.title : "";
  const select = $("#editLang");
  const code = item ? item.language : "unknown";
  if (![...select.options].some((o) => o.value === code)) select.append(new Option(langInfo(code).name, code));
  select.value = code;
  $("#editText").value = item ? item.text : "";
  $("#editError").hidden = true;
  $("#editDialog").showModal();
}

$("#newBtn").addEventListener("click", () => openEditor(null));
$("#editCancel").addEventListener("click", () => $("#editDialog").close());
$("#editForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const payload = { title: $("#editTitle").value, text: $("#editText").value, language: $("#editLang").value };
  try {
    if (state.editingId) {
      await api(`/api/transcriptions/${state.editingId}`, { method: "PUT", body: JSON.stringify(payload) });
      toast("Changes saved");
    } else {
      const created = await api("/api/transcriptions", { method: "POST", body: JSON.stringify(payload) });
      state.page = 0;
      state.openId = created.id;
      toast("Entry added");
    }
    $("#editDialog").close();
    refresh();
  } catch (err) {
    $("#editError").textContent = err.message;
    $("#editError").hidden = false;
  }
});

let searchTimer;
$("#search").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.q = e.target.value.trim(); state.page = 0; loadList(); }, 250);
});
$("#prev").addEventListener("click", () => { state.page--; loadList(); });
$("#next").addEventListener("click", () => { state.page++; loadList(); });

// ---------------------------------------------------------------- waveform
const wave = { levels: new Array(BARS).fill(0), peak: 0, last: 0 };

function drawWave() {
  const canvas = $("#wave");
  const dpr = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  if (!w || !h) return;
  if (canvas.width !== Math.round(w * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr); }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  ctx.clearRect(0, 0, w, h);
  ctx.fillStyle = getComputedStyle(canvas).color;
  const slot = w / BARS, barW = Math.max(2, slot * 0.55);
  wave.levels.forEach((level, i) => {
    const barH = Math.max(3, level * h);
    ctx.globalAlpha = level > 0.02 ? 1 : 0.35; // quiet bars stay visible as a dotted baseline
    ctx.beginPath();
    ctx.roundRect(i * slot + (slot - barW) / 2, (h - barH) / 2, barW, barH, barW / 2);
    ctx.fill();
  });
  ctx.globalAlpha = 1;
}

function pushLevel(rms) {
  wave.peak = Math.max(wave.peak, rms);
  const now = performance.now();
  if (now - wave.last < 55) return;
  wave.last = now;
  wave.levels.push(Math.min(1, wave.peak * 7));
  wave.levels.shift();
  wave.peak = 0;
  drawWave();
}

function resetWave() {
  wave.levels.fill(0);
  wave.peak = 0;
  drawWave();
}

new ResizeObserver(drawWave).observe($("#wave"));

// ---------------------------------------------------------------- recorder UI
function setStatus(text) { $("#status").textContent = text; }
function setStage(mode) { $("#stage").dataset.state = mode; }

function setTranscript(text, placeholder = false) {
  const box = $("#live");
  box.textContent = text;
  box.classList.toggle("empty", placeholder);
  box.scrollTop = box.scrollHeight;
}

function showHint() {
  if (state.rec) return;
  const code = selectedLanguage();
  setTranscript(LANGS[code].hint, true);
  $("#live").lang = code === "auto" ? "" : code;
}
document.querySelectorAll('input[name="lang"]').forEach((r) => r.addEventListener("change", showHint));

function fmtClock(ms) {
  const s = Math.floor(ms / 1000);
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
}

// ---------------------------------------------------------------- audio capture
function downsample(input, inRate, outRate) {
  if (inRate === outRate) return input;
  const ratio = inRate / outRate;
  const out = new Float32Array(Math.floor(input.length / ratio));
  for (let i = 0; i < out.length; i++) {
    const start = Math.floor(i * ratio);
    const end = Math.min(input.length, Math.floor((i + 1) * ratio));
    let sum = 0;
    for (let j = start; j < end; j++) sum += input[j];
    out[i] = sum / Math.max(1, end - start);
  }
  return out;
}

function toInt16(float32) {
  const out = new Int16Array(float32.length);
  for (let i = 0; i < float32.length; i++) {
    const s = Math.max(-1, Math.min(1, float32[i]));
    out[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
  }
  return out;
}

const WORKLET_SOURCE = `
class PcmCapture extends AudioWorkletProcessor {
  process(inputs) {
    const channel = inputs[0] && inputs[0][0];
    if (channel) this.port.postMessage(channel.slice(0));
    return true;
  }
}
registerProcessor("pcm-capture", PcmCapture);
`;

async function startRecording() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    toast("Microphone access needs HTTPS (or localhost) and a current browser.");
    return;
  }
  let stream;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
    });
  } catch {
    toast("Microphone access is blocked. Allow it in your browser's site settings, then try again.");
    return;
  }

  let ctx;
  try { ctx = new AudioContext({ sampleRate: TARGET_RATE }); } catch { ctx = new AudioContext(); }
  const blobUrl = URL.createObjectURL(new Blob([WORKLET_SOURCE], { type: "text/javascript" }));
  await ctx.audioWorklet.addModule(blobUrl);
  URL.revokeObjectURL(blobUrl);

  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${scheme}://${location.host}/ws/transcribe`);
  ws.binaryType = "arraybuffer";

  const rec = { stream, ctx, ws, pending: [], pendingLen: 0, stopping: false, startedAt: performance.now(), timer: null };
  state.rec = rec;

  ws.addEventListener("open", () => {
    ws.send(JSON.stringify({ type: "start", language: selectedLanguage(), title: $("#title").value }));
    setStatus("Listening");
  });
  ws.addEventListener("message", (event) => handleServerMessage(JSON.parse(event.data)));
  ws.addEventListener("close", finishRecording);
  ws.addEventListener("error", () => toast("Connection lost. Check your network and try again."));

  const source = ctx.createMediaStreamSource(stream);
  const node = new AudioWorkletNode(ctx, "pcm-capture");
  const mute = ctx.createGain();
  mute.gain.value = 0; // keeps the audio graph running without playing the mic back
  source.connect(node);
  node.connect(mute);
  mute.connect(ctx.destination);
  rec.nodes = [source, node, mute];

  node.port.onmessage = (event) => {
    const block = downsample(event.data, ctx.sampleRate, TARGET_RATE);
    let sum = 0;
    for (let i = 0; i < block.length; i++) sum += block[i] * block[i];
    pushLevel(Math.sqrt(sum / Math.max(1, block.length)));
    rec.pending.push(block);
    rec.pendingLen += block.length;
    if (rec.pendingLen >= SEND_EVERY_SAMPLES) flushAudio(rec);
  };

  rec.timer = setInterval(() => { $("#timer").textContent = fmtClock(performance.now() - rec.startedAt); }, 250);
  $("#recLabel").textContent = "Stop recording";
  $("#langs").disabled = true;
  $("#title").disabled = true;
  setStage("live");
  setTranscript("Listening…", true);
  setStatus("Connecting");
}

function flushAudio(rec) {
  if (!rec.pendingLen || rec.ws.readyState !== WebSocket.OPEN) return;
  const merged = new Float32Array(rec.pendingLen);
  let offset = 0;
  for (const part of rec.pending) { merged.set(part, offset); offset += part.length; }
  rec.pending = [];
  rec.pendingLen = 0;
  rec.ws.send(toInt16(merged).buffer);
}

function stopRecording() {
  const rec = state.rec;
  if (!rec || rec.stopping) return;
  rec.stopping = true;
  rec.nodes.forEach((n) => n.disconnect());
  rec.stream.getTracks().forEach((t) => t.stop());
  flushAudio(rec);
  if (rec.ws.readyState === WebSocket.OPEN) rec.ws.send(JSON.stringify({ type: "stop" }));
  clearInterval(rec.timer);
  $("#recBtn").disabled = true;
  $("#recLabel").textContent = "Saving…";
  setStage("saving");
  resetWave();
  setStatus("Finishing the transcript and saving it");
}

function finishRecording() {
  const rec = state.rec;
  if (!rec) return;
  clearInterval(rec.timer);
  rec.stream.getTracks().forEach((t) => t.stop());
  rec.ctx.close().catch(() => {});
  state.rec = null;
  $("#recBtn").disabled = false;
  $("#recLabel").textContent = "Start recording";
  $("#langs").disabled = false;
  $("#title").disabled = false;
  $("#timer").textContent = "0:00";
  setStage("idle");
  resetWave();
  if (/^(Listening|Connecting|Finishing)/.test($("#status").textContent)) setStatus("Ready");
}

function handleServerMessage(msg) {
  if (msg.type === "partial") {
    setTranscript(msg.text || "Listening…", !msg.text);
    if (msg.language) setStatus(`Listening, hearing ${langInfo(msg.language).name}`);
  } else if (msg.type === "final") {
    if (msg.text) {
      setTranscript(msg.text);
      toast(msg.saved ? "Saved to history" : "Transcribed");
      state.page = 0;
      state.openId = msg.saved ? msg.saved.id : null;
      refresh();
    } else {
      setTranscript("No speech was detected. Check your microphone and try again.", true);
    }
    setStatus("Ready");
  } else if (msg.type === "error") {
    toast(msg.message);
  }
}

$("#recBtn").addEventListener("click", () => (state.rec ? stopRecording() : startRecording()));

// ---------------------------------------------------------------- init
showHint();
drawWave();
refresh();
