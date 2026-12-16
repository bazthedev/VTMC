"""Audio: the soundtrack is modelled as a small number of sine "partials" that MakeCode plays
with sound instructions (music::queuePlayInstructions).

Why the old converter was noisy, and what this does instead:
  * It played 20 channels at up to 2.5x gain. In MakeCode every channel peaks at 0.25 of full
    scale, so the mix clipped hard. Here the mix is normalised so the total stays below full
    scale, with a per-step limiter.
  * Volume jumped in steps every 25 ms (a 40 Hz buzz plus clicks). Here volume and pitch ramp
    linearly from one analysis point to the next (start/end volume and frequency fields).
  * Each band jumped to whatever bin was loudest, so noisy spectra produced random warbling.
    Here real spectral peaks are found (two FFT sizes, parabolic interpolation) and tracked
    across time, so each channel follows one tone smoothly; a new tone fades in on a free
    channel. Peaks far below the frame's loudest are dropped instead of turning into hiss.

Data per analysis point: for each slot a frequency code (128 steps per octave from 40 Hz) and
a 5-bit volume code (1.5 dB steps). Coded as changes from the previous point:
    mask byte(s): which slots changed
    per changed slot: 1ccc ffff         small change: dVol = ccc-3, dFreq = ffff-8
                      0mmvvvvv [...]    vol = v; m=0 same freq, m=1 +int8, m=2 absolute u16
"""
import numpy as np

FMIN_CODE_HZ = 40.0
VOL_STEP_DB = 1.5
MAX_SUM = 3900      # 4096 = full scale in MakeCode's simulator (each 1024 = 0.25)
TARGET_SUM = 3300


def vol_table():
    return [0] + [int(round(1024 * 10 ** ((c - 31) * VOL_STEP_DB / 20))) for c in range(1, 32)]


def code_hz(code):
    return int(round(FMIN_CODE_HZ * 2 ** (code / 128.0)))


def _a_weight_db(f):
    f2 = f * f
    ra = (12194.0 ** 2 * f2 * f2) / ((f2 + 20.6 ** 2) * np.sqrt((f2 + 107.7 ** 2) * (f2 + 737.9 ** 2))
                                     * (f2 + 12194.0 ** 2))
    return 20 * np.log10(np.maximum(ra, 1e-12)) + 2.0


def _find_peaks(pcm, sr, hop, n_points, fmin, fmax, floor_db, progress=None, edges=None):
    """Returns (per point (freqs, dbs, lobe_hz, prominence) arrays merged from two FFT
    resolutions, zone energies (n_points, zones) in squared sine-amplitude units)."""
    edges = edges or [fmin, fmax]
    zone_e = np.zeros((n_points, len(edges) - 1))
    split = 650.0
    configs = [(2048, fmin, split), (1024, split, fmax)] if sr >= 16000 else [(1024, fmin, fmax)]
    pad = 2048
    x = np.concatenate([np.zeros(pad, np.float32), pcm.astype(np.float32),
                        np.zeros(pad + 4096, np.float32)])
    per = [[] for _ in range(n_points)]
    total = len(configs) * n_points
    done = 0
    for win, flo, fhi in configs:
        w = np.hanning(win).astype(np.float32)
        nfft = win * 4
        scale = 2.0 / w.sum()
        kmin = max(2, int(np.floor(flo * nfft / sr)))
        kmax = min(nfft // 2 - 2, int(np.ceil(fhi * nfft / sr)))
        lobe = 2.5 * sr / win
        # energy a unit-amplitude sine leaves in the spectrum (to express band energy as an
        # equivalent sine amplitude)
        tone = np.sin(2 * np.pi * 1000.0 * np.arange(win) / sr) * w
        e_unit = float((np.abs(np.fft.rfft(tone, nfft)) * scale) ** 2 @ np.ones(nfft // 2 + 1))
        fbins = np.arange(nfft // 2 + 1) * sr / nfft
        zmasks = []
        for zi in range(len(edges) - 1):
            lo, hi = max(edges[zi], flo), min(edges[zi + 1], fhi)
            if hi > lo:
                zmasks.append((zi, (fbins >= lo) & (fbins < hi)))
        for b0 in range(0, n_points, 256):
            js = np.arange(b0, min(n_points, b0 + 256))
            starts = (np.round(js * hop).astype(np.int64) + pad - win // 2)
            idx = starts[:, None] + np.arange(win)[None, :]
            idx = np.minimum(idx, len(x) - 1)
            mag = np.abs(np.fft.rfft(x[idx] * w, nfft, axis=1)) * scale
            pw = mag * mag
            for zi, zm in zmasks:
                zone_e[js, zi] += pw[:, zm].sum(1) / e_unit
            L = 20 * np.log10(mag[:, kmin - 1:kmax + 2] + 1e-10)
            c, l, r = L[:, 1:-1], L[:, :-2], L[:, 2:]
            pk = (c > l) & (c >= r) & (c > floor_db)
            # prominence: height above the spectrum's valleys around the peak (tones stand
            # out by 15-40 dB, peaks in noise by only a few dB)
            blk = 8
            nb = -(-c.shape[1] // blk)
            cp = np.pad(c, ((0, 0), (0, nb * blk - c.shape[1])), constant_values=200)
            bmin = cp.reshape(len(js), nb, blk).min(2)
            reach = 6
            bpad = np.pad(bmin, ((0, 0), (reach, reach)), constant_values=200)
            lmin = np.min(np.stack([bpad[:, reach - k:reach - k + nb] for k in range(1, reach + 1)]), 0)
            rmin = np.min(np.stack([bpad[:, reach + k:reach + k + nb] for k in range(1, reach + 1)]), 0)
            valley = np.repeat(np.maximum(lmin, rmin), blk, axis=1)[:, :c.shape[1]]
            rows, cols = np.nonzero(pk)
            cc, ll, rr = c[rows, cols], l[rows, cols], r[rows, cols]
            den = ll - 2 * cc + rr
            p = np.clip(np.where(den < 0, 0.5 * (ll - rr) / np.where(den < 0, den, -1), 0), -0.5, 0.5)
            fpk = (cols + kmin + p) * sr / nfft
            dbpk = cc - 0.25 * (ll - rr) * p
            prom = cc - valley[rows, cols]
            sp = np.searchsorted(rows, np.arange(len(js) + 1))
            for i, j in enumerate(js):
                sl = slice(sp[i], sp[i + 1])
                if sp[i + 1] > sp[i]:
                    per[j].append((fpk[sl], dbpk[sl], np.full(sp[i + 1] - sp[i], lobe), prom[sl]))
            done += len(js)
            if progress:
                progress(0.6 * done / total)
    out = []
    for lst in per:
        if lst:
            out.append(tuple(np.concatenate(z) for z in zip(*lst)))
        else:
            out.append((np.zeros(0), np.zeros(0), np.zeros(0), np.zeros(0)))
    return out, zone_e


ZONE_EDGES = [50.0, 220.0, 550.0, 1300.0, 3000.0, 7500.0]
ZONE_SHARE = [2, 3, 3, 2, 2]


def zone_slots(slots):
    """Splits the channels over frequency zones so bass cannot take every channel."""
    share = np.array(ZONE_SHARE, float) * slots / sum(ZONE_SHARE)
    n = np.floor(share).astype(int)
    for i in np.argsort(-(share - n))[:slots - n.sum()]:
        n[i] += 1
    if slots >= len(n):
        n[n == 0] = 1
        while n.sum() > slots:
            n[np.argmax(n)] -= 1
    return n.tolist()


def analyze(pcm, sr, hop_ms, n_points, slots, rel_db=45.0, floor_db=-66.0, min_prom=6.0,
            energy=0.7, progress=None):
    """Returns (F, A): (n_points, slots) frequency in Hz and linear amplitude per slot."""
    hop = sr * hop_ms / 1000.0
    fmax = min(ZONE_EDGES[-1], sr * 0.45)
    edges = [e for e in ZONE_EDGES if e < fmax] + [fmax]
    peaks, zone_e = _find_peaks(pcm, sr, hop, n_points, ZONE_EDGES[0], fmax, floor_db, progress,
                                edges)
    N = slots
    counts = zone_slots(N)
    zones = []
    s0 = 0
    for zi, n in enumerate(counts):
        if n:
            zones.append((zi, ZONE_EDGES[zi], ZONE_EDGES[zi + 1], list(range(s0, s0 + n))))
        s0 += n
    F = np.zeros((n_points, N))
    A = np.zeros((n_points, N))
    active = [False] * N
    died = [-10] * N
    cur_f = [1.0] * N
    cur_w = [0.0] * N
    tol = 0.08            # max pitch change per step for "the same tone" (octaves)
    for j in range(n_points):
        f, db, lobe, prom = peaks[j]
        allc = []
        if len(f):
            keep = (db > db.max() - rel_db) & (prom >= min_prom)
            f, db, lobe = f[keep], db[keep], lobe[keep]
            wgt = db + _a_weight_db(f)
            kept = []
            for i in np.argsort(-wgt):     # drop window side lobes / duplicates
                fi = f[i]
                if any(abs(fi - f[k]) < lobe[k] for k in kept):
                    continue
                kept.append(i)
                if len(kept) >= N * 3:
                    break
            allc = [(float(f[i]), float(db[i]), float(wgt[i])) for i in kept]
        for zi, flo, fhi, zs in zones:
            cands = [c for c in allc if flo <= c[0] < fhi][:len(zs) * 2]
            used = [False] * len(cands)
            cont = {}
            for s in sorted((s for s in zs if active[s]), key=lambda s: -cur_w[s]):
                best, bd = -1, tol
                ls = np.log2(cur_f[s])
                for ci, (fc, _, _) in enumerate(cands):
                    if not used[ci]:
                        d = abs(np.log2(fc) - ls)
                        if d < bd:
                            best, bd = ci, d
                if best >= 0:
                    cont[s] = best
                    used[best] = True
            newc = [ci for ci in range(len(cands)) if not used[ci]]
            free = [s for s in zs if not active[s] and died[s] <= j - 2]
            if newc and not free and cont:
                weakest = min(cont, key=lambda s: cands[cont[s]][2])
                if cands[newc[0]][2] > cands[cont[weakest]][2] + 10:
                    del cont[weakest]
            for s in zs:
                if active[s] and s not in cont:
                    active[s] = False
                    died[s] = j
                if s not in cont:
                    F[j, s] = F[j - 1, s] if j else 0
            for ci in newc:
                if not free:
                    break
                s = free.pop(0)
                fc, dbc, wc = cands[ci]
                if j:
                    F[j - 1, s] = fc
                F[j, s] = fc
                A[j, s] = 10 ** (dbc / 20)
                active[s] = True
                cur_f[s], cur_w[s] = fc, wc
            for s, ci in cont.items():
                fc, dbc, wc = cands[ci]
                F[j, s] = fc
                A[j, s] = 10 ** (dbc / 20)
                cur_f[s], cur_w[s] = fc, wc
            # loudness: share the zone's energy among its tones (blend with the bare peak
            # amplitude, which alone sounds thin when the band also holds noise)
            on = [s for s in zs if A[j, s] > 0]
            if on and energy > 0 and zi < zone_e.shape[1]:
                pk = sum(A[j, s] ** 2 for s in on)
                ez = max(zone_e[j, zi], pk)
                g = np.sqrt(ez / pk) ** energy
                for s in on:
                    A[j, s] *= g
        if progress and j % 500 == 0:
            progress(0.6 + 0.4 * j / n_points)
    return F, A


def quantize(F, A):
    """Normalises loudness, limits the mix and converts to (freq_code, vol_code) arrays."""
    P, N = A.shape
    S = A.sum(1)
    nz = S[S > 1e-6]
    ref = float(np.percentile(nz, 99.5)) if len(nz) else 1.0
    V = A * (TARGET_SUM / max(ref, 1e-9))
    tot = V.sum(1)
    over = tot > MAX_SUM
    V[over] *= (MAX_SUM / tot[over])[:, None]
    V = np.minimum(V, 1024)
    with np.errstate(divide="ignore"):
        ac = np.round(31 + 20 * np.log10(np.maximum(V, 1e-9) / 1024) / VOL_STEP_DB)
    ac = np.clip(ac, 0, 31).astype(np.int64)
    ac[V <= 0] = 0
    ac[0] = 0                                    # start silent: no click at the very start
    fq = np.round(128 * np.log2(np.maximum(F, FMIN_CODE_HZ) / FMIN_CODE_HZ))
    fq = np.clip(fq, 0, 1023).astype(np.int64)
    # frequency only matters where the slot is audible on either side of a point
    rel = ac > 0
    rel[1:] |= ac[:-1] > 0
    rel[:-1] |= ac[1:] > 0
    idx = np.where(rel, np.arange(P)[:, None], 0)
    idx = np.maximum.accumulate(idx, axis=0)
    fq = np.take_along_axis(fq, idx, axis=0)
    fq[(idx == 0) & ~rel] = 0
    return fq, ac


def encode_chunks(fq, ac, chunk):
    """Returns a list of byte strings, one per chunk of `chunk` points."""
    P, N = ac.shape
    fql, acl = fq.tolist(), ac.tolist()
    sf, sa = [0] * N, [0] * N
    chunks = []
    for k0 in range(0, P, chunk):
        out = bytearray()
        for j in range(k0, min(P, k0 + chunk)):
            mask = 0
            toks = bytearray()
            fr, ar = fql[j], acl[j]
            for s in range(N):
                f, a = fr[s], ar[s]
                if f == sf[s] and a == sa[s]:
                    continue
                mask |= 1 << s
                da, df = a - sa[s], f - sf[s]
                if -3 <= da <= 4 and -8 <= df <= 7:
                    toks.append(0x80 | ((da + 3) << 4) | (df + 8))
                elif df == 0:
                    toks.append(a)
                elif -128 <= df <= 127:
                    toks += bytes((0x20 | a, df & 0xFF))
                else:
                    toks += bytes((0x40 | a, f & 0xFF, f >> 8))
                sf[s], sa[s] = f, a
            out.append(mask & 0xFF)
            if N > 8:
                out.append(mask >> 8)
            out += toks
        chunks.append(bytes(out))
    return chunks


def decode_chunks(chunks, N):
    """Reference decoder: returns (fq, ac) arrays."""
    sf, sa = [0] * N, [0] * N
    F, Av = [], []
    for data in chunks:
        p = 0
        while p < len(data):
            mask = data[p]; p += 1
            if N > 8:
                mask |= data[p] << 8; p += 1
            for s in range(N):
                if mask & (1 << s):
                    b = data[p]; p += 1
                    if b & 0x80:
                        sa[s] += ((b >> 4) & 7) - 3
                        sf[s] += (b & 15) - 8
                    else:
                        sa[s] = b & 31
                        m = (b >> 5) & 3
                        if m == 1:
                            d = data[p]; p += 1
                            sf[s] += d - 256 if d > 127 else d
                        elif m == 2:
                            sf[s] = data[p] | (data[p + 1] << 8); p += 2
            F.append(list(sf)); Av.append(list(sa))
    return np.array(F, np.int64).reshape(-1, N), np.array(Av, np.int64).reshape(-1, N)


def synthesize(fq, ac, hop_ms, chunk, sr=44100, seed=3):
    """Renders what the MakeCode player plays (same chunking, cross-fades and ramps)."""
    P, N = ac.shape
    VT = vol_table()
    rng = np.random.default_rng(seed)
    out = np.zeros(int((P * hop_ms / 1000.0 + 0.2) * sr) + 1, np.float64)
    hz = np.vectorize(code_hz)(fq) if P else fq
    vol = np.array(VT)[ac]
    for k0 in range(0, P, chunk):
        n = min(chunk, P - k0)
        lead = 1 if k0 > 0 else 0
        for s in range(N):
            seg_v = vol[k0:k0 + n, s]
            if not seg_v.any() and not (lead and vol[k0 - 1, s]):
                continue
            ins = []
            if lead:
                ins.append((hz[k0 - 1, s], hz[k0, s], 0, vol[k0, s]))
            for j in range(k0, k0 + n):
                if j < k0 + n - 1:
                    ins.append((hz[j, s], hz[j + 1, s], vol[j, s], vol[j + 1, s]))
                else:
                    ins.append((hz[j, s], hz[j, s], vol[j, s], 0))
            t = (k0 - lead) * hop_ms / 1000.0
            phase = rng.uniform(0, 2 * np.pi)
            for f0, f1, v0, v1 in ins:
                a = int(round(t * sr))
                b = int(round((t + hop_ms / 1000.0) * sr))
                t += hop_ms / 1000.0
                m = b - a
                if m <= 0:
                    continue
                tt = np.arange(m) / m
                ph = phase + np.cumsum(2 * np.pi * (f0 + (f1 - f0) * tt) / sr)
                phase = float(ph[-1]) % (2 * np.pi)
                if v0 or v1:
                    out[a:b] += np.sin(ph) * ((v0 + (v1 - v0) * tt) / 4096.0)
    return out.astype(np.float32)


def write_wav(path, pcm, sr):
    import wave
    x = np.clip(pcm, -1, 1)
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(sr)
        w.writeframes((x * 32767).astype("<i2").tobytes())
