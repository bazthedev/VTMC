"use strict";
// VTMC v3 web app: browser I/O, UI and preview around the shared core (vtmc-core.js).
const $ = (id) => document.getElementById(id);
const V = window.VTMC;
const radio = (name) => document.querySelector(`input[name="${name}"]:checked`).value;

// ───────── tabs, log, progress ─────────
document.querySelectorAll(".tab-btn").forEach(b => b.onclick = () => {
    document.querySelectorAll(".tab-btn").forEach(x => x.classList.toggle("active", x === b));
    document.querySelectorAll(".tab-panel").forEach(p => p.classList.toggle("active", p.id === "tab-" + b.dataset.tab));
});
function log(msg, type) {
    const box = $("logBox");
    if (box.firstChild && box.firstChild.className === "log-dim" && box.childNodes.length === 1 && box.textContent.startsWith("// waiting")) box.innerHTML = "";
    const s = document.createElement("div");
    s.className = "log-" + (type || "dim");
    s.textContent = msg;
    box.appendChild(s);
    box.scrollTop = box.scrollHeight;
}
function progress(phase, f) {
    $("phaseLabel").textContent = phase;
    $("progressText").textContent = Math.round(f * 100) + " %";
    $("progressFill").style.width = Math.round(f * 100) + "%";
}
let busy = false, cancelFlag = false;
function setBusy(b) {
    busy = b;
    ["vGo", "vEstBtn", "aGo", "iGo"].forEach(id => { if (b) $(id).disabled = true; });
    if (!b) { $("vGo").disabled = $("vEstBtn").disabled = !vSrc; $("aGo").disabled = !aSrc; $("iGo").disabled = !iImg; }
    $("cancelBtn").disabled = !b;
}
$("cancelBtn").onclick = () => { cancelFlag = true; };
const cbs = () => ({ progress, log: (m) => log(m, "info"), cancelled: () => cancelFlag });

// ───────── resizable panes ─────────
function dragger(div, onMove) {
    div.addEventListener("mousedown", (e) => {
        e.preventDefault(); div.classList.add("dragging");
        const move = (ev) => onMove(ev);
        const up = () => { div.classList.remove("dragging"); window.removeEventListener("mousemove", move); window.removeEventListener("mouseup", up); };
        window.addEventListener("mousemove", move); window.addEventListener("mouseup", up);
    });
}
dragger($("hDiv"), (e) => { $("paneLeft").style.width = Math.max(240, Math.min(window.innerWidth * 0.7, e.clientX)) + "px"; });
dragger($("vDiv"), (e) => { const r = $("viewerBlock").getBoundingClientRect(); $("viewerBlock").style.height = Math.max(80, e.clientY - r.top) + "px"; });
dragger($("bDiv"), (e) => { $("bottomStrip").style.height = Math.max(50, window.innerHeight - e.clientY) + "px"; });

// ───────── audio quality options (both tabs) ─────────
const AUDIO_CHOICES = [
    ["pcm:high", "Sampled — high (16 kHz, ~11 KB/s)", 10800],
    ["pcm:standard", "Sampled — standard (16 kHz, ~9 KB/s)", 8800],
    ["pcm:small", "Sampled — small (11 kHz, ~6 KB/s)", 6100],
    ["pcm:tiny", "Sampled — tiny (8 kHz, ~3 KB/s)", 3400],
    ["synth:16", "Synthesised tones (~1.4 KB/s, robotic, tiny)", 1400],
    ["none", "No audio", 0]];
function buildAudioOpts(el, name, withNone) {
    el.innerHTML = AUDIO_CHOICES.filter(c => withNone || c[0] !== "none").map((c, i) =>
        `<label class="rr"><input type="radio" name="${name}" value="${c[0]}" ${c[0] === "pcm:standard" ? "checked" : ""}><label>${c[1]}</label></label>`).join("");
}
buildAudioOpts($("vAudioOpts"), "vAud", true);
buildAudioOpts($("aAudioOpts"), "aAud", false);
const AUDIO_NOTE = '<div class="note">Sampled audio is the real recording and plays in the browser simulator (arcade.makecode.com); MakeCode hardware cannot play samples. Synthesised tones work everywhere but sound robotic.</div>';
$("vAudioOpts").insertAdjacentHTML("beforeend", AUDIO_NOTE);
$("aAudioOpts").insertAdjacentHTML("beforeend", AUDIO_NOTE);
function audioOpts(val) {
    if (val === "none") return { audio: false };
    const [mode, q] = val.split(":");
    return mode === "pcm" ? { audio: true, audioMode: "pcm", pcmQuality: q } : { audio: true, audioMode: "synth", slots: +q };
}

// ───────── browser media source ─────────
const L2S = new Uint8Array(4096);
for (let i = 0; i < 4096; i++) { const v = i / 4095; L2S[i] = Math.round(255 * (v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055)); }
const S2L = new Float32Array(256);
for (let i = 0; i < 256; i++) { const c = i / 255; S2L[i] = c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
function snapFps(f) {
    for (const s of [23.976, 24, 25, 29.97, 30, 48, 50, 59.94, 60]) if (Math.abs(f - s) / s < 0.02) return s === 29.97 ? 30000 / 1001 : s === 23.976 ? 24000 / 1001 : s === 59.94 ? 60000 / 1001 : s;
    return f;
}
class BrowserSource {
    constructor(file, kind) { this.file = file; this.kind = kind; this.decoded = null; this.decodedRate = 0; }
    async init() {
        if (this.kind === "audio") {
            const buf = await this.decode(44100);
            if (!buf) throw new Error("Your browser could not decode this file's audio.");
            this.duration = buf.duration; this.hasAudio = true; this.width = this.height = 0;
            return this;
        }
        const v = document.createElement("video");
        v.muted = true; v.preload = "auto"; v.playsInline = true;
        v.src = URL.createObjectURL(this.file);
        await new Promise((res, rej) => { v.onloadeddata = res; v.onerror = () => rej(new Error("Your browser cannot play this video format.")); });
        this.v = v; this.width = v.videoWidth; this.height = v.videoHeight; this.duration = v.duration; this.sar = 1;
        this.fps = await this.detectFps();
        this.hasAudio = true;   // checked properly when the audio is decoded
        this.canvas = document.createElement("canvas");
        this.ctx = this.canvas.getContext("2d", { willReadFrequently: true });
        return this;
    }
    detectFps() {
        const v = this.v;
        if (!("requestVideoFrameCallback" in HTMLVideoElement.prototype)) return Promise.resolve(30);
        return new Promise((res) => {
            const times = [];
            let done = false;
            const finish = () => {
                if (done) return; done = true; v.pause();
                const d = [];
                for (let i = 1; i < times.length; i++) { const x = times[i] - times[i - 1]; if (x > 0.004) d.push(x); }
                d.sort((a, b) => a - b);
                res(d.length >= 4 ? snapFps(1 / d[Math.floor(d.length * 0.25)]) : 30);
            };
            const cb = (now, meta) => { times.push(meta.mediaTime); if (times.length < 30 && !done) v.requestVideoFrameCallback(cb); else finish(); };
            v.requestVideoFrameCallback(cb);
            v.play().catch(finish);
            setTimeout(finish, 3000);
        });
    }
    seek(t) {
        const v = this.v;
        return new Promise((res) => {
            let timer;
            const done = () => { clearTimeout(timer); v.removeEventListener("seeked", done); res(); };
            v.addEventListener("seeked", done);
            timer = setTimeout(done, 4000);
            v.currentTime = t;
        });
    }
    async frame(t, vw, vh, crop) {
        // sample mid-way into the source frame shown at time t (like ffmpeg's fps filter)
        const half = 0.5 / (this.fps || 30);
        await this.seek(Math.max(0, Math.min(this.duration - 0.002, t + half)));
        const S = 4, bw = vw * S, bh = vh * S;
        if (this.canvas.width !== bw || this.canvas.height !== bh) { this.canvas.width = bw; this.canvas.height = bh; }
        const ctx = this.ctx;
        ctx.imageSmoothingEnabled = true; ctx.imageSmoothingQuality = "high";
        const [sx, sy, sw, sh] = crop || [0, 0, this.width, this.height];
        ctx.drawImage(this.v, sx, sy, sw, sh, 0, 0, bw, bh);
        const d = ctx.getImageData(0, 0, bw, bh).data, out = new Uint8Array(vw * vh * 3);
        // 4x4 area average in linear light (accurate colour on edges and fine detail)
        for (let y = 0; y < vh; y++) for (let x = 0; x < vw; x++) {
            let r = 0, g = 0, b = 0;
            for (let yy = 0; yy < S; yy++) { let p = ((y * S + yy) * bw + x * S) * 4; for (let xx = 0; xx < S; xx++, p += 4) { r += S2L[d[p]]; g += S2L[d[p + 1]]; b += S2L[d[p + 2]]; } }
            const o = (y * vw + x) * 3, k = 4095 / (S * S);
            out[o] = L2S[Math.round(r * k)]; out[o + 1] = L2S[Math.round(g * k)]; out[o + 2] = L2S[Math.round(b * k)];
        }
        return out;
    }
    async decode(rate) {
        if (this.decoded && this.decodedRate === rate) return this.decoded;
        const ab = await this.file.arrayBuffer();
        let buf = null;
        try { buf = await new OfflineAudioContext(1, 1, rate).decodeAudioData(ab); this.decodedRate = rate; }
        catch (e) {
            try { buf = await new OfflineAudioContext(1, 1, 44100).decodeAudioData(await this.file.arrayBuffer()); this.decodedRate = -rate; }
            catch (e2) { buf = null; }
        }
        this.decoded = buf;
        return buf;
    }
    async audio(rate, start, end) {
        const buf = await this.decode(rate);
        if (!buf) { log("Audio: your browser could not decode this file's audio (try MP4/AAC, MP3, WAV or OGG, or use the Python version).", "warn"); this.hasAudio = false; return null; }
        const sr = buf.sampleRate, a = Math.floor(start * sr), b = Math.min(buf.length, Math.ceil((end == null ? buf.duration : end) * sr));
        let mono = new Float32Array(Math.max(0, b - a));
        for (let c = 0; c < buf.numberOfChannels; c++) { const ch = buf.getChannelData(c); for (let i = 0; i < mono.length; i++) mono[i] += ch[a + i] / buf.numberOfChannels; }
        if (sr !== rate) {   // fallback resampler: box filter then linear interpolation
            const ratio = sr / rate, n = Math.floor(mono.length / ratio), out = new Float32Array(n), w = Math.max(1, Math.round(ratio));
            const cs = new Float64Array(mono.length + 1); for (let i = 0; i < mono.length; i++) cs[i + 1] = cs[i] + mono[i];
            for (let i = 0; i < n; i++) { const c = Math.min(mono.length - 1, Math.round(i * ratio)), lo = Math.max(0, c - (w >> 1)), hi = Math.min(mono.length, lo + w); out[i] = (cs[hi] - cs[lo]) / (hi - lo); }
            mono = out;
        }
        const want = Math.round(((end == null ? buf.duration : end) - start) * rate);
        if (mono.length < want) { const p = new Float32Array(want); p.set(mono); mono = p; }
        return mono;
    }
}

// ───────── file inputs ─────────
let vSrc = null, aSrc = null, iImg = null;
function wireDrop(zone, input, onFile) {
    zone.onclick = () => input.click();
    input.onchange = () => input.files[0] && onFile(input.files[0]);
    zone.addEventListener("dragover", (e) => { e.preventDefault(); zone.classList.add("dragover"); });
    zone.addEventListener("dragleave", () => zone.classList.remove("dragover"));
    zone.addEventListener("drop", (e) => { e.preventDefault(); zone.classList.remove("dragover"); if (e.dataTransfer.files[0]) onFile(e.dataTransfer.files[0]); });
}
wireDrop($("vDrop"), $("vFile"), async (file) => {
    vSrc = null; setBusy(false);
    $("vPreview").src = URL.createObjectURL(file); $("vPreview").style.display = "block"; $("vPh").style.display = "none";
    log("Loading " + file.name + "…");
    try {
        const s = await new BrowserSource(file, "video").init();
        s.name = file.name.replace(/\.[^.]+$/, "");
        vSrc = s;
        $("vInfo").textContent = `${s.width}×${s.height}, ${s.duration.toFixed(2)} s, ~${s.fps.toFixed(3)} fps (detected)`;
        log(`Loaded ${file.name}: ${s.width}×${s.height}, ${s.duration.toFixed(2)} s, ~${s.fps.toFixed(2)} fps`, "ok");
        updateDims();
    } catch (e) { log("ERROR: " + e.message, "error"); }
    setBusy(false);
});
wireDrop($("aDrop"), $("aFile"), async (file) => {
    aSrc = null; setBusy(false);
    $("aPreview").src = URL.createObjectURL(file); $("aPreview").style.display = "block";
    log("Decoding " + file.name + "…");
    try {
        const s = await new BrowserSource(file, "audio").init();
        s.name = file.name.replace(/\.[^.]+$/, "");
        aSrc = s;
        $("aInfo").textContent = `${s.duration.toFixed(2)} s of audio`;
        log(`Loaded ${file.name}: ${s.duration.toFixed(2)} s`, "ok");
        updateAudioEst();
    } catch (e) { log("ERROR: " + e.message, "error"); }
    setBusy(false);
});

// ───────── video options ─────────
function videoOpts() {
    return Object.assign({
        fps: $("vFps").value ? +$("vFps").value : null, size: radio("vSize"), scale: +$("vScale").value,
        customW: +$("vCW").value || 160, customH: +$("vCH").value || 120, palette: radio("vPal"),
        colours: +$("vColours").value, dither: +$("vDither").value / 100, motion: $("vMotion").checked,
        start: +$("vStart").value || 0, end: $("vEnd").value ? +$("vEnd").value : null, loop: $("vLoop").checked,
        sourceName: vSrc ? vSrc.file.name : "video"
    }, audioOpts(radio("vAud")));
}
function updateDims() {
    $("vCustomRow").classList.toggle("hidden", radio("vSize") !== "custom");
    $("vScaleRow").classList.toggle("hidden", radio("vSize") === "custom");
    if (!vSrc) return;
    const L = V.computeLayout(vSrc.width, vSrc.height, 1, videoOpts());
    $("vDims").textContent = `→ ${L.vw}×${L.vh} px picture at (${L.x0}, ${L.y0}) on a ${L.sw}×${L.sh} screen` + (L.sw !== 160 || L.sh !== 120 ? " (resized with userconfig)" : "");
}
document.querySelectorAll('input[name="vSize"]').forEach(r => r.onchange = updateDims);
["vScale", "vCW", "vCH"].forEach(id => $(id).oninput = updateDims);
function audioBytesPerSec(val) { return (AUDIO_CHOICES.find(c => c[0] === val) || [0, 0, 0])[2] * 4 / 3; }
function updateAudioEst() {
    $("aUsage").textContent = `Use it in your game with ${aName()}.play(), ${aName()}.play(true) to loop, ${aName()}.stop().`;
    if (!aSrc) return;
    const dur = ($("aEnd").value ? +$("aEnd").value : aSrc.duration) - (+$("aStart").value || 0);
    $("aEst").textContent = `Expected size: about ${V.fmtSize(8000 + audioBytesPerSec(radio("aAud")) * dur)}`;
}
const aName = () => ($("aName").value.replace(/[^A-Za-z0-9_]/g, "") || "music");
["aStart", "aEnd", "aName"].forEach(id => $(id).oninput = updateAudioEst);
document.querySelectorAll('input[name="aAud"]').forEach(r => r.onchange = updateAudioEst);

// ───────── results, output panel, downloads ─────────
let result = null;   // {kind, main, data, name, res}
function showResult(r) {
    result = r;
    const code = V.singleFile(r.main, r.data), size = new Blob([code]).size;
    const head = code.length > 6000 ? code.slice(0, 6000) + `\n\n// … ${V.fmtSize(size)} in total — use Copy or Download to get all of it` : code;
    $("outCode").textContent = head;
    $("outName").textContent = r.name + (r.kind === "image" ? ".ts (image)" : ".ts");
    $("outStats").textContent = V.fmtSize(size);
    ["copyBtn", "dlTs"].forEach(id => $(id).disabled = false);
    ["dlPng", "dlUf2"].forEach(id => $(id).disabled = r.kind === "image");
    if (size > 4 * 1048576) log(`△ ${V.fmtSize(size)} is large: the MakeCode editor may be slow. Lower the frame rate, colours, scale or audio quality, or shorten the clip.`, "warn");
}
function download(blob, name) {
    const a = document.createElement("a"); a.href = URL.createObjectURL(blob); a.download = name; a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 30000);
}
$("copyBtn").onclick = async () => {
    try { await navigator.clipboard.writeText(V.singleFile(result.main, result.data)); log("Copied to the clipboard", "ok"); }
    catch (e) { log("Could not copy (the browser refused). Use Download instead.", "error"); }
};
$("dlTs").onclick = () => download(new Blob([V.singleFile(result.main, result.data)], { type: "text/plain" }), result.name + ".ts");
function coverRgba() {
    const c = document.createElement("canvas"); c.width = 320; c.height = 240;
    const ctx = c.getContext("2d");
    if (result.cover) {
        const SW = result.res.sw, SH = result.res.sh, k = Math.max(1, Math.floor(320 / SW));
        c.width = SW * k; c.height = SH * k;
        const img = ctx.createImageData(SW, SH);
        for (let i = 0; i < SW * SH; i++) { img.data[4 * i] = result.cover[3 * i]; img.data[4 * i + 1] = result.cover[3 * i + 1]; img.data[4 * i + 2] = result.cover[3 * i + 2]; img.data[4 * i + 3] = 255; }
        const t = document.createElement("canvas"); t.width = SW; t.height = SH; t.getContext("2d").putImageData(img, 0, 0);
        ctx.imageSmoothingEnabled = false; ctx.drawImage(t, 0, 0, c.width, c.height);
    } else {
        ctx.fillStyle = "#1e1e24"; ctx.fillRect(0, 0, 320, 240);
        drawWave(ctx, 320, 240, result.wave);
        ctx.fillStyle = "#e8e8e8"; ctx.font = "12px monospace"; ctx.fillText(result.name.slice(0, 40), 10, 228);
    }
    return { data: ctx.getImageData(0, 0, c.width, c.height).data, w: c.width, h: c.height };
}
async function packProject(fmt) {
    if (busy) return;
    setBusy(true); cancelFlag = false;
    try {
        const files = V.projectFiles(result.name, result.main, result.data);
        const prog = (f) => progress("Compressing project", Math.max(0, f));
        if (fmt === "uf2") download(new Blob([await V.uf2Bytes(files, prog)]), result.name + ".uf2");
        else {
            const cv = coverRgba();
            const enc = V.encodeBlobIntoRgba(new Uint8Array(cv.data.buffer), cv.w, cv.h, await V.pngBlob(files, prog));
            const c = document.createElement("canvas"); c.width = enc.w; c.height = enc.h;
            const id = new ImageData(new Uint8ClampedArray(enc.rgba.buffer), enc.w, enc.h);
            c.getContext("2d").putImageData(id, 0, 0);
            await new Promise(res => c.toBlob(b => { download(b, result.name + ".png"); res(); }, "image/png"));
        }
        progress("Done", 1);
        log(`Saved ${result.name}.${fmt} — drag it onto arcade.makecode.com (or Import → Import File).`, "ok");
    } catch (e) { log("ERROR: " + e.message, "error"); }
    setBusy(false);
}
$("dlPng").onclick = () => packProject("png");
$("dlUf2").onclick = () => packProject("uf2");

// ───────── preview player ─────────
const pv = { playing: false };
const vctx = $("viewerCanvas").getContext("2d");
function showCanvas(w, h) { const c = $("viewerCanvas"); c.width = w; c.height = h; c.style.display = "block"; $("viewerPh").style.display = "none"; fitCanvas(); }
function fitCanvas() {
    const c = $("viewerCanvas"), m = $("viewerMain").getBoundingClientRect();
    const k = Math.max(1, Math.floor(Math.min((m.width - 8) / c.width, (m.height - 8) / c.height)));
    c.style.width = c.width * k + "px"; c.style.height = c.height * k + "px";
}
window.addEventListener("resize", () => { if ($("viewerCanvas").style.display === "block") fitCanvas(); });
function drawRgb(rgb, w, h) {
    const img = vctx.createImageData(w, h);
    for (let i = 0; i < w * h; i++) { img.data[4 * i] = rgb[3 * i]; img.data[4 * i + 1] = rgb[3 * i + 1]; img.data[4 * i + 2] = rgb[3 * i + 2]; img.data[4 * i + 3] = 255; }
    vctx.putImageData(img, 0, 0);
}
function drawWave(ctx, w, h, wave, pos) {
    ctx.fillStyle = "#000"; ctx.fillRect(0, 0, w, h);
    if (!wave) return;
    ctx.strokeStyle = "#9b59b6";
    for (let x = 0; x < w; x++) { const v = wave[Math.floor(x * wave.length / w)] * h * 0.45; ctx.beginPath(); ctx.moveTo(x + 0.5, h / 2 - v); ctx.lineTo(x + 0.5, h / 2 + v); ctx.stroke(); }
    if (pos != null) { ctx.fillStyle = "#4ec9b0"; ctx.fillRect(Math.floor(pos * w), 0, 2, h); }
}
function waveOf(samples) {
    const n = 600, w = new Float32Array(n), step = Math.max(1, Math.floor(samples.length / n));
    let mx = 1e-6;
    for (let i = 0; i < n; i++) { let m = 0; for (let k = i * step; k < Math.min(samples.length, (i + 1) * step); k++) m = Math.max(m, Math.abs(samples[k])); w[i] = m; mx = Math.max(mx, m); }
    return w.map(v => v / mx);
}
let actx = null, gain = null;
function stopPreview() {
    pv.playing = false;
    if (pv.node) { try { pv.node.stop(); } catch (e) { } pv.node = null; }
    $("playBtn").textContent = "▶ Play";
}
function startPreview() {
    if (!result || result.kind === "image") return;
    stopPreview();
    if (!actx) { actx = new AudioContext(); gain = actx.createGain(); gain.connect(actx.destination); }
    gain.gain.value = +$("volSlider").value;
    actx.resume();
    const ap = result.audioPreview;
    const lead = 0.05;
    if (ap) {
        const b = actx.createBuffer(1, ap.samples.length, ap.rate);
        b.copyToChannel(ap.samples, 0);
        pv.node = actx.createBufferSource(); pv.node.buffer = b; pv.node.connect(gain);
        pv.node.start(actx.currentTime + lead);
    }
    pv.t0 = actx.currentTime + lead;
    pv.playing = true;
    pv.gen = result.kind === "video" ? V.previewFrames(result.res) : null;
    pv.idx = -1;
    $("playBtn").textContent = "⏸ Stop";
    requestAnimationFrame(tick);
}
function tick() {
    if (!pv.playing) return;
    const t = actx.currentTime - pv.t0;
    if (result.kind === "video") {
        const r = result.res, target = Math.min(r.frames - 1, Math.floor(t * r.fps));
        let fr = null;
        while (pv.idx < target) { const n = pv.gen.next(); if (n.done) break; fr = n.value; pv.idx++; }
        if (fr) drawRgb(fr, r.sw, r.sh);
        $("frameCounter").textContent = `frame ${Math.max(0, pv.idx) + 1} / ${r.frames}`;
    } else {
        drawWave(vctx, 320, 120, result.wave, Math.min(1, t / result.duration));
        $("frameCounter").textContent = `${Math.max(0, t).toFixed(1)} / ${result.duration.toFixed(1)} s`;
    }
    if (t >= result.duration) { if ($("pvLoop").checked) startPreview(); else stopPreview(); return; }
    requestAnimationFrame(tick);
}
$("playBtn").onclick = () => pv.playing ? stopPreview() : startPreview();
$("restartBtn").onclick = startPreview;
$("volSlider").oninput = () => { if (gain) gain.gain.value = +$("volSlider").value; };

// ───────── video conversion ─────────
async function runVideo(opts) {
    const res = await V.convertVideo(vSrc, opts, cbs());
    let k = 0, cover = null, first = null;
    for (const fr of V.previewFrames(res)) { if (!first) first = fr.slice(); if (k++ >= res.frames / 3) { cover = fr.slice(); break; } }
    return { res, cover: cover || first };
}
$("vGo").onclick = async () => {
    if (busy || !vSrc) return;
    stopPreview(); setBusy(true); cancelFlag = false;
    log("──────────");
    try {
        const { res, cover } = await runVideo(videoOpts());
        const ap = V.audioPreview(res.opts, res.audio);
        showResult({ kind: "video", main: res.main, data: res.data, name: vSrc.name.replace(/[^A-Za-z0-9 _-]/g, "") || "video",
            res, cover, audioPreview: ap, duration: Math.max(res.frames / res.fps, ap ? ap.samples.length / ap.rate : 0) });
        showCanvas(res.sw, res.sh); drawRgb(cover, res.sw, res.sh);
        $("playBtn").disabled = $("restartBtn").disabled = false;
        $("pvInfo").textContent = `${res.vw}×${res.vh}` + (res.sw !== 160 || res.sh !== 120 ? ` (screen ${res.sw}×${res.sh})` : "") + ` · ${res.fps.toFixed(2)} fps · ${res.frames} frames`;
        $("frameCounter").textContent = `${res.frames} frames`;
        log(`✔ Done in ${res.seconds.toFixed(0)} s. Press Play to preview; download .ts to paste, or .png/.uf2 for a ready project.`, "ok");
        progress("✔ Complete", 1);
    } catch (e) { log("ERROR: " + e.message, "error"); progress("Error", 0); }
    setBusy(false);
};
$("vEstBtn").onclick = async () => {
    if (busy || !vSrc) return;
    setBusy(true); cancelFlag = false;
    try {
        const o = videoOpts(), start = o.start, end = o.end || vSrc.duration, dur = end - start;
        const n = Math.max(1, Math.min(4, Math.floor(dur / 3)));
        let rate = 0, base = 0;
        for (let i = 0; i < n; i++) {
            const a = dur > 3 ? start + (dur - 3) * (i + 0.5) / n : start, b = Math.min(end, a + 3);
            const r = await V.convertVideo(vSrc, Object.assign({}, o, { start: a, end: b }), { progress: (p, f) => progress("Estimating " + (i + 1) + "/" + n, f), cancelled: () => cancelFlag });
            base = new Blob([r.main]).size;
            rate += new Blob([r.data]).size / (b - a);
        }
        const total = base + rate / n * dur;
        $("vEst").textContent = `Estimated output: about ${V.fmtSize(total)} (${V.fmtSize(rate / n)} per second)`;
        log($("vEst").textContent, total > 4 * 1048576 ? "warn" : "ok");
        progress("Estimate ready", 1);
    } catch (e) { log("ERROR: " + e.message, "error"); }
    setBusy(false);
};

// ───────── audio conversion ─────────
$("aGo").onclick = async () => {
    if (busy || !aSrc) return;
    stopPreview(); setBusy(true); cancelFlag = false;
    log("──────────");
    try {
        const o = Object.assign({ start: +$("aStart").value || 0, end: $("aEnd").value ? +$("aEnd").value : null,
            namespace: aName(), autoplay: $("aAuto").checked, loop: $("aLoop").checked, sourceName: aSrc.file.name }, audioOpts(radio("aAud")));
        const res = await V.convertAudioOnly(aSrc, o, cbs());
        const ap = V.audioPreview(res.opts, res.audio);
        showResult({ kind: "audio", main: res.main, data: res.data, name: aSrc.name.replace(/[^A-Za-z0-9 _-]/g, "") || "audio",
            res, audioPreview: ap, wave: waveOf(ap.samples), duration: res.duration });
        showCanvas(320, 120); drawWave(vctx, 320, 120, result.wave, 0);
        $("frameCounter").textContent = `${res.duration.toFixed(1)} s`;
        $("playBtn").disabled = $("restartBtn").disabled = false;
        $("pvInfo").textContent = res.audio.txt;
        log(`✔ Done. In your game call ${res.ns}.play() (or play(true) to loop) and ${res.ns}.stop().`, "ok");
        progress("✔ Complete", 1);
    } catch (e) { log("ERROR: " + e.message, "error"); progress("Error", 0); }
    setBusy(false);
};

// ───────── image tab ─────────
wireDrop($("iDrop"), $("iFile"), (file) => {
    const img = new Image();
    img.onload = () => { iImg = img; iImg.fileName = file.name.replace(/\.[^.]+$/, ""); $("iInfo").textContent = `${img.width}×${img.height}`; setBusy(false); log("Loaded " + file.name, "ok"); };
    img.src = URL.createObjectURL(file);
});
$("iGo").onclick = () => {
    if (!iImg) return;
    stopPreview();
    let w = iImg.width, h = iImg.height;
    const mode = radio("iSize");
    if (mode === "fit") { const k = Math.min(160 / w, 120 / h); w = Math.max(1, Math.round(w * k)); h = Math.max(1, Math.round(h * k)); }
    else if (mode === "stretch") { w = 160; h = 120; }
    else if (mode === "custom") { w = Math.max(1, +$("iCW").value || 1); h = Math.max(1, +$("iCH").value || 1); }
    const c = document.createElement("canvas"); c.width = w; c.height = h;
    const ctx = c.getContext("2d"); ctx.imageSmoothingQuality = "high"; ctx.drawImage(iImg, 0, 0, w, h);
    const d = ctx.getImageData(0, 0, w, h).data, n = w * h;
    const lab = V.rgbToOklab(d, n, 4);
    let pal, usable = new Array(16).fill(true);
    const adaptive = radio("iPal") === "adaptive";
    if (adaptive) {
        const k = Math.max(1, Math.min(15, +$("iColours").value || 15)), pts = [];
        for (let i = 0; i < n; i++) if (d[4 * i + 3] >= 128) pts.push(lab[3 * i], lab[3 * i + 1], lab[3 * i + 2]);
        pal = V.DEFAULT_PALETTE.slice();
        if (pts.length) {
            const Cc = V.kmeans(Float32Array.from(pts), pts.length / 3, k);
            for (let i = 0; i < k; i++) pal.set(V.oklabToRgb(Cc[3 * i], Cc[3 * i + 1], Cc[3 * i + 2]), 3 * (i + 1));
            for (let i = k + 1; i < 16; i++) usable[i] = false;
        }
    } else pal = V.DEFAULT_PALETTE.slice();
    usable[0] = false;
    const q = new V.Quantizer(pal, usable, w, h, 0, 0).quantize(lab, null);
    const rows = [], rgb = new Uint8Array(n * 3);
    for (let y = 0; y < h; y++) {
        let r = "";
        for (let x = 0; x < w; x++) {
            const i = y * w + x, transparent = d[4 * i + 3] < 128, v = transparent ? 0 : q[i];
            r += (transparent ? "." : v.toString(16)) + (x < w - 1 ? " " : "");
            const cc = transparent ? [0, 0, 0] : [pal[3 * v], pal[3 * v + 1], pal[3 * v + 2]];
            rgb.set(cc, 3 * i);
        }
        rows.push("    " + r);
    }
    const name = (iImg.fileName.replace(/[^A-Za-z0-9_]/g, "") || "picture").replace(/^[0-9]/, "_$&");
    let code = `// ${w}×${h} image generated by VTMC v3\n`;
    if (adaptive) code += `// This image uses its own colours: image.setPalette changes the whole game's palette.\nimage.setPalette(hex\`${Array.from(pal, b => b.toString(16).padStart(2, "0")).join("")}\`)\n`;
    code += `let ${name} = img\`\n${rows.join("\n")}\n\`\n`;
    code += `// e.g.  let mySprite = sprites.create(${name}, SpriteKind.Player)\n`;
    showResult({ kind: "image", main: code, data: "", name });
    showCanvas(w, h); drawRgb(rgb, w, h);
    $("playBtn").disabled = $("restartBtn").disabled = true;
    $("pvInfo").textContent = `${w}×${h} image`;
    $("frameCounter").textContent = `${w}×${h}`;
    log(`✔ Image converted (${w}×${h}).`, "ok");
};
setBusy(false);
log("Ready. Drop a video, an audio file or an image in the tabs on the left.", "info");
