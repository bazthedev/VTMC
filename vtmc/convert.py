"""The conversion pipelines: video file -> MakeCode Arcade video player, and audio file ->
MakeCode sound. Output format follows the file extension:
    .ts / .txt   one TypeScript file to paste into the JavaScript tab
    .png         a Magic PNG project (drag onto the MakeCode editor; opens in the emulator)
    .uf2         a source-embedded UF2 project (imports into the editor)
"""
import copy
import math
import os
import shutil
import tempfile
import time
from dataclasses import dataclass
from fractions import Fraction

import numpy as np

from . import audio_codec as ac_mod
from . import audio_pcm, colour, lms_codec, media, pack, project, rc_video, tsgen, video_codec

SCREEN_W, SCREEN_H = 160, 120
MAX_CUSTOM_W, MAX_CUSTOM_H = 640, 480
MAX_FPS = 60


@dataclass
class Settings:
    fps: Fraction = None          # None = source rate, capped at 30 (up to 60 if chosen)
    size: str = "fit"             # fit (letterbox) | fill (crop) | stretch | custom
    scale: float = 1.0            # fit/fill/stretch: video box = scale * 160x120
    custom_w: int = 160           # custom: exact picture size; above 160x120 the game's
                                  # screen size is changed with userconfig (max 640x480)
    custom_h: int = 120
    palette: str = "scene"        # scene | global | fixed
    colours: int = 16             # adaptive palette size (2..16); fewer = smaller output
    dither: float = 0.0           # 0..1 ordered dithering strength
    stability: float = 0.03       # colour hysteresis (Oklab distance)
    audio: bool = True
    audio_mode: str = "pcm"       # pcm (sampled recording, simulator) | synth (sine tones)
    pcm_quality: str = "standard" # high | standard | small | tiny (see audio_pcm.PRESETS)
    slots: int = 16               # synth: simultaneous sine channels (4..16)
    hop_ms: int = 20              # synth: time step
    chunk_s: float = 2.0          # synth: queued in chunks of this length
    seg_s: float = 2.0            # video data string per this many seconds
    start: float = 0.0
    end: float = None
    loop: bool = True
    preview: bool = False         # also write <output>_preview.mp4 (.wav for audio)
    motion: bool = True           # block motion compensation
    namespace: str = "vtmcAudio"  # audio-only: name of the generated namespace
    autoplay: bool = True         # audio-only: start playing when the game starts


def compute_layout(info, s):
    """Returns (vw, vh, x0, y0, crop, screen_w, screen_h)."""
    sar = float(info.sample_aspect)
    aspect = info.width * sar / info.height
    crop = None
    sw, sh = SCREEN_W, SCREEN_H
    if s.size == "custom":
        vw = max(2, min(MAX_CUSTOM_W, int(s.custom_w)))
        vh = max(2, min(MAX_CUSTOM_H, int(s.custom_h)))
        if vw > SCREEN_W or vh > SCREEN_H:
            sw, sh = vw, vh          # bigger than the default screen: resize the screen itself
    else:
        bw = max(8, int(round(SCREEN_W * s.scale)))
        bh = max(8, int(round(SCREEN_H * s.scale)))
        if s.size == "stretch":
            vw, vh = bw, bh
        elif s.size == "fill":
            vw, vh = bw, bh
            target = bw / bh
            if aspect > target:
                cw = int(round(info.height * target / sar)) // 2 * 2
                crop = ((info.width - cw) // 2 // 2 * 2, 0, cw, info.height)
            else:
                ch = int(round(info.width * sar / target)) // 2 * 2
                crop = (0, (info.height - ch) // 2 // 2 * 2, info.width, ch)
        else:
            if aspect > bw / bh:
                vw, vh = bw, max(2, int(round(bw / aspect)))
            else:
                vw, vh = max(2, int(round(bh * aspect))), bh
    return vw, vh, (sw - vw) // 2, (sh - vh) // 2, crop, sw, sh


def userconfig_block(sw, sh):
    if (sw, sh) == (SCREEN_W, SCREEN_H):
        return ""
    return ("\n// Custom screen size for this video (default is 160x120). It works in the browser\n"
            "// simulator; most Arcade hardware can only show 160x120.\n"
            "namespace userconfig {\n"
            f"    export const ARCADE_SCREEN_WIDTH = {sw}\n"
            f"    export const ARCADE_SCREEN_HEIGHT = {sh}\n"
            "}\n")


def _fmt_size(b):
    return f"{b / 1024:.1f} KB" if b < 1024 * 1024 else f"{b / 1024 / 1024:.2f} MB"


def _lit(texts):
    return ",\n".join("        `\n" + t + "`" for t in texts)


def encode_audio(path, s, start, end, dur, log, progress):
    """Returns a dict with the audio data and template values (or no data if none)."""
    res = {"texts": [], "pcm": None, "points": 0, "txt": "none", "raw": None,
           "chunk": max(1, int(round(s.chunk_s * 1000 / s.hop_ms))), "synth_slots": 0}
    progress("Reading audio", 0)
    if s.audio_mode == "pcm":
        rate, bits = audio_pcm.PRESETS[s.pcm_quality]
        pcm = media.read_audio(path, rate, start, end, log=log)
        if pcm is not None and len(pcm):
            x = audio_pcm.prepare(pcm, rate)
            chunks, L, ov, n = audio_pcm.encode(x, rate, bits,
                                                progress=lambda f: progress("Compressing audio", f))
            res["texts"] = [pack.to_text_raw(c) for c in chunks]
            res["pcm"] = (rate, bits, L, ov, n)
            res["raw"] = pcm
            res["txt"] = f"sampled, {rate} Hz, {bits}-bit LMS codec (plays in the browser simulator)"
            log(f"Audio: sampled {rate} Hz {bits}-bit, {sum(map(len, chunks))} bytes -> "
                f"{sum(len(t) for t in res['texts'])} chars of text")
    else:
        pcm = media.read_audio(path, 22050, start, end, log=log)
        if pcm is not None and len(pcm):
            points = int(math.ceil(dur * 1000 / s.hop_ms)) + 1
            F, A = ac_mod.analyze(pcm, 22050, s.hop_ms, points, s.slots,
                                  progress=lambda f: progress("Analysing audio", f))
            fq, acodes = ac_mod.quantize(F, A)
            chunks = ac_mod.encode_chunks(fq, acodes, res["chunk"])
            res["texts"] = [pack.to_text(c) for c in chunks]
            res["points"] = points
            res["synth_slots"] = s.slots
            res["raw"] = pcm
            res["txt"] = f"{s.slots} sine channels, {s.hop_ms} ms steps"
            log(f"Audio: {points} steps x {s.slots} channels, {sum(map(len, chunks))} bytes -> "
                f"{sum(len(t) for t in res['texts'])} chars of text")
    if not res["texts"]:
        log("Audio: could not decode the audio track - the output will be silent")
    return res


def _audio_values(s, a):
    pcm = a["pcm"]
    return dict(
        HOP=s.hop_ms, CHUNK=a["chunk"], SLOTS=a["synth_slots"], POINTS=a["points"],
        VT=", ".join(str(v) for v in ac_mod.vol_table()),
        PCM_RATE=pcm[0] if pcm else 8000, PCM_BITS=pcm[1] if pcm else 4,
        PCM_L=pcm[2] if pcm else 1, PCM_OV=pcm[3] if pcm else 1, PCM_N=pcm[4] if pcm else 0,
        PCM_GAIN="0.9",
        PCM_DQ=", ".join(str(v) for row in lms_codec.dequant_table(pcm[1] if pcm else 4) for v in row),
        AUDIO_TXT=a["txt"], AUDIO_DATA=_lit(a["texts"]))


def _audio_ms(s, a):
    if a["pcm"]:
        return a["pcm"][4] * 1000.0 / a["pcm"][0]
    return a["points"] * s.hop_ms


def _preview_wav(path, s, a):
    if a["pcm"]:
        rate, bits, L, ov, n = a["pcm"]
        y = audio_pcm.render([pack.from_text_raw(t) for t in a["texts"]], L, ov, n, bits)
        ac_mod.write_wav(path, y * 0.9, rate)
        return True
    if a["texts"]:
        cf, ca = ac_mod.decode_chunks([pack.from_text(t) for t in a["texts"]], s.slots)
        ac_mod.write_wav(path, ac_mod.synthesize(cf, ca, s.hop_ms, a["chunk"]), 44100)
        return True
    return False


_VIDEO_KEYS = {"SOURCE", "VW", "VH", "VX", "VY", "FPS", "FPS_TXT", "NFRAMES", "DUR_TXT", "PAL_TXT",
               "USERCONFIG", "SEG", "TOTAL_MS", "LOOP", "CTX", "VIDEO_DATA"}
_AUDIO_KEYS = {"HOP", "CHUNK", "SLOTS", "POINTS", "VT", "PCM_RATE", "PCM_BITS", "PCM_L", "PCM_OV", "PCM_N",
               "PCM_GAIN", "PCM_DQ", "AUDIO_TXT", "AUDIO_DATA"}


def _check_template(kind, s):
    """Checks that every value the template needs is produced below, before any slow work."""
    keys = set(_AUDIO_KEYS) | ({"NS", "DUR_TXT", "TOTAL_MS", "LOOP", "SOURCE"} if kind == "audio" else _VIDEO_KEYS)
    tsgen.check(kind, keys)


def write_output(out_path, main_code, data_code, cover_rgb, log):
    """Writes .ts (single file), .png or .uf2 depending on the extension. Returns bytes."""
    ext = os.path.splitext(out_path)[1].lower()
    name = os.path.splitext(os.path.basename(out_path))[0] or "video"
    if ext in (".png", ".uf2"):
        files = project.project_files(name, main_code, data_code, "Generated by VTMC v3")
        if ext == ".png":
            project.write_png(out_path, files, cover_rgb)
        else:
            project.write_uf2(out_path, files)
        code_bytes = len((main_code + data_code).encode("utf-8"))
        log(f"Project code: {_fmt_size(code_bytes)} (main.ts + vtmc-data.ts)")
    else:
        with open(out_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(tsgen.single_file(main_code, data_code))
    size = os.path.getsize(out_path)
    log(f"Wrote {out_path} ({_fmt_size(size)})")
    return size


def convert(video_path, out_path, s=None, progress=None, log=None, cancel=None):
    """progress(phase_text, fraction 0..1); log(text). Returns a stats dict."""
    s = s or Settings()
    progress = progress or (lambda ph, f: None)
    log = log or (lambda m: None)

    def check():
        if cancel is not None and cancel():
            raise RuntimeError("Cancelled")

    t_start = time.time()
    info = media.probe(video_path)
    if not info.width:
        raise RuntimeError("This file has no video - use the audio converter for audio files")
    start = max(0.0, s.start or 0.0)
    end = min(info.duration, s.end) if s.end else info.duration
    if end <= start:
        raise RuntimeError("End time must be after start time")
    dur = end - start
    fps = Fraction(s.fps) if s.fps else min(info.fps, Fraction(30))
    fps = min(fps, Fraction(MAX_FPS))
    vw, vh, x0, y0, crop, sw, sh = compute_layout(info, s)
    letterbox = vw < sw or vh < sh
    log(f"Source: {info.width}x{info.height} @ {float(info.fps):.3f} fps, {info.duration:.2f}s, "
        f"matrix {info.color_matrix or 'untagged'}, audio: {'yes' if info.has_audio else 'no'}")
    log(f"Output: {vw}x{vh} at ({x0},{y0}), {float(fps):.3f} fps, {dur:.2f}s, palette {s.palette}")
    if vw * vh > 320 * 240:
        log("Warning: pictures bigger than 320x240 may not decode fast enough to play in real time "
            "(lower the frame rate or the size if playback lags).")
    if (sw, sh) != (SCREEN_W, SCREEN_H):
        log(f"Screen: {sw}x{sh} (set with userconfig in the generated code; browser simulator only, "
            f"and bigger pictures make bigger, slower files)")
    if fps > 50:
        log("Note: MakeCode Arcade draws at most ~50 screens per second (20 ms per frame), so "
            "above that some frames are never shown; timing stays exact.")

    _check_template("video", s)

    # frame cache next to the output file (the system drive may be short of space)
    tmpdir = tempfile.mkdtemp(prefix=".vtmc_tmp_", dir=os.path.dirname(os.path.abspath(out_path)) or ".")
    mm = None
    try:
        # ---- 1. decode frames once into a temporary memory-mapped file ----
        n_est = int(math.ceil(dur * float(fps))) + 4
        mm = np.lib.format.open_memmap(os.path.join(tmpdir, "frames.npy"), "w+", np.uint8,
                                       (n_est, vh, vw, 3))
        hists, samples = [], []
        rng = np.random.default_rng(11)
        T = 0
        for fr in media.read_frames(video_path, info, fps, vw, vh, crop, start, end):
            if T >= n_est:
                break
            mm[T] = fr
            lab = colour.rgb_to_oklab(fr.reshape(-1, 3))
            hists.append(colour.lab_hist(lab))
            samples.append(lab[rng.choice(len(lab), min(len(lab), 400), replace=False)])
            T += 1
            if T % 20 == 0:
                progress("Reading frames", min(1.0, T / n_est))
                check()
        if T == 0:
            raise RuntimeError("No frames could be read from the video")
        log(f"Read {T} frames")

        # ---- 2. palettes ----
        progress("Building palettes", 0)
        plans = colour.plan_palettes(hists, samples, s.palette, letterbox and s.palette != "fixed",
                                     progress=lambda f: progress("Building palettes", f),
                                     colours=s.colours)
        log(f"Palettes: {len(plans)} ({s.palette})")
        check()

        # ---- 3. quantise + encode frames ----
        seg = max(1, int(round(s.seg_s * float(fps))))
        enc = rc_video.Encoder()
        video_texts = []
        raw_video = 0
        prev = np.zeros(vw * vh, np.uint8)
        q = None
        plan_i = 0
        for t in range(T):
            palette = None
            fresh = False
            if plan_i < len(plans) and plans[plan_i][0] == t:
                _, pal, usable = plans[plan_i]
                q = colour.Quantizer(pal, usable, vw, vh, s.dither, s.stability)
                palette = pal.astype(np.uint8).tobytes()
                plan_i += 1
                fresh = True
            lab = colour.rgb_to_oklab(np.asarray(mm[t]).reshape(-1, 3))
            pred = prev
            vecs = None
            if s.motion and t > 0:
                rough = q.quantize(lab, None)
                vecs, pred2d = video_codec.motion_search(rough.reshape(vh, vw), prev.reshape(vh, vw))
                if vecs:
                    pred = pred2d.reshape(-1)
            idx = q.quantize(lab, None if fresh else pred)
            rc_video.encode_frame(enc, idx, pred, vw, palette, vecs)
            prev = idx
            if (t + 1) % seg == 0 or t == T - 1:
                blob = enc.finish()
                raw_video += len(blob)
                video_texts.append(pack.to_text_raw(blob))
            if t % 20 == 0:
                progress("Encoding frames", t / T)
                check()
        log(f"Video: {raw_video} bytes ({raw_video / T:.0f} bytes/frame) -> "
            f"{sum(len(x) for x in video_texts)} chars of text")
        check()

        # ---- 4. audio ----
        a = {"texts": [], "pcm": None, "points": 0, "txt": "none", "raw": None,
             "chunk": max(1, int(round(s.chunk_s * 1000 / s.hop_ms))), "synth_slots": 0}
        if s.audio and info.has_audio:
            a = encode_audio(video_path, s, start, end, dur, log, progress)
        check()

        # ---- 5. write ----
        total_ms = max(T * 1000.0 / float(fps), _audio_ms(s, a))
        values = dict(
            SOURCE=os.path.basename(video_path).replace("\n", " "),
            VW=vw, VH=vh, VX=x0, VY=y0,
            FPS=repr(float(fps)), FPS_TXT=f"{float(fps):.3f}".rstrip("0").rstrip("."),
            NFRAMES=T, DUR_TXT=f"{T / float(fps):.2f}", PAL_TXT=s.palette,
            USERCONFIG=userconfig_block(sw, sh),
            SEG=seg, TOTAL_MS=int(math.ceil(total_ms)), LOOP="true" if s.loop else "false",
            CTX="\n".join(f"    const C_{k} = {v}" for k, v in rc_video.C.items())
                + f"\n    const NCTX = {rc_video.NCTX}\n    const LENSZ = {rc_video.LENSZ}"
                + f"\n    const KMAX = {rc_video.KMAX}\n    const LMB = {rc_video.LMB}",
            VIDEO_DATA=_lit(video_texts))
        values.update(_audio_values(s, a))
        main_code, data_code = tsgen.assemble("video", values)
        frames_iter = None
        cover = None
        if os.path.splitext(out_path)[1].lower() == ".png":
            for i, fr in enumerate(render_frames(video_texts, vw, vh, x0, y0, T, seg, sw, sh)):
                if i >= T // 3:
                    cover = project.cover_from_screen(fr)
                    break
        size = write_output(out_path, main_code, data_code, cover, log)

        # ---- 6. optional preview, decoded from the generated data ----
        preview_path = None
        if s.preview:
            progress("Writing preview", 0)
            preview_path = os.path.splitext(out_path)[0] + "_preview.mp4"
            wav = os.path.join(tmpdir, "preview.wav")
            has = _preview_wav(wav, s, a)
            media.encode_preview(preview_path, render_frames(video_texts, vw, vh, x0, y0, T, seg, sw, sh),
                                 sw, sh, fps, wav if has else None, scale=max(1, 640 // sw))
            log(f"Preview: {preview_path}")
        progress("Done", 1.0)
        return {"frames": T, "fps": float(fps), "width": vw, "height": vh, "screen": (sw, sh), "palettes": len(plans),
                "ts_bytes": size, "ts_size": _fmt_size(size), "seconds": time.time() - t_start,
                "preview": preview_path}
    finally:
        del mm
        shutil.rmtree(tmpdir, ignore_errors=True)


def convert_audio(audio_path, out_path, s=None, progress=None, log=None, cancel=None):
    """Audio (or the soundtrack of a video) -> a MakeCode sound with play()/stop()."""
    s = s or Settings()
    progress = progress or (lambda ph, f: None)
    log = log or (lambda m: None)
    t_start = time.time()
    info = media.probe(audio_path)
    if not info.has_audio:
        raise RuntimeError("The file has no audio track")
    start = max(0.0, s.start or 0.0)
    end = min(info.duration, s.end) if s.end else info.duration
    if end <= start:
        raise RuntimeError("End time must be after start time")
    dur = end - start
    log(f"Source: {info.duration:.2f}s of audio; converting {dur:.2f}s")
    _check_template("audio", s)
    a = encode_audio(audio_path, s, start, end, dur, log, progress)
    if not a["texts"]:
        raise RuntimeError("The audio could not be decoded")
    ns = "".join(ch for ch in (s.namespace or "vtmcAudio") if ch.isalnum() or ch == "_") or "vtmcAudio"
    if ns[0].isdigit():
        ns = "_" + ns
    values = dict(SOURCE=os.path.basename(audio_path).replace("\n", " "), NS=ns,
                  DUR_TXT=f"{_audio_ms(s, a) / 1000:.2f}", TOTAL_MS=int(math.ceil(_audio_ms(s, a))),
                  LOOP="true" if s.loop else "false")
    values.update(_audio_values(s, a))
    main_code, data_code = tsgen.assemble("audio", values, autoplay=s.autoplay)
    cover = None
    if os.path.splitext(out_path)[1].lower() == ".png":
        cover = project.audio_cover(a["raw"], os.path.basename(audio_path))
    size = write_output(out_path, main_code, data_code, cover, log)
    preview_path = None
    if s.preview:
        preview_path = os.path.splitext(out_path)[0] + "_preview.wav"
        _preview_wav(preview_path, s, a)
        log(f"Preview: {preview_path}")
    progress("Done", 1.0)
    return {"ts_bytes": size, "ts_size": _fmt_size(size), "seconds": time.time() - t_start,
            "duration": dur, "preview": preview_path}


def render_frames(video_texts, vw, vh, x0, y0, T, seg, sw=SCREEN_W, sh=SCREEN_H):
    """Decodes the packed video exactly as the MakeCode player does and yields RGB screens."""
    pal = colour.DEFAULT_PALETTE.copy()
    img = np.zeros(vw * vh, np.uint8)
    screen = np.zeros((sh, sw), np.uint8)
    dec = rc_video.Decoder()
    n = 0
    for text in video_texts:
        dec.start(pack.from_text_raw(text))
        for _ in range(seg):
            if n >= T:
                break
            p = rc_video.decode_frame(dec, img, vw)
            if p is not None:
                pal = np.frombuffer(p, np.uint8).reshape(16, 3)
            screen[y0:y0 + vh, x0:x0 + vw] = img.reshape(vh, vw)
            n += 1
            yield pal[screen]


def estimate(video_path, s=None, slices=8, slice_s=3.0, progress=None, cancel=None, audio_only=False):
    """Estimates the output size (as a .ts file) by converting a few short slices spread over
    the input. Returns dict(total_bytes, per_second, duration)."""
    s = copy.deepcopy(s or Settings())
    info = media.probe(video_path)
    start = max(0.0, s.start or 0.0)
    end = min(info.duration, s.end) if s.end else info.duration
    dur = end - start
    n = max(1, min(slices, int(dur // slice_s)))
    tmpdir = tempfile.mkdtemp(prefix="vtmc_est_")
    base = None
    total_rate = 0.0
    marker = "namespace " + ("vtmcAudioData" if audio_only else "vtmcData")
    try:
        for i in range(n):
            a = start + (dur - slice_s) * (i + 0.5) / n if dur > slice_s else start
            b = min(end, a + slice_s)
            sub = copy.deepcopy(s)
            sub.start, sub.end, sub.preview = a, b, False
            sub.namespace = "vtmcAudio"
            out = os.path.join(tmpdir, f"s{i}.ts")
            st = (convert_audio if audio_only else convert)(video_path, out, sub, cancel=cancel)
            if base is None:   # size of the player code itself (no data)
                txt = open(out, encoding="utf-8").read()
                base = len(txt.split(marker)[0].encode("utf-8")) + 200
            total_rate += (st["ts_bytes"] - base) / (b - a)
            if progress:
                progress("Estimating", (i + 1) / n)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)
    rate = total_rate / n
    return {"total_bytes": int(base + rate * dur), "per_second": rate, "duration": dur}
