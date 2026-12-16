"""QOA-style audio codec ("Quite OK Audio", adapted): a 4-tap sign-sign LMS predictor plus
scaled, quantised residuals. Slices of 20 samples share one scale factor (16 choices). Residuals
use 3 bits (as QOA, ~3.2 bits/sample) or 4 bits (~4.2 bits/sample, about 6-8 dB less noise).

Block layout (one per audio chunk; blocks are independent):
    4 x int16 history, 4 x int16 weights                     (16 bytes)
    per slice: 1 byte scale factor index, then 20 residuals packed LSB-first
All arithmetic stays well inside 32-bit integers, matching the MakeCode decoder exactly.
"""
import numpy as np

SLICE = 20
SF_TAB = [int(round((s + 1) ** 2.75)) for s in range(16)]


def _levels(n_mag, top, gamma):
    m = top * ((np.arange(n_mag) + 0.5) / n_mag) ** gamma
    return [float(v) for k in m for v in (k, -k)]


# 3 bits: QOA's own levels. 4 and 5 bits: tuned on music for the best SNR.
DQ = {3: [0.75, -0.75, 2.5, -2.5, 4.5, -4.5, 7.0, -7.0],
      4: _levels(8, 11.0, 1.2),
      5: _levels(16, 15.0, 1.2)}


def _round_half_away(v):
    return np.where(v < 0, -np.floor(-v + 0.5), np.floor(v + 0.5))


def dequant_table(bits):
    return [[int(_round_half_away(np.float64(sf * d))) for d in DQ[bits]] for sf in SF_TAB]


def _quant_lut(bits):
    """For a residual expressed in units of the scale factor (rounded value in -?..?), the
    nearest level index. Built for integer steps of 1/8 scale factor."""
    lv = np.array(DQ[bits])
    vals = np.arange(-20 * 8, 20 * 8 + 1) / 8.0
    return np.abs(vals[:, None] - lv[None, :]).argmin(1)


def encode_block(x, bits=4):
    """x: float samples in [-1, 1]. Returns bytes."""
    s = np.clip(np.round(x * 32767), -32768, 32767).astype(np.int64)
    n = len(s)
    dq = np.array(dequant_table(bits), np.int64)            # (16, levels)
    lut = _quant_lut(bits)
    hist = np.zeros(4, np.int64)
    w = np.array([0, 0, -(1 << 13), 1 << 14], np.int64)
    out = bytearray()
    for v in list(hist) + list(w):
        out += int(v & 0xFFFF).to_bytes(2, "little")
    nsf = 16
    sfi = np.arange(nsf)
    sf_arr = np.array(SF_TAB, np.float64)
    for a in range(0, n, SLICE):
        seg = s[a:a + SLICE]
        m = len(seg)
        H = np.tile(hist, (nsf, 1))
        Wt = np.tile(w, (nsf, 1))
        err = np.zeros(nsf)
        codes = np.zeros((nsf, m), np.int64)
        for i in range(m):
            p = (H * Wt).sum(1) >> 13          # floor division, as Math.floor(x / 8192)
            r = seg[i] - p
            q = lut[np.clip(np.round(r / sf_arr * 8).astype(np.int64), -160, 160) + 160]
            d = dq[sfi, q]
            rec = np.clip(p + d, -32768, 32767)
            e = (seg[i] - rec).astype(np.float64)
            err += e * e
            codes[:, i] = q
            delta = d >> 4
            Wt += np.where(H < 0, -delta[:, None], delta[:, None])
            H = np.concatenate([H[:, 1:], rec[:, None]], 1)
        # prefer keeping the scale factor (ties) and penalise exploding weights like QOA
        wpen = ((Wt * Wt).sum(1) >> 18).astype(np.float64) - 0x8ff
        err += np.maximum(wpen, 0) * 4
        best = int(np.argmin(err))
        hist, w = H[best].copy(), Wt[best].copy()
        out.append(best)
        acc = nbits = 0
        for c in codes[best]:
            acc |= int(c) << nbits
            nbits += bits
            while nbits >= 8:
                out.append(acc & 0xFF)
                acc >>= 8
                nbits -= 8
        if nbits:
            out.append(acc & 0xFF)
    return bytes(out)


def slice_bytes(m, bits):
    return 1 + (m * bits + 7) // 8


def decode_block(data, n, bits=4):
    dq = dequant_table(bits)
    vals = [int.from_bytes(data[2 * i:2 * i + 2], "little", signed=True) for i in range(8)]
    h, w = vals[:4], vals[4:]
    pos = 16
    out = np.empty(n)
    mask = (1 << bits) - 1
    for a in range(0, n, SLICE):
        m = min(SLICE, n - a)
        sf = data[pos]
        pos += 1
        acc = nb = 0
        for i in range(m):
            while nb < bits:
                acc |= data[pos] << nb
                pos += 1
                nb += 8
            q = acc & mask
            acc >>= bits
            nb -= bits
            p = (h[0] * w[0] + h[1] * w[1] + h[2] * w[2] + h[3] * w[3]) >> 13
            d = dq[sf][q]
            rec = max(-32768, min(32767, p + d))
            delta = d >> 4
            for k in range(4):
                w[k] += -delta if h[k] < 0 else delta
            h = [h[1], h[2], h[3], rec]
            out[a + i] = rec / 32768.0
    return out
