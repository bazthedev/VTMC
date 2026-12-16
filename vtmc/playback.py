"""Loading and decoding VTMC v3 output files for playback on a PC (used by vtmc_player.py).

Accepts the .ts code (pasteable single file) and the .png / .uf2 projects. Everything needed to
decode is read from the file itself (decoder layout, audio tables), so files from any v3 build
play correctly.
"""
import json
import lzma
import re
import struct

import numpy as np

from . import audio_codec, colour, pack, rc_video

PNG_IMAGE_MAGIC = 0x59347A7D
SOURCE_MAGIC = b"\x41\x14\x0E\x2F\xB8\x2F\xA2\xBB"


class PlaybackError(Exception):
    pass


# ---------------------------------------------------------------- project files
def _lzma(data):
    return lzma.decompress(data, format=lzma.FORMAT_ALONE).decode("utf-8")


def _parse_project_text(text):
    text = text.strip()
    depth, in_str, esc, end = 0, False, False, -1
    for i, ch in enumerate(text):
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == '"':
                in_str = False
            continue
        if ch == '"':
            in_str = True
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                end = i + 1
                break
    first = json.loads(text[:end])
    rest = text[end:].strip()
    if rest:
        return json.loads(rest)
    if isinstance(first.get("source"), str):
        return json.loads(first["source"])
    raise PlaybackError("Unsupported MakeCode project format")


def _png_blob(path):
    from PIL import Image
    im = Image.open(path).convert("RGBA")
    w, h = im.size
    data = im.tobytes()
    bpp = (data[0] & 1) | ((data[1] & 1) << 1) | ((data[2] & 1) << 2)
    if not 0 < bpp <= 5:
        raise PlaybackError("This picture doesn't contain a MakeCode project")

    def decode(ptr, bits, length):
        out = bytearray(length)
        shift = idx = acc = 0
        mask = (1 << bits) - 1
        while idx < length:
            acc |= (data[ptr] & mask) << shift
            ptr += 1
            if (ptr & 3) == 3:
                ptr += 1
            shift += bits
            if shift >= 8:
                out[idx] = acc & 0xFF
                idx += 1
                acc >>= 8
                shift -= 8
        return ptr, bytes(out)

    ptr, header = decode(4, bpp, 36)
    magic, blob_len, added = struct.unpack_from("<3I", header)
    if magic != PNG_IMAGE_MAGIC:
        raise PlaybackError("This picture doesn't contain a MakeCode project")
    if added:
        orig = (h - added) * w
        first_len = (((orig - 1) * 3 * bpp) >> 3) - 36
        _, first = decode(ptr, bpp, first_len)
        _, second = decode(orig * 4, 8, blob_len - len(first))
        return first + second
    return decode(ptr, bpp, blob_len)[1]


def _uf2_source(path):
    data = open(path, "rb").read()
    blocks = []
    for off in range(0, len(data) - 511, 512):
        m0, m1, flags, addr, size = struct.unpack_from("<5I", data, off)
        if m0 != 0x0A324655 or m1 != 0x9E5D5157:
            raise PlaybackError("Not a UF2 file")
        blocks.append((addr, data[off + 32:off + 32 + size]))
    blocks.sort()
    blob, cur = bytearray(), blocks[0][0]
    for addr, payload in blocks:
        if addr > cur:
            blob += bytes(addr - cur)
        blob += payload
        cur = addr + len(payload)
    at = blob.find(SOURCE_MAGIC)
    if at < 0:
        raise PlaybackError("This UF2 has no MakeCode source in it")
    jl, tl = struct.unpack_from("<HI", blob, at + 8)
    hdr = json.loads(blob[at + 16:at + 16 + jl].decode("utf-8"))
    text = bytes(blob[at + 16 + jl:at + 16 + jl + tl])
    return _lzma(text) if hdr.get("compression") == "LZMA" else text.decode("utf-8")


def read_code(path):
    """Returns the TypeScript of a generated file (all .ts files of a project joined)."""
    low = path.lower()
    if low.endswith(".png"):
        files = _parse_project_text(_lzma(_png_blob(path)))
    elif low.endswith(".uf2"):
        files = _parse_project_text(_uf2_source(path))
    else:
        return open(path, encoding="utf-8").read()
    return "\n".join(v for k, v in files.items() if k.endswith(".ts"))


# ---------------------------------------------------------------- parsing
class Media:
    def __init__(self, code, name):
        self.name = name
        if "namespace vtmc" not in code and "PCM_N" not in code:
            if "img`" in code:
                raise PlaybackError("This file is from the original converter - open it with the old video_player.py")
            raise PlaybackError("This doesn't look like a file made by VTMC v3")
        self.code = code

        def num(n, default=None):
            m = re.search(r"const %s = (-?[\d.e+]+)" % n, code)
            if not m:
                if default is None:
                    raise PlaybackError(f"Missing constant {n}")
                return default
            return float(m.group(1))

        def strings(name):
            m = re.search(r"export const %s: string\[\] = \[(.*?)\n    \]" % name, code, re.S)
            return re.findall(r"`([^`]*)`", m.group(1)) if m else []

        self.kind = "video" if "export const VIDEO" in code else "audio"
        self.duration = num("TOTAL_MS") / 1000.0
        self.loop = bool(re.search(r"const LOOP = true", code))
        if self.kind == "video":
            self.W, self.H = int(num("W")), int(num("H"))
            self.X0, self.Y0 = int(num("X0")), int(num("Y0"))
            mw = re.search(r"ARCADE_SCREEN_WIDTH = (\d+)", code)
            mh = re.search(r"ARCADE_SCREEN_HEIGHT = (\d+)", code)
            self.SW, self.SH = (int(mw.group(1)), int(mh.group(1))) if mw and mh else (160, 120)
            self.fps, self.frames, self.seg = num("FPS"), int(num("FRAMES")), int(num("SEG"))
            self.video_texts = strings("VIDEO")
            self.ctx = {m.group(1): int(m.group(2)) for m in re.finditer(r"const C_(\w+) = (\d+)", code)}
            self.nctx = int(num("NCTX"))
            self.lensz = int(num("LENSZ"))
            self.kmax = int(num("KMAX", 15))          # files made before the 24-bit length code
            self.lmb = int(num("LMB", 16))
        self.audio_texts = strings("AUDIO")
        self.pcm_n = int(num("PCM_N", 0))
        self.slots = int(num("SLOTS", 0))
        self.audio_mode = "pcm" if self.pcm_n > 0 and self.audio_texts else ("synth" if self.slots and self.audio_texts else None)
        if self.audio_mode == "pcm":
            self.pcm_rate, self.pcm_bits = int(num("PCM_RATE")), int(num("PCM_BITS"))
            self.pcm_l, self.pcm_ov = int(num("PCM_L")), int(num("PCM_OV"))
            self.pcm_gain = num("PCM_GAIN", 0.9)
            dq = [int(v) for v in re.search(r"const DQ = \[([^\]]*)\]", code).group(1).split(",")]
            levels = 1 << self.pcm_bits
            self.dq = [dq[i:i + levels] for i in range(0, len(dq), levels)]
        elif self.audio_mode == "synth":
            self.hop, self.chunk, self.points = int(num("HOP")), int(num("CHUNK")), int(num("POINTS"))


def load(path):
    import os
    return Media(read_code(path), os.path.splitext(os.path.basename(path))[0])


# ---------------------------------------------------------------- video
class VideoDecoder:
    """Sequential decoder with snapshots at every data segment, so seeking is quick."""

    def __init__(self, media):
        self.m = media
        self.snaps = {}
        self.reset()

    def _layout(self):
        m = self.m
        rc_video.C, rc_video.NCTX, rc_video.LENSZ = dict(m.ctx), m.nctx, m.lensz
        rc_video.KMAX, rc_video.LMB = m.kmax, m.lmb

    def reset(self):
        self._layout()
        self.dec = rc_video.Decoder()
        self.img = np.zeros(self.m.W * self.m.H, np.uint8)
        self.pal = colour.DEFAULT_PALETTE.copy()
        self.index = -1               # last decoded frame
        self.screen = np.zeros((self.m.SH, self.m.SW), np.uint8)

    def _decode_next(self):
        f = self.index + 1
        if f % self.m.seg == 0:
            s = f // self.m.seg
            if s not in self.snaps:
                self.snaps[s] = (self.img.copy(), self.pal.copy(), list(self.dec.p))
            self.dec.start(pack.from_text_raw(self.m.video_texts[s]))
        p = rc_video.decode_frame(self.dec, self.img, self.m.W)
        if p is not None:
            self.pal = np.frombuffer(p, np.uint8).reshape(16, 3).copy()
        self.index = f

    def frame_rgb(self):
        m = self.m
        self.screen[m.Y0:m.Y0 + m.H, m.X0:m.X0 + m.W] = self.img.reshape(m.H, m.W)
        return self.pal[self.screen]

    def advance_to(self, target):
        """Decodes up to frame `target` (seeking back via snapshots). Returns True if changed."""
        self._layout()
        target = max(0, min(self.m.frames - 1, target))
        if target == self.index:
            return False
        if target < self.index or target - self.index > 2 * self.m.seg:
            s = target // self.m.seg
            best = max((k for k in self.snaps if k <= s), default=None)
            if best is not None and (target < self.index or best * self.m.seg > self.index):
                img, pal, p = self.snaps[best]
                self.img, self.pal = img.copy(), pal.copy()
                self.dec.p = list(p)
                self.index = best * self.m.seg - 1
            elif target < self.index:
                self.reset()
        while self.index < target:
            self._decode_next()
        return True


# ---------------------------------------------------------------- audio
def _lms_decode_chunk(data, n, bits, dq):
    def s16(o):
        v = data[o] | (data[o + 1] << 8)
        return v - 65536 if v > 32767 else v
    h = [s16(0), s16(2), s16(4), s16(6)]
    w = [s16(8), s16(10), s16(12), s16(14)]
    pos = 16
    mask = (1 << bits) - 1
    out = [0] * n
    h0, h1, h2, h3 = h
    w0, w1, w2, w3 = w
    i = 0
    while i < n:
        row = dq[data[pos]]
        pos += 1
        acc = nb = 0
        for _ in range(min(20, n - i)):
            while nb < bits:
                acc |= data[pos] << nb
                pos += 1
                nb += 8
            d = row[acc & mask]
            acc >>= bits
            nb -= bits
            r = ((h0 * w0 + h1 * w1 + h2 * w2 + h3 * w3) >> 13) + d
            r = -32768 if r < -32768 else (32767 if r > 32767 else r)
            dl = d >> 4
            w0 += -dl if h0 < 0 else dl
            w1 += -dl if h1 < 0 else dl
            w2 += -dl if h2 < 0 else dl
            w3 += -dl if h3 < 0 else dl
            h0, h1, h2, h3 = h1, h2, h3, r
            out[i] = r
            i += 1
    return np.array(out, np.float64)


def decode_audio(media, progress=None):
    """Returns (float32 samples, sample_rate) of what the MakeCode player plays, or None."""
    m = media
    if m.audio_mode == "pcm":
        n, L, ov = m.pcm_n, m.pcm_l, m.pcm_ov
        out = np.zeros(n, np.float64)
        nch = len(m.audio_texts)
        for k, text in enumerate(m.audio_texts):
            k0 = k * L
            ln = min(L + ov, n - k0)
            y = _lms_decode_chunk(pack.from_text_raw(text), ln, m.pcm_bits, m.dq)
            i = np.arange(ln)
            if k > 0:
                y = np.where(i < ov, np.floor(y * i / ov), y)
            if k < nch - 1:
                y = np.where(i >= ln - ov, np.floor(y * (ln - i) / ov), y)
            out[k0:k0 + ln] += y[:max(0, min(ln, n - k0))]
            if progress:
                progress((k + 1) / nch)
        return (out / 32768.0 * m.pcm_gain).astype(np.float32), m.pcm_rate
    if m.audio_mode == "synth":
        fq, ac = audio_codec.decode_chunks([pack.from_text(t) for t in m.audio_texts], m.slots)
        if progress:
            progress(0.5)
        return audio_codec.synthesize(fq, ac, m.hop, m.chunk, 22050), 22050
    return None
