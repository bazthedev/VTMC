"""Reading video frames and audio with ffmpeg (bundled by the imageio-ffmpeg package).

Frames come out already resampled to the requested frame rate (ffmpeg's fps filter picks the
source frame for each output time n / fps, so playback speed is exact) and scaled with area
averaging, which avoids the aliasing of nearest-neighbour downscaling. The YUV->RGB matrix is
chosen from the stream's tags (BT.709 for HD), which matters for colour accuracy.
"""
import re
import subprocess
from dataclasses import dataclass
from fractions import Fraction

import numpy as np

try:
    import imageio_ffmpeg
except ImportError:  # pragma: no cover
    imageio_ffmpeg = None


def ffmpeg_exe():
    if imageio_ffmpeg is None:
        raise RuntimeError("The imageio-ffmpeg package is missing: pip install imageio-ffmpeg")
    return imageio_ffmpeg.get_ffmpeg_exe()


_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class MediaInfo:
    duration: float          # seconds
    width: int
    height: int
    fps: Fraction
    has_audio: bool
    color_matrix: str        # e.g. "bt709", "" if untagged
    sample_aspect: Fraction  # pixel aspect ratio


def probe(path):
    """Parses ffmpeg's banner (imageio-ffmpeg ships ffmpeg but not ffprobe)."""
    proc = subprocess.run([ffmpeg_exe(), "-hide_banner", "-i", path],
                          capture_output=True, text=True, errors="replace",
                          creationflags=_NO_WINDOW)
    txt = proc.stderr
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", txt)
    if not m:
        raise RuntimeError("Could not read the video (is it a video file?)")
    duration = int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))
    vline = next((l for l in txt.splitlines() if re.search(r"Stream #.*Video:", l)
                  and "attached pic" not in l), None)
    has_audio = bool(re.search(r"Stream #.*Audio:", txt))
    if vline is None:
        if not has_audio:
            raise RuntimeError("The file has no video or audio stream")
        return MediaInfo(duration, 0, 0, Fraction(30), True, "", Fraction(1))
    sm = re.search(r",\s*(\d{2,5})x(\d{2,5})", vline)
    width, height = int(sm.group(1)), int(sm.group(2))
    fm = re.search(r"([\d.]+)\s*fps", vline) or re.search(r"([\d.]+)\s*tbr", vline)
    fps = Fraction(fm.group(1)).limit_denominator(1001) if fm else Fraction(30)
    for nominal, exact in ((29.97, Fraction(30000, 1001)), (23.976, Fraction(24000, 1001)),
                           (59.94, Fraction(60000, 1001))):
        if abs(float(fps) - nominal) < 0.005:
            fps = exact
    cm = ""
    head = vline.split("Video:")[1]
    for tag in ("bt709", "bt470bg", "smpte170m", "bt2020nc", "bt2020"):
        if tag in head:
            cm = tag
            break
    sar = Fraction(1)
    am = re.search(r"SAR (\d+):(\d+)", vline)
    if am and int(am.group(1)) and int(am.group(2)):
        sar = Fraction(int(am.group(1)), int(am.group(2)))
    return MediaInfo(duration, width, height, fps, has_audio, cm, sar)


def _matrix_for(info):
    # Untagged HD video is almost always BT.709 and untagged SD BT.601. Getting this wrong
    # shifts every colour (greens and reds especially).
    if info.color_matrix == "bt709":
        return "bt709"
    if info.color_matrix in ("bt470bg", "smpte170m"):
        return "bt601"
    if info.color_matrix.startswith("bt2020"):
        return "bt2020"
    return "bt709" if info.height >= 720 else "bt601"


def read_frames(path, info, fps, out_w, out_h, crop=None, start=0.0, end=None):
    """Yields uint8 arrays (out_h, out_w, 3) in sRGB, one per output frame time n / fps.

    crop = (x, y, w, h) in source pixels, applied before scaling."""
    filters = [f"fps={fps.numerator}/{fps.denominator}"]
    if crop:
        x, y, w, h = crop
        filters.append(f"crop={w}:{h}:{x}:{y}")
    m = _matrix_for(info)
    filters.append(f"scale={out_w}:{out_h}:flags=area+accurate_rnd+full_chroma_int"
                   f":in_color_matrix={m}:in_range=auto:out_range=full")
    filters.append("format=rgb24")
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error"]
    if start > 0:
        cmd += ["-ss", f"{start:.3f}"]
    cmd += ["-i", path]
    if end is not None:
        cmd += ["-t", f"{max(0.0, end - start):.3f}"]
    cmd += ["-an", "-vf", ",".join(filters), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=_NO_WINDOW)
    size = out_w * out_h * 3
    try:
        while True:
            buf = proc.stdout.read(size)
            if len(buf) < size:
                break
            yield np.frombuffer(buf, np.uint8).reshape(out_h, out_w, 3)
    finally:
        proc.stdout.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        proc.wait()
        if proc.returncode not in (0, None) and err.strip():
            raise RuntimeError("ffmpeg: " + err.strip().splitlines()[-1])


def _run_audio(cmd, chunk=1 << 20):
    """Runs ffmpeg and collects raw float32 output, keeping whatever was decoded even if
    ffmpeg exits with an error (damaged packets near the end of downloaded files often make
    it report failure after decoding nearly everything)."""
    import tempfile, threading
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=_NO_WINDOW)
    err_lines = []

    def pump_err():
        for line in proc.stderr:
            err_lines.append(line.decode("utf-8", "replace").rstrip())
            del err_lines[:-20]
    th = threading.Thread(target=pump_err, daemon=True)
    th.start()
    parts = []
    while True:
        b = proc.stdout.read(chunk)
        if not b:
            break
        parts.append(b)
    proc.wait()
    th.join(timeout=5)
    data = b"".join(parts)
    data = data[:len(data) // 4 * 4]
    return np.frombuffer(data, np.float32).copy(), proc.returncode, "\n".join(err_lines[-5:])


def read_audio(path, sample_rate=22050, start=0.0, end=None, log=None):
    """Returns the audio track as mono float32 at sample_rate, or None if there is none.

    Tries several ffmpeg command variants and accepts partial output (padded with silence to
    the expected length, so sync is kept). `log` receives warnings."""
    log = log or (lambda m: None)
    base = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-nostdin"]
    if start > 0:
        base += ["-ss", f"{start:.3f}"]
    tail_t = ["-t", f"{max(0.0, end - start):.3f}"] if end is not None else []
    out_fmt = ["-vn", "-sn", "-dn", "-ac", "1", "-ar", str(sample_rate), "-f", "f32le", "-"]
    variants = [
        ("default", ["-i", path] + tail_t + ["-map", "0:a:0?", "-af", "aresample=async=1:first_pts=0"] + out_fmt),
        ("plain", ["-i", path] + tail_t + ["-map", "0:a:0?"] + out_fmt),
        ("tolerant", ["-err_detect", "ignore_err", "-fflags", "+discardcorrupt+genpts", "-i", path]
         + tail_t + ["-map", "0:a:0?"] + out_fmt),
    ]
    expected = None
    if end is not None:
        expected = int(round((end - start) * sample_rate))
    best = None
    for name, args in variants:
        try:
            x, rc, err = _run_audio(base + args)
        except OSError as e:
            log(f"Audio: ffmpeg could not start ({e})")
            return None
        if rc != 0 and err:
            log(f"Audio: ffmpeg ({name}) reported: {err.splitlines()[-1]}")
        if best is None or len(x) > len(best):
            best = x
        if len(x) and (expected is None or len(x) >= 0.98 * expected):
            break
    if best is None or len(best) < sample_rate // 10:
        return None
    if expected and len(best) < expected:
        missing = (expected - len(best)) / sample_rate
        if missing > 0.5:
            log(f"Audio: only {len(best) / sample_rate:.1f} s of {expected / sample_rate:.1f} s could be "
                f"decoded; the rest will be silent")
        best = np.concatenate([best, np.zeros(expected - len(best), np.float32)])
    return best


def encode_preview(path, frames_rgb_iter, w, h, fps, wav_path=None, scale=4):
    """Writes an MP4 preview from RGB frames (h, w, 3) plus an optional WAV file."""
    cmd = [ffmpeg_exe(), "-hide_banner", "-loglevel", "error", "-y",
           "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
           "-framerate", f"{fps.numerator}/{fps.denominator}", "-i", "-"]
    if wav_path:
        cmd += ["-i", wav_path]
    cmd += ["-vf", f"scale={w * scale}:{h * scale}:flags=neighbor", "-c:v", "libx264",
            "-pix_fmt", "yuv444p", "-crf", "12", "-preset", "veryfast"]
    if wav_path:
        cmd += ["-c:a", "aac", "-b:a", "160k", "-shortest"]
    cmd += [path]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=subprocess.PIPE,
                            creationflags=_NO_WINDOW)
    try:
        for fr in frames_rgb_iter:
            proc.stdin.write(np.ascontiguousarray(fr, np.uint8).tobytes())
    finally:
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace")
        proc.wait()
    if proc.returncode != 0:
        raise RuntimeError("ffmpeg preview: " + err.strip()[-300:])
