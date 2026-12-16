"""Range-coded video stream (used by the MakeCode player).

Binary adaptive range coder (LZMA style) restricted to 24-bit arithmetic, so every value fits
comfortably in a MakeCode number on any target:
    range in [2^16, 2^24), 11-bit probabilities, adaptation shift 4.

Per frame (one coder per data segment; probabilities persist across segments):
    bit PAL   -> 48 palette bytes (direct bits)
    bit MOT   -> per 8x8 block: moved? (context: left/above block moved); if moved:
                 same-as-last-vector? else dx+8, dy+8 as 4-bit trees. Moved blocks are copied
                 from the previous frame at that offset (Image.blit).
    events until bit END:
        skip length (unchanged pixels)            adaptive Elias-gamma, context: last run == 1
        colour: flags against neighbour candidates [up, left, up-right, right(old), up-left]
                (excluding the pixel's old colour), else a 4-bit tree
        run length - 1                             context: which way the colour was coded
"""
import numpy as np

PBITS = 11
PONE = 1 << PBITS
SHIFT = 4
KMAX = 23                      # lengths up to 2^24 - 2 (screens up to 640x480 and more)
LMB = KMAX + 1
LENSZ = LMB + LMB * LMB

C = {}
_n = 0
for name, size in [("PAL", 1), ("MOT", 1), ("END", 1), ("MVSAME", 1), ("MV", 4), ("MVX", 16),
                   ("MVY", 16), ("CAND", 10), ("COL", 16), ("SKIP", 2 * LENSZ), ("RUN", 3 * LENSZ)]:
    C[name] = _n
    _n += size
NCTX = _n
BLOCK = 8


class Encoder:
    def __init__(self):
        self.p = [PONE // 2] * NCTX
        self.start()

    def start(self):
        self.low = 0
        self.range = 0xFFFFFF
        self.cache = 0
        self.cache_size = 1
        self.out = bytearray()

    def _shift_low(self):
        low = self.low
        if low < 0xFF0000 or low >= 0x1000000:
            carry = low >> 24
            temp = self.cache
            while True:
                self.out.append((temp + carry) & 0xFF)
                temp = 0xFF
                self.cache_size -= 1
                if self.cache_size == 0:
                    break
            self.cache = (low >> 16) & 0xFF
        self.cache_size += 1
        self.low = (low & 0xFFFF) << 8

    def bit(self, ci, b):
        p = self.p[ci]
        bound = (self.range >> PBITS) * p
        if b:
            self.low += bound
            self.range -= bound
            self.p[ci] = p - (p >> SHIFT)
        else:
            self.range = bound
            self.p[ci] = p + ((PONE - p) >> SHIFT)
        while self.range < 0x10000:
            self.range <<= 8
            self._shift_low()

    def dbit(self, b):
        bound = (self.range >> PBITS) * (PONE // 2)
        if b:
            self.low += bound
            self.range -= bound
        else:
            self.range = bound
        while self.range < 0x10000:
            self.range <<= 8
            self._shift_low()

    def length(self, base, v):
        v += 1
        k = v.bit_length() - 1
        for i in range(k):
            self.bit(base + i, 1)
        if k < KMAX:
            self.bit(base + k, 0)
        for i in range(k):
            self.bit(base + LMB + k * LMB + i, (v >> (k - 1 - i)) & 1)

    def tree(self, base, bits, v):
        m = 1
        for i in range(bits - 1, -1, -1):
            b = (v >> i) & 1
            self.bit(base + m, b)
            m = (m << 1) | b

    def finish(self):
        for _ in range(4):
            self._shift_low()
        out = bytes(self.out)
        self.start()
        return out


class Decoder:
    def __init__(self):
        self.p = [PONE // 2] * NCTX

    def start(self, buf):
        self.buf = buf
        self.pos = 4
        self.range = 0xFFFFFF
        self.code = (buf[1] << 16) | (buf[2] << 8) | buf[3]

    def _next(self):
        b = self.buf[self.pos] if self.pos < len(self.buf) else 0
        self.pos += 1
        return b

    def bit(self, ci):
        p = self.p[ci]
        bound = (self.range >> PBITS) * p
        if self.code < bound:
            self.range = bound
            self.p[ci] = p + ((PONE - p) >> SHIFT)
            r = 0
        else:
            self.code -= bound
            self.range -= bound
            self.p[ci] = p - (p >> SHIFT)
            r = 1
        while self.range < 0x10000:
            self.range <<= 8
            self.code = (self.code << 8) | self._next()
        return r

    def dbit(self):
        bound = (self.range >> PBITS) * (PONE // 2)
        if self.code < bound:
            self.range = bound
            r = 0
        else:
            self.code -= bound
            self.range -= bound
            r = 1
        while self.range < 0x10000:
            self.range <<= 8
            self.code = (self.code << 8) | self._next()
        return r

    def length(self, base):
        k = 0
        while k < KMAX and self.bit(base + k):
            k += 1
        v = 1
        for i in range(k):
            v = (v << 1) | self.bit(base + LMB + k * LMB + i)
        return v - 1

    def tree(self, base, bits):
        m = 1
        for _ in range(bits):
            m = (m << 1) | self.bit(base + m)
        return m - (1 << bits)


def _candidates(newv, predv, p, x, y, W):
    pc = predv[p]
    out = []
    for c in ((newv[p - W] if y > 0 else -1),
              (newv[p - 1] if x > 0 else -1),
              (newv[p - W + 1] if (y > 0 and x + 1 < W) else -1),
              (predv[p + 1] if x + 1 < W else -1),
              (newv[p - W - 1] if (y > 0 and x > 0) else -1)):
        if c >= 0 and c != pc and c not in out:
            out.append(c)
    return out


def encode_frame(enc, new, pred, W, palette=None, vecs=None):
    """new, pred: flat uint8 arrays. vecs: {block: (dx, dy)} used to build pred (or None)."""
    N = new.size
    H = N // W
    enc.bit(C["PAL"], 1 if palette is not None else 0)
    if palette is not None:
        for byte in bytes(palette):
            for i in range(7, -1, -1):
                enc.dbit((byte >> i) & 1)
    enc.bit(C["MOT"], 1 if vecs else 0)
    if vecs:
        BW, BH = -(-W // BLOCK), -(-H // BLOCK)
        rowflag = [0] * BW
        last = (0, 0)
        for by in range(BH):
            left = 0
            for bx in range(BW):
                b = by * BW + bx
                moved = 1 if b in vecs else 0
                enc.bit(C["MV"] + left + 2 * rowflag[bx], moved)
                if moved:
                    v = vecs[b]
                    same = 1 if v == last else 0
                    enc.bit(C["MVSAME"], same)
                    if not same:
                        enc.tree(C["MVX"], 4, v[0] + 8)
                        enc.tree(C["MVY"], 4, v[1] + 8)
                        last = v
                rowflag[bx] = moved
                left = moved
    changed = new != pred
    ar = np.arange(N)
    cpos = np.append(np.flatnonzero(changed), N)
    next_ch = cpos[np.searchsorted(cpos, ar, "left")].tolist()
    bounds = np.append(np.flatnonzero(new[1:] != new[:-1]) + 1, N)
    run_end = bounds[np.searchsorted(bounds, ar, "right")].tolist()
    newv, predv = new.tolist(), pred.tolist()
    p = 0
    last1 = 0
    cEND, cSKIP, cRUN, cCAND, cCOL = C["END"], C["SKIP"], C["RUN"], C["CAND"], C["COL"]
    while True:
        q = next_ch[p] if p < N else N
        if q >= N:
            enc.bit(cEND, 1)
            break
        enc.bit(cEND, 0)
        enc.length(cSKIP + last1 * LENSZ, q - p)
        p = q
        y, x = divmod(p, W)
        col = newv[p]
        cands = _candidates(newv, predv, p, x, y, W)
        sit = 1 if (y > 0 and x > 0 and newv[p - W] == newv[p - 1]) else 0
        src = 2
        for i, c in enumerate(cands):
            hit = c == col
            enc.bit(cCAND + i * 2 + sit, 1 if hit else 0)
            if hit:
                src = 0 if i == 0 else 1
                break
        if src == 2:
            enc.tree(cCOL, 4, col)
        r = run_end[p] - p
        enc.length(cRUN + src * LENSZ, r - 1)
        last1 = 1 if r == 1 else 0
        p += r


def decode_frame(dec, img, W):
    """Reference decoder mirroring the MakeCode player. img: flat uint8 array (in place)."""
    N = img.size
    H = N // W
    pal = None
    if dec.bit(C["PAL"]):
        pb = bytearray()
        for _ in range(48):
            v = 0
            for _ in range(8):
                v = (v << 1) | dec.dbit()
            pb.append(v)
        pal = bytes(pb)
    if dec.bit(C["MOT"]):
        prev = img.reshape(H, W).copy()
        cur = img.reshape(H, W)
        BW, BH = -(-W // BLOCK), -(-H // BLOCK)
        rowflag = [0] * BW
        last = (0, 0)
        for by in range(BH):
            left = 0
            for bx in range(BW):
                moved = dec.bit(C["MV"] + left + 2 * rowflag[bx])
                if moved:
                    if not dec.bit(C["MVSAME"]):
                        last = (dec.tree(C["MVX"], 4) - 8, dec.tree(C["MVY"], 4) - 8)
                    dx, dy = last
                    y, x = by * BLOCK, bx * BLOCK
                    h, w = min(BLOCK, H - y), min(BLOCK, W - x)
                    cur[y:y + h, x:x + w] = prev[y + dy:y + dy + h, x + dx:x + dx + w]
                rowflag[bx] = moved
                left = moved
    p = 0
    last1 = 0
    while not dec.bit(C["END"]):
        p += dec.length(C["SKIP"] + last1 * LENSZ)
        y, x = divmod(p, W)
        # candidates use the frame as decoded so far (pixels before p are final)
        pc = int(img[p])
        cands = []
        for c in ((img[p - W] if y > 0 else -1), (img[p - 1] if x > 0 else -1),
                  (img[p - W + 1] if (y > 0 and x + 1 < W) else -1),
                  (img[p + 1] if x + 1 < W else -1),
                  (img[p - W - 1] if (y > 0 and x > 0) else -1)):
            c = int(c)
            if c >= 0 and c != pc and c not in cands:
                cands.append(c)
        sit = 1 if (y > 0 and x > 0 and img[p - W] == img[p - 1]) else 0
        col, src = -1, 2
        for i, c in enumerate(cands):
            if dec.bit(C["CAND"] + i * 2 + sit):
                col, src = c, (0 if i == 0 else 1)
                break
        if col < 0:
            col = dec.tree(C["COL"], 4)
        r = 1 + dec.length(C["RUN"] + src * LENSZ)
        img[p:p + r] = col
        last1 = 1 if r == 1 else 0
        p += r
    return pal
