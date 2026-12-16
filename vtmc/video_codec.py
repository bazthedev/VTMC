"""Frame codec: each frame is coded against the previous one as a stream of byte tokens.

    0x00                      END   rest of the frame is unchanged
    0b00nnnnnn (n = 1..62)    SKIP  n unchanged pixels   (n = 63: 63 + varint)
    0b01nnnnnn                LIT   n literal pixels follow, two per byte, low nibble first
                                    (n = 0: 64 + varint)
    0b1ccccnnn                RUN   n pixels of colour c (n = 0: 8 + varint)

Pixels are in raster order over the video rectangle; runs may wrap rows. A frame starts with a
flags byte:
    bit 0: a 48-byte RGB palette follows (applied with image.setPalette)
    bit 1: motion list follows: varint count, then per entry varint (block gap) and one byte
           (dx + 8) << 4 | (dy + 8): the 8x8 block is copied from the previous frame at an offset.
The pixel tokens then code the differences from that motion-compensated prediction.
"""
import numpy as np


def _varint(out, n):
    while n >= 0x80:
        out.append((n & 0x7F) | 0x80)
        n >>= 7
    out.append(n)


def encode_frame(new, prev):
    """new, prev: flat uint8 index arrays (prev may be None = everything changed)."""
    N = new.size
    changed = np.ones(N, bool) if prev is None else (new != prev)
    out = bytearray()
    if not changed.any():
        out.append(0)
        return out
    ar = np.arange(N)
    bounds = np.append(np.flatnonzero(new[1:] != new[:-1]) + 1, N)
    run_end = bounds[np.searchsorted(bounds, ar, "right")].tolist()
    cpos = np.append(np.flatnonzero(changed), N)
    next_ch = cpos[np.searchsorted(cpos, ar, "left")].tolist()
    vals = new.tolist()
    lit = []

    def flush():
        n = len(lit)
        if not n:
            return
        if n <= 2:   # one or two pixels: single-pixel runs are cheaper than a literal
            for c in lit:
                out.append(0x81 | (c << 3))
            lit.clear()
            return
        if n < 64:
            out.append(0x40 | n)
        else:
            out.append(0x40)
            _varint(out, n - 64)
        for i in range(0, n - 1, 2):
            out.append(lit[i] | (lit[i + 1] << 4))
        if n & 1:
            out.append(lit[-1])
        lit.clear()

    p = 0
    while p < N:
        nc = next_ch[p]
        if nc >= N:
            break
        s = nc - p
        r = run_end[p] - p
        if s > 0 and s >= r:
            if lit and s <= 2:
                lit.extend(vals[p:p + s])
            else:
                flush()
                if s < 63:
                    out.append(s)
                else:
                    out.append(63)
                    _varint(out, s - 63)
            p += s
            continue
        if r >= 3 or (r == 2 and not lit):
            flush()
            c = vals[p]
            if r < 8:
                out.append(0x80 | (c << 3) | r)
            else:
                out.append(0x80 | (c << 3))
                _varint(out, r - 8)
            p += r
            continue
        lit.append(vals[p])
        p += 1
    flush()
    out.append(0)
    return out


BLOCK = 8


def motion_search(new2d, prev2d, radius=6, penalty=5):
    """Per 8x8 block, the offset into the previous frame that best predicts the block.
    Returns (vectors {block_index: (dx, dy)}, prediction 2-D array)."""
    H, W = new2d.shape
    B, R = BLOCK, radius
    BH, BW = -(-H // B), -(-W // B)
    Hp, Wp = BH * B, BW * B
    pad = np.full((H + 2 * R, W + 2 * R), 255, np.uint8)
    pad[R:R + H, R:R + W] = prev2d
    acc = np.zeros((Hp, Wp), np.int32)

    def bsum(mask):
        acc[:H, :W] = mask
        return acc.reshape(BH, B, BW, B).sum((1, 3))

    best = bsum(new2d != prev2d)
    if not best.any():
        return {}, prev2d
    bestv = np.zeros((BH, BW, 2), np.int32)
    for dy in range(-R, R + 1):
        for dx in range(-R, R + 1):
            if dx == 0 and dy == 0:
                continue
            src = pad[R + dy:R + dy + H, R + dx:R + dx + W]
            cost = bsum(new2d != src) + penalty
            cost[bsum(src == 255) > 0] = 1 << 30      # source must lie inside the picture
            better = cost < best
            if better.any():
                best[better] = cost[better]
                bestv[better] = (dx, dy)
    vecs = {}
    pred = prev2d.copy()
    for by, bx in zip(*np.nonzero(bestv.any(2))):
        dx, dy = int(bestv[by, bx, 0]), int(bestv[by, bx, 1])
        y, x = by * B, bx * B
        h, w = min(B, H - y), min(B, W - x)
        pred[y:y + h, x:x + w] = prev2d[y + dy:y + dy + h, x + dx:x + dx + w]
        vecs[int(by * BW + bx)] = (dx, dy)
    return vecs, pred


def encode_motion(vecs):
    out = bytearray()
    _varint(out, len(vecs))
    last = -1
    for b in sorted(vecs):
        dx, dy = vecs[b]
        _varint(out, b - last - 1)
        out.append(((dx + 8) << 4) | (dy + 8))
        last = b
    return out


def _rv(buf, pos):
    v = sh = 0
    while True:
        c = buf[pos]
        pos += 1
        v |= (c & 0x7F) << sh
        sh += 7
        if not c & 0x80:
            return v, pos


def decode_frame(buf, pos, img, W=None):
    """Reference decoder (mirrors the MakeCode player). img: flat numpy uint8 array, updated
    in place; W = picture width (needed for motion). Returns (new_pos, palette_or_None)."""
    pal = None
    flags = buf[pos]
    pos += 1
    if flags & 1:
        pal = bytes(buf[pos:pos + 48])
        pos += 48
    if flags & 2:
        H = img.size // W
        prev = img.reshape(H, W).copy()
        cur = img.reshape(H, W)
        BW = -(-W // BLOCK)
        cnt, pos = _rv(buf, pos)
        blk = -1
        for _ in range(cnt):
            g, pos = _rv(buf, pos)
            blk += g + 1
            mv = buf[pos]; pos += 1
            dx, dy = (mv >> 4) - 8, (mv & 15) - 8
            y, x = (blk // BW) * BLOCK, (blk % BW) * BLOCK
            h, w = min(BLOCK, H - y), min(BLOCK, W - x)
            cur[y:y + h, x:x + w] = prev[y + dy:y + dy + h, x + dx:x + dx + w]
    p = 0
    while True:
        b = buf[pos]
        pos += 1
        if b == 0:
            break
        if b & 0x80:
            n = b & 7
            if n == 0:
                v, pos = _rv(buf, pos)
                n = 8 + v
            img[p:p + n] = (b >> 3) & 15
            p += n
        elif b & 0x40:
            n = b & 63
            if n == 0:
                v, pos = _rv(buf, pos)
                n = 64 + v
            raw = np.frombuffer(bytes(buf[pos:pos + (n + 1) // 2]), np.uint8)
            px = np.empty(raw.size * 2, np.uint8)
            px[0::2] = raw & 15
            px[1::2] = raw >> 4
            img[p:p + n] = px[:n]
            pos += (n + 1) // 2
            p += n
        else:
            n = b
            if n == 63:
                v, pos = _rv(buf, pos)
                n = 63 + v
            p += n
    return pos, pal
