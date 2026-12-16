// ===================== range-coded video (port of vtmc/rc_video.py) =====================
const PBITS = 11, PONE = 1 << PBITS, SHIFT = 4, KMAX = 23, LMB = KMAX + 1, LENSZ = LMB + LMB * LMB;
const C = {};
let NCTX = 0;
for (const [name, size] of [["PAL", 1], ["MOT", 1], ["END", 1], ["MVSAME", 1], ["MV", 4], ["MVX", 16],
    ["MVY", 16], ["CAND", 10], ["COL", 16], ["SKIP", 2 * LENSZ], ["RUN", 3 * LENSZ]]) { C[name] = NCTX; NCTX += size; }

class ByteOut {
    constructor() { this.buf = new Uint8Array(1 << 16); this.n = 0; }
    push(b) { if (this.n === this.buf.length) { const nb = new Uint8Array(this.buf.length * 2); nb.set(this.buf); this.buf = nb; } this.buf[this.n++] = b; }
    bytes() { return this.buf.slice(0, this.n); }
}
class RcEncoder {
    constructor() { this.p = new Uint16Array(NCTX).fill(PONE >> 1); this.start(); }
    start() { this.low = 0; this.range = 0xFFFFFF; this.cache = 0; this.cacheSize = 1; this.out = new ByteOut(); }
    shiftLow() {
        const low = this.low;
        if (low < 0xFF0000 || low >= 0x1000000) {
            const carry = low >= 0x1000000 ? 1 : 0;
            let temp = this.cache;
            do { this.out.push((temp + carry) & 0xFF); temp = 0xFF; } while (--this.cacheSize !== 0);
            this.cache = (low >>> 16) & 0xFF;
        }
        this.cacheSize++;
        this.low = (low & 0xFFFF) * 256;
    }
    bit(ci, b) {
        const p = this.p[ci], bound = (this.range >>> PBITS) * p;
        if (b) { this.low += bound; this.range -= bound; this.p[ci] = p - (p >> SHIFT); }
        else { this.range = bound; this.p[ci] = p + ((PONE - p) >> SHIFT); }
        while (this.range < 0x10000) { this.range *= 256; this.shiftLow(); }
    }
    dbit(b) {
        const bound = (this.range >>> PBITS) * (PONE >> 1);
        if (b) { this.low += bound; this.range -= bound; } else this.range = bound;
        while (this.range < 0x10000) { this.range *= 256; this.shiftLow(); }
    }
    length(base, v) {
        v += 1;
        const k = 31 - Math.clz32(v);
        for (let i = 0; i < k; i++) this.bit(base + i, 1);
        if (k < KMAX) this.bit(base + k, 0);
        for (let i = 0; i < k; i++) this.bit(base + LMB + k * LMB + i, (v >> (k - 1 - i)) & 1);
    }
    tree(base, bits, v) {
        let m = 1;
        for (let i = bits - 1; i >= 0; i--) { const b = (v >> i) & 1; this.bit(base + m, b); m = (m << 1) | b; }
    }
    finish() { for (let i = 0; i < 4; i++) this.shiftLow(); const out = this.out.bytes(); this.start(); return out; }
}
class RcDecoder {
    constructor() { this.p = new Uint16Array(NCTX).fill(PONE >> 1); }
    start(buf) { this.buf = buf; this.pos = 4; this.range = 0xFFFFFF; this.code = (buf[1] << 16) | (buf[2] << 8) | buf[3]; }
    next() { const b = this.pos < this.buf.length ? this.buf[this.pos] : 0; this.pos++; return b; }
    bit(ci) {
        const p = this.p[ci], bound = (this.range >>> PBITS) * p;
        let r;
        if (this.code < bound) { this.range = bound; this.p[ci] = p + ((PONE - p) >> SHIFT); r = 0; }
        else { this.code -= bound; this.range -= bound; this.p[ci] = p - (p >> SHIFT); r = 1; }
        while (this.range < 0x10000) { this.range *= 256; this.code = this.code * 256 + this.next(); }
        return r;
    }
    dbit() {
        const bound = (this.range >>> PBITS) * (PONE >> 1);
        let r = 0;
        if (this.code < bound) this.range = bound; else { this.code -= bound; this.range -= bound; r = 1; }
        while (this.range < 0x10000) { this.range *= 256; this.code = this.code * 256 + this.next(); }
        return r;
    }
    length(base) {
        let k = 0;
        while (k < KMAX && this.bit(base + k)) k++;
        let v = 1;
        for (let i = 0; i < k; i++) v = (v << 1) | this.bit(base + LMB + k * LMB + i);
        return v - 1;
    }
    tree(base, bits) { let m = 1; for (let i = 0; i < bits; i++) m = (m << 1) | this.bit(base + m); return m - (1 << bits); }
}
function candidates(nv, pv, p, x, y, W, out) {
    const pc = pv[p];
    let n = 0;
    const add = (c) => { if (c < 0 || c === pc) return; for (let i = 0; i < n; i++) if (out[i] === c) return; out[n++] = c; };
    add(y > 0 ? nv[p - W] : -1);
    add(x > 0 ? nv[p - 1] : -1);
    add(y > 0 && x + 1 < W ? nv[p - W + 1] : -1);
    add(x + 1 < W ? pv[p + 1] : -1);
    add(y > 0 && x > 0 ? nv[p - W - 1] : -1);
    return n;
}
/** newIdx, pred: Uint8Array; palette: Uint8Array(48)|null; vecs: Map|null */
function encodeFrame(enc, nv, pv, W, palette, vecs) {
    const N = nv.length, H = N / W;
    enc.bit(C.PAL, palette ? 1 : 0);
    if (palette) for (let i = 0; i < 48; i++) for (let b = 7; b >= 0; b--) enc.dbit((palette[i] >> b) & 1);
    const hasMv = vecs && vecs.size > 0;
    enc.bit(C.MOT, hasMv ? 1 : 0);
    if (hasMv) {
        const BW = Math.ceil(W / BLOCK), BH = Math.ceil(H / BLOCK);
        const row = new Uint8Array(BW);
        let lx = 0, ly = 0;
        for (let by = 0; by < BH; by++) {
            let left = 0;
            for (let bx = 0; bx < BW; bx++) {
                const v = vecs.get(by * BW + bx), moved = v ? 1 : 0;
                enc.bit(C.MV + left + 2 * row[bx], moved);
                if (moved) {
                    const same = v[0] === lx && v[1] === ly ? 1 : 0;
                    enc.bit(C.MVSAME, same);
                    if (!same) { enc.tree(C.MVX, 4, v[0] + 8); enc.tree(C.MVY, 4, v[1] + 8); lx = v[0]; ly = v[1]; }
                }
                row[bx] = moved; left = moved;
            }
        }
    }
    // next changed position and end of same-colour run, computed backwards
    const nextCh = new Int32Array(N + 1), runEnd = new Int32Array(N);
    nextCh[N] = N;
    for (let i = N - 1; i >= 0; i--) nextCh[i] = nv[i] !== pv[i] ? i : nextCh[i + 1];
    runEnd[N - 1] = N;
    for (let i = N - 2; i >= 0; i--) runEnd[i] = nv[i] === nv[i + 1] ? runEnd[i + 1] : i + 1;
    const cand = [0, 0, 0, 0, 0];
    let p = 0, last1 = 0;
    for (;;) {
        const q = p < N ? nextCh[p] : N;
        if (q >= N) { enc.bit(C.END, 1); break; }
        enc.bit(C.END, 0);
        enc.length(C.SKIP + last1 * LENSZ, q - p);
        p = q;
        const y = Math.floor(p / W), x = p - y * W, col = nv[p];
        const nc = candidates(nv, pv, p, x, y, W, cand);
        const sit = y > 0 && x > 0 && nv[p - W] === nv[p - 1] ? 1 : 0;
        let src = 2;
        for (let i = 0; i < nc; i++) {
            const hit = cand[i] === col;
            enc.bit(C.CAND + i * 2 + sit, hit ? 1 : 0);
            if (hit) { src = i === 0 ? 0 : 1; break; }
        }
        if (src === 2) enc.tree(C.COL, 4, col);
        const r = runEnd[p] - p;
        enc.length(C.RUN + src * LENSZ, r - 1);
        last1 = r === 1 ? 1 : 0;
        p += r;
    }
}
/** Reference decoder (mirrors the MakeCode player). img updated in place. Returns palette or null. */
function decodeFrame(dec, img, W) {
    const N = img.length, H = N / W;
    let pal = null;
    if (dec.bit(C.PAL)) {
        pal = new Uint8Array(48);
        for (let i = 0; i < 48; i++) { let v = 0; for (let b = 0; b < 8; b++) v = (v << 1) | dec.dbit(); pal[i] = v; }
    }
    if (dec.bit(C.MOT)) {
        const prev = Uint8Array.from(img);
        const BW = Math.ceil(W / BLOCK), BH = Math.ceil(H / BLOCK);
        const row = new Uint8Array(BW);
        let lx = 0, ly = 0;
        for (let by = 0; by < BH; by++) {
            let left = 0;
            for (let bx = 0; bx < BW; bx++) {
                const moved = dec.bit(C.MV + left + 2 * row[bx]);
                if (moved) {
                    if (!dec.bit(C.MVSAME)) { lx = dec.tree(C.MVX, 4) - 8; ly = dec.tree(C.MVY, 4) - 8; }
                    const y0 = by * BLOCK, x0 = bx * BLOCK, h = Math.min(BLOCK, H - y0), w = Math.min(BLOCK, W - x0);
                    for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) img[(y0 + y) * W + x0 + x] = prev[(y0 + y + ly) * W + x0 + x + lx];
                }
                row[bx] = moved; left = moved;
            }
        }
    }
    const cand = [0, 0, 0, 0, 0];
    let p = 0, last1 = 0;
    while (!dec.bit(C.END)) {
        p += dec.length(C.SKIP + last1 * LENSZ);
        const y = Math.floor(p / W), x = p - y * W;
        const nc = candidates(img, img, p, x, y, W, cand);
        const sit = y > 0 && x > 0 && img[p - W] === img[p - 1] ? 1 : 0;
        let col = -1, src = 2;
        for (let i = 0; i < nc; i++) if (dec.bit(C.CAND + i * 2 + sit)) { col = cand[i]; src = i === 0 ? 0 : 1; break; }
        if (col < 0) col = dec.tree(C.COL, 4);
        const r = 1 + dec.length(C.RUN + src * LENSZ);
        img.fill(col, p, p + r);
        last1 = r === 1 ? 1 : 0;
        p += r;
    }
    return pal;
}

// ===================== text packing (port of vtmc/pack.py) =====================
const B64C = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
function toB64(bytes, line) {
    line = line || 120;
    let s = "";
    const parts = [];
    for (let i = 0; i < bytes.length; i += 3) {
        const a = bytes[i], b = i + 1 < bytes.length ? bytes[i + 1] : 0, c = i + 2 < bytes.length ? bytes[i + 2] : 0;
        const n = (a << 16) | (b << 8) | c;
        s += B64C[n >> 18] + B64C[(n >> 12) & 63];
        if (i + 1 < bytes.length) s += B64C[(n >> 6) & 63];
        if (i + 2 < bytes.length) s += B64C[n & 63];
        if (s.length >= 4096) { parts.push(s); s = ""; }
    }
    parts.push(s);
    const all = parts.join("");
    const lines = [];
    for (let i = 0; i < all.length; i += line) lines.push(all.slice(i, i + line));
    return lines.join("\n");
}
const B64LUT = new Int16Array(128).fill(-1);
for (let i = 0; i < 64; i++) B64LUT[B64C.charCodeAt(i)] = i;
function fromB64(s) {
    let valid = 0;
    for (let i = 0; i < s.length; i++) { const c = s.charCodeAt(i); if (c < 128 && B64LUT[c] >= 0) valid++; }
    const out = new Uint8Array((valid * 6) >> 3);
    let acc = 0, bits = 0, o = 0;
    for (let i = 0; i < s.length; i++) {
        const c = s.charCodeAt(i);
        if (c >= 128 || B64LUT[c] < 0) continue;
        acc = ((acc << 6) | B64LUT[c]) & 0xFFFFFF; bits += 6;
        if (bits >= 8) { bits -= 8; out[o++] = (acc >> bits) & 0xFF; }
    }
    return out;
}
function pushVarint(out, n) { while (n >= 0x80) { out.push((n & 0x7F) | 0x80); n = Math.floor(n / 128); } out.push(n); }
function lzCompress(data) {
    const n = data.length, out = new ByteOut();
    pushVarint(out, n);
    const table = new Map();
    let i = 0, litStart = 0;
    const key = (k) => data[k] | (data[k + 1] << 8) | (data[k + 2] << 16) | (data[k + 3] * 16777216);
    const emit = (litEnd, off, mlen) => {
        const L = litEnd - litStart, m = mlen ? mlen - 4 : 0;
        out.push((Math.min(L, 15) << 4) | Math.min(m, 15));
        if (L >= 15) pushVarint(out, L - 15);
        for (let k = litStart; k < litEnd; k++) out.push(data[k]);
        if (mlen) { out.push(off & 0xFF); out.push(off >> 8); if (m >= 15) pushVarint(out, m - 15); }
    };
    while (i + 4 <= n) {
        const kk = key(i);
        let cands = table.get(kk), bestLen = 0, bestOff = 0;
        if (cands) {
            for (let c = cands.length - 1; c >= 0; c--) {
                const off = i - cands[c];
                if (off > 65535) break;
                let l = 4;
                while (i + l < n && data[cands[c] + l] === data[i + l]) l++;
                if (l > bestLen) { bestLen = l; bestOff = off; }
            }
            cands.push(i);
            if (cands.length > 48) cands.splice(0, 24);
        } else table.set(kk, [i]);
        if (bestLen >= 4) {
            emit(i, bestOff, bestLen);
            const end = i + bestLen;
            for (let k = i + 1; k < Math.min(end, n - 3); k++) { const kk2 = key(k); const c2 = table.get(kk2); if (c2) c2.push(k); else table.set(kk2, [k]); }
            i = end; litStart = i;
        } else i++;
    }
    if (litStart < n || n === 0) emit(n, 0, 0);
    return out.bytes();
}
function lzDecompress(src) {
    let ip = 0;
    const rv = () => { let v = 0, sh = 1, c; do { c = src[ip++]; v += (c & 0x7F) * sh; sh *= 128; } while (c & 0x80); return v; };
    const n = rv(), dst = new Uint8Array(n);
    let op = 0;
    while (ip < src.length) {
        const t = src[ip++];
        let L = t >> 4;
        if (L === 15) L += rv();
        for (let k = 0; k < L; k++) dst[op++] = src[ip++];
        if (ip >= src.length) break;
        const off = src[ip] | (src[ip + 1] << 8); ip += 2;
        let m = (t & 15) + 4;
        if ((t & 15) === 15) m += rv();
        for (let k = 0; k < m; k++) { dst[op] = dst[op - off]; op++; }
    }
    return dst;
}

// ===================== LMS audio codec (port of vtmc/lms_codec.py) =====================
const SLICE = 20;
const SF_TAB = []; for (let s = 0; s < 16; s++) SF_TAB.push(Math.round(Math.pow(s + 1, 2.75)));
function levels(nMag, top, gamma) { const out = []; for (let k = 0; k < nMag; k++) { const m = top * Math.pow((k + 0.5) / nMag, gamma); out.push(m, -m); } return out; }
const DQ = { 3: [0.75, -0.75, 2.5, -2.5, 4.5, -4.5, 7.0, -7.0], 4: levels(8, 11.0, 1.2), 5: levels(16, 15.0, 1.2) };
const roundHalfAway = (v) => v < 0 ? -Math.floor(-v + 0.5) : Math.floor(v + 0.5);
function dequantTable(bits) { return SF_TAB.map(sf => DQ[bits].map(d => roundHalfAway(sf * d))); }
function quantLut(bits) {
    const lv = DQ[bits], lut = new Uint8Array(321);
    for (let i = 0; i <= 320; i++) {
        const v = (i - 160) / 8;
        let best = 0, bd = Infinity;
        for (let q = 0; q < lv.length; q++) { const d = Math.abs(v - lv[q]); if (d < bd) { bd = d; best = q; } }
        lut[i] = best;
    }
    return lut;
}
/** x: Float32Array in [-1, 1]. Returns Uint8Array block. */
function lmsEncodeBlock(x, bits) {
    const n = x.length, dq = dequantTable(bits), lut = quantLut(bits);
    const s = new Int32Array(n);
    for (let i = 0; i < n; i++) s[i] = Math.max(-32768, Math.min(32767, Math.round(x[i] * 32767)));
    let h = [0, 0, 0, 0], w = [0, 0, -(1 << 13), 1 << 14];
    const out = new ByteOut();
    for (const v of h.concat(w)) { out.push(v & 0xFF); out.push((v >> 8) & 0xFF); }
    const codes = new Uint8Array(SLICE);
    for (let a = 0; a < n; a += SLICE) {
        const m = Math.min(SLICE, n - a);
        let bestErr = Infinity, bestSf = 0, bestH = null, bestW = null;
        const bestCodes = new Uint8Array(SLICE);
        for (let sf = 0; sf < 16; sf++) {
            const H = h.slice(), Wt = w.slice(), sfv = SF_TAB[sf];
            let err = 0;
            for (let i = 0; i < m; i++) {
                const p = Math.floor((H[0] * Wt[0] + H[1] * Wt[1] + H[2] * Wt[2] + H[3] * Wt[3]) / 8192);
                const r = s[a + i] - p;
                const qi = Math.max(-160, Math.min(160, Math.round(r / sfv * 8))) + 160;
                const q = lut[qi], d = dq[sf][q];
                const rec = Math.max(-32768, Math.min(32767, p + d));
                const e = s[a + i] - rec;
                err += e * e;
                codes[i] = q;
                const dl = d >> 4;
                for (let k = 0; k < 4; k++) Wt[k] += H[k] < 0 ? -dl : dl;
                H[0] = H[1]; H[1] = H[2]; H[2] = H[3]; H[3] = rec;
                if (err >= bestErr) break;
            }
            const wpen = Math.floor((Wt[0] * Wt[0] + Wt[1] * Wt[1] + Wt[2] * Wt[2] + Wt[3] * Wt[3]) / 262144) - 0x8ff;
            err += Math.max(wpen, 0) * 4;
            if (err < bestErr) { bestErr = err; bestSf = sf; bestH = H; bestW = Wt; bestCodes.set(codes); }
        }
        h = bestH; w = bestW;
        out.push(bestSf);
        let acc = 0, nb = 0;
        for (let i = 0; i < m; i++) {
            acc |= bestCodes[i] << nb; nb += bits;
            while (nb >= 8) { out.push(acc & 0xFF); acc >>= 8; nb -= 8; }
        }
        if (nb) out.push(acc & 0xFF);
    }
    return out.bytes();
}
function s16(b, o) { const v = b[o] | (b[o + 1] << 8); return v > 32767 ? v - 65536 : v; }
function lmsDecodeBlock(data, n, bits) {
    const dq = dequantTable(bits), mask = (1 << bits) - 1;
    const h = [s16(data, 0), s16(data, 2), s16(data, 4), s16(data, 6)], w = [s16(data, 8), s16(data, 10), s16(data, 12), s16(data, 14)];
    let pos = 16;
    const out = new Float32Array(n);
    for (let a = 0; a < n; a += SLICE) {
        const m = Math.min(SLICE, n - a), sf = data[pos++];
        let acc = 0, nb = 0;
        for (let i = 0; i < m; i++) {
            while (nb < bits) { acc |= data[pos++] << nb; nb += 8; }
            const q = acc & mask; acc >>= bits; nb -= bits;
            const p = Math.floor((h[0] * w[0] + h[1] * w[1] + h[2] * w[2] + h[3] * w[3]) / 8192);
            const d = dq[sf][q];
            const rec = Math.max(-32768, Math.min(32767, p + d));
            const dl = d >> 4;
            for (let k = 0; k < 4; k++) w[k] += h[k] < 0 ? -dl : dl;
            h[0] = h[1]; h[1] = h[2]; h[2] = h[3]; h[3] = rec;
            out[a + i] = rec / 32768;
        }
    }
    return out;
}
const PCM_PRESETS = { high: [16000, 5], standard: [16000, 4], small: [11025, 4], tiny: [8000, 3] };
/** 30 Hz high-pass (2nd-order Butterworth), loudness normalisation, soft limiter. */
function pcmPrepare(x, sr, targetRms, peak) {
    targetRms = targetRms || 0.16; peak = peak || 0.97;
    const w0 = 2 * Math.PI * 30 / sr, cw = Math.cos(w0), al = Math.sin(w0) / (2 * Math.SQRT1_2);
    const b0 = (1 + cw) / 2, b1 = -(1 + cw), b2 = (1 + cw) / 2, a0 = 1 + al, a1 = -2 * cw, a2 = 1 - al;
    const y = new Float32Array(x.length);
    let x1 = 0, x2 = 0, y1 = 0, y2 = 0;
    for (let i = 0; i < x.length; i++) {
        const v = (b0 * x[i] + b1 * x1 + b2 * x2 - a1 * y1 - a2 * y2) / a0;
        x2 = x1; x1 = x[i]; y2 = y1; y1 = v; y[i] = v;
    }
    let ss = 0, cnt = 0;
    for (let i = 0; i < y.length; i++) if (Math.abs(y[i]) > 1e-4) { ss += y[i] * y[i]; cnt++; }
    const g = cnt ? targetRms / Math.sqrt(ss / cnt) : 1;
    const knee = 0.7 * peak;
    for (let i = 0; i < y.length; i++) {
        let v = y[i] * g;
        const a = Math.abs(v);
        if (a > knee) v = Math.sign(v) * (knee + (peak - knee) * Math.tanh((a - knee) / (peak - knee)));
        y[i] = v;
    }
    return y;
}
/** Returns {chunks: Uint8Array[], L, ov, n}. Async so the page stays responsive. */
async function pcmEncode(x, sr, bits, progress, chunkS, ovS) {
    const L = Math.round((chunkS || 8) * sr), ov = Math.round((ovS || 0.03) * sr), n = x.length;
    const chunks = [];
    for (let k0 = 0; k0 < n; k0 += L) {
        chunks.push(lmsEncodeBlock(x.subarray(k0, Math.min(n, k0 + L + ov)), bits));
        if (progress) progress(Math.min(1, (k0 + L) / n));
        await yieldNow();
    }
    return { chunks, L, ov, n };
}
function pcmRender(chunks, L, ov, n, bits) {
    const out = new Float32Array(n);
    chunks.forEach((data, k) => {
        const k0 = k * L, m = Math.min(n - k0, L + ov);
        const y = lmsDecodeBlock(data, m, bits);
        for (let i = 0; i < m && k0 + i < n; i++) {
            let v = y[i];
            if (k > 0 && i < ov) v = Math.floor(Math.round(v * 32768) * i / ov) / 32768;
            else if (k < chunks.length - 1 && i >= m - ov) v = Math.floor(Math.round(v * 32768) * (m - i) / ov) / 32768;
            out[k0 + i] += v;
        }
    });
    return out;
}
let _lastYield = 0;
function yieldNow(force) {
    const now = Date.now();
    if (!force && now - _lastYield < 40) return Promise.resolve();
    _lastYield = now;
    return new Promise(r => setTimeout(r, 0));
}
