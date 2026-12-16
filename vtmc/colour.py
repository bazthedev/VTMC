"""Colour handling: perceptual (Oklab) palette building and frame quantisation.

* Distances are measured in Oklab, so the nearest palette colour is the one that *looks*
  nearest (plain RGB distance badly misjudges dark and saturated colours).
* Adaptive palettes are built per scene (or once for the whole video) with k-means over pixels
  sampled from every frame of the scene, so colours do not flicker from frame to frame.
* Temporal stability: a pixel keeps last frame's palette index unless another colour is
  clearly better. This removes shimmer at colour boundaries and makes frames compress better.
"""
import numpy as np

# MakeCode Arcade's real default palette (pxt-arcade pxtarget.json). Index 0 is "transparent"
# in sprites but shows palette[0] (black) on screen.
DEFAULT_PALETTE = np.array([
    (0x00, 0x00, 0x00), (0xFF, 0xFF, 0xFF), (0xFF, 0x21, 0x21), (0xFF, 0x93, 0xC4),
    (0xFF, 0x81, 0x35), (0xFF, 0xF6, 0x09), (0x24, 0x9C, 0xA3), (0x78, 0xDC, 0x52),
    (0x00, 0x3F, 0xAD), (0x87, 0xF2, 0xFF), (0x8E, 0x2E, 0xC4), (0xA4, 0x83, 0x9F),
    (0x5C, 0x40, 0x6C), (0xE5, 0xCD, 0xC4), (0x91, 0x46, 0x3D), (0x00, 0x00, 0x00),
], np.uint8)

_c = np.arange(256) / 255.0
_SRGB_TO_LIN = np.where(_c <= 0.04045, _c / 12.92, ((_c + 0.055) / 1.055) ** 2.4).astype(np.float32)

_M1 = np.array([[0.4122214708, 0.5363325363, 0.0514459929],
                [0.2119034982, 0.6806995451, 0.1073969566],
                [0.0883024619, 0.2817188376, 0.6299787005]], np.float32)
_M2 = np.array([[0.2104542553, 0.7936177850, -0.0040720468],
                [1.9779984951, -2.4285922050, 0.4505937099],
                [0.0259040371, 0.7827717662, -0.8086757660]], np.float32)
_M1I = np.linalg.inv(_M1.astype(np.float64))
_M2I = np.linalg.inv(_M2.astype(np.float64))


def rgb_to_oklab(rgb_u8):
    lin = _SRGB_TO_LIN[np.asarray(rgb_u8)]
    return (np.cbrt(lin @ _M1.T) @ _M2.T).astype(np.float32)


def oklab_to_rgb(lab):
    lms = (np.asarray(lab, np.float64) @ _M2I.T) ** 3
    lin = np.clip(lms @ _M1I.T, 0.0, 1.0)
    srgb = np.where(lin <= 0.0031308, 12.92 * lin, 1.055 * lin ** (1 / 2.4) - 0.055)
    return np.clip(np.round(srgb * 255), 0, 255).astype(np.uint8)


def lab_hist(lab):
    """Coarse normalised Oklab histogram (8 x 6 x 6) used for scene-change detection."""
    L = np.clip((lab[:, 0] * 8).astype(np.int32), 0, 7)
    a = np.clip(((lab[:, 1] + 0.2) / 0.4 * 6).astype(np.int32), 0, 5)
    b = np.clip(((lab[:, 2] + 0.2) / 0.4 * 6).astype(np.int32), 0, 5)
    h = np.bincount(L * 36 + a * 6 + b, minlength=288).astype(np.float32)
    return h / max(1.0, h.sum())


def _sqdist(x, c):
    return (x * x).sum(1)[:, None] - 2.0 * (x @ c.T) + (c * c).sum(1)[None, :]


def kmeans(x, k, fixed=None, iters=24, seed=1):
    """k-means in Oklab with k-means++ seeding. `fixed` centroids (m, 3) never move."""
    rng = np.random.default_rng(seed)
    x = np.asarray(x, np.float32)
    C = np.zeros((k, 3), np.float32)
    nf = 0 if fixed is None else len(fixed)
    if nf:
        C[:nf] = fixed
        d2 = _sqdist(x, C[:nf]).min(1)
        start = nf
    else:
        C[0] = x[rng.integers(len(x))]
        d2 = ((x - C[0]) ** 2).sum(1)
        start = 1
    for c in range(start, k):
        d2 = np.maximum(d2, 0)
        tot = float(d2.sum())
        if tot <= 1e-12:
            C[c] = C[c - 1]
            continue
        C[c] = x[rng.choice(len(x), p=d2 / tot)]
        d2 = np.minimum(d2, ((x - C[c]) ** 2).sum(1))
    for _ in range(iters):
        D = _sqdist(x, C)
        a = D.argmin(1)
        dmin = D[np.arange(len(x)), a]
        moved = 0.0
        for c in range(nf, k):
            m = a == c
            if m.any():
                nc = x[m].mean(0)
            else:  # empty cluster: re-seed on the worst-represented pixel
                i = int(dmin.argmax())
                nc = x[i]
                dmin[i] = 0
            moved = max(moved, float(np.abs(nc - C[c]).max()))
            C[c] = nc
        if moved < 1e-4:
            break
    return C


def _match_order(prev_u8, new_u8, keep0):
    """Reorders new palette so each colour sits at the index of the most similar previous
    colour; unchanged areas then keep their indices across a palette switch."""
    pl, nl = rgb_to_oklab(prev_u8), rgb_to_oklab(new_u8)
    D = np.sqrt(np.maximum(_sqdist(nl, pl), 0))
    out = np.zeros_like(new_u8)
    used_n, used_p = set(), set()
    worst = 0.0
    if keep0:
        out[0] = new_u8[0]
        used_n.add(0); used_p.add(0)
    for flat in np.argsort(D, axis=None):
        i, j = divmod(int(flat), 16)
        if i in used_n or j in used_p:
            continue
        out[j] = new_u8[i]
        used_n.add(i); used_p.add(j)
        worst = max(worst, float(D[i, j]))
        if len(used_n) == 16:
            break
    return out, worst


def plan_palettes(hists, samples, mode, black_fixed, cut=0.5, drift=0.75, min_len=6,
                  progress=None, colours=16):
    """Returns [(first_frame, palette (16,3) uint8, usable (16,) bool)].

    mode: "scene" (new palette at scene changes), "global" (one palette) or "fixed"
    (MakeCode default palette). black_fixed reserves index 0 = black (letterbox bars)."""
    T = len(hists)
    if mode == "fixed":
        usable = np.ones(16, bool)
        usable[0] = False   # same black as index 15
        return [(0, DEFAULT_PALETTE.copy(), usable)]
    segs = [0]
    if mode == "scene":
        acc = hists[0].copy()
        n = 1
        for t in range(1, T):
            d_cut = float(np.abs(hists[t] - hists[t - 1]).sum())
            d_drift = float(np.abs(hists[t] - acc / n).sum())
            if d_cut > cut or (d_drift > drift and t - segs[-1] >= min_len):
                segs.append(t)
                acc = hists[t].copy()
                n = 1
            else:
                acc += hists[t]
                n += 1
    rng = np.random.default_rng(7)
    fixed = rgb_to_oklab(np.zeros((1, 3), np.uint8)) if black_fixed else None
    plans, prev = [], None
    for i, s0 in enumerate(segs):
        s1 = segs[i + 1] if i + 1 < len(segs) else T
        pts = np.concatenate(samples[s0:s1])
        if len(pts) > 30000:
            pts = pts[rng.choice(len(pts), 30000, replace=False)]
        k = max(2, min(16, colours))
        cents = kmeans(pts, k, fixed)
        pal = np.zeros((16, 3), np.uint8)
        pal[:k] = oklab_to_rgb(cents)
        if black_fixed:
            pal[0] = 0
        usable = np.zeros(16, bool)
        usable[:k] = True
        if prev is not None and k == 16:
            pal, worst = _match_order(prev, pal, black_fixed)
            if worst < 0.02:      # practically the same palette: keep the old one
                continue
        elif prev is not None and k < 16:
            sub, worst = _match_order(np.vstack([prev[:k], np.repeat(prev[:1], 16 - k, 0)]),
                                      np.vstack([pal[:k], np.repeat(pal[:1], 16 - k, 0)]), black_fixed)
            if worst < 0.02:
                continue
        plans.append((s0, pal, usable))
        prev = pal
        if progress:
            progress((i + 1) / len(segs))
    return plans


_BAYER8 = np.array([
    [0, 32, 8, 40, 2, 34, 10, 42], [48, 16, 56, 24, 50, 18, 58, 26],
    [12, 44, 4, 36, 14, 46, 6, 38], [60, 28, 52, 20, 62, 30, 54, 22],
    [3, 35, 11, 43, 1, 33, 9, 41], [51, 19, 59, 27, 49, 17, 57, 25],
    [15, 47, 7, 39, 13, 45, 5, 37], [63, 31, 55, 23, 61, 29, 53, 21]], np.float32)


class Quantizer:
    """Maps Oklab pixels to palette indices, with optional ordered dithering (stable over
    time, unlike error diffusion) and index hysteresis."""

    def __init__(self, palette_u8, usable, w, h, dither=0.0, stability=0.02):
        self.pal = rgb_to_oklab(palette_u8).astype(np.float32)
        self.pen = np.where(usable, 0.0, 1e6).astype(np.float32)
        self.p2 = (self.pal * self.pal).sum(1) + self.pen
        self.stab = stability
        self.offset = None
        if dither > 0:
            ul = self.pal[usable]
            D = np.sqrt(np.maximum(_sqdist(ul, ul), 0))
            D[D < 1e-3] = np.inf
            nn = float(np.median(D.min(1)[np.isfinite(D.min(1))])) if np.isfinite(D).any() else 0.1
            spread = dither * nn
            def tile(m):
                m = (m + 0.5) / 64.0 - 0.5
                return np.tile(m, (h // 8 + 1, w // 8 + 1))[:h, :w].reshape(-1)
            self.offset = np.stack([tile(_BAYER8) * spread,
                                    tile(np.rot90(_BAYER8)) * spread * 0.6,
                                    tile(_BAYER8.T) * spread * 0.6], 1).astype(np.float32)

    def quantize(self, lab, prev=None):
        x = lab if self.offset is None else lab + self.offset
        d = self.p2[None, :] - 2.0 * (x @ self.pal.T)       # + |x|^2, constant per pixel
        best = d.argmin(1)
        if prev is not None and self.stab > 0:
            x2 = (x * x).sum(1)
            n = np.arange(len(x))
            db = np.sqrt(np.maximum(d[n, best] + x2, 0))
            dp = np.sqrt(np.maximum(d[n, prev] + x2, 0))
            best = np.where(dp - db <= self.stab, prev, best)
        return best.astype(np.uint8)
