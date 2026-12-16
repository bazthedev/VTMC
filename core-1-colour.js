// ===================== colour (port of vtmc/colour.py) =====================
const DEFAULT_PALETTE = new Uint8Array([
    0x00, 0x00, 0x00, 0xFF, 0xFF, 0xFF, 0xFF, 0x21, 0x21, 0xFF, 0x93, 0xC4,
    0xFF, 0x81, 0x35, 0xFF, 0xF6, 0x09, 0x24, 0x9C, 0xA3, 0x78, 0xDC, 0x52,
    0x00, 0x3F, 0xAD, 0x87, 0xF2, 0xFF, 0x8E, 0x2E, 0xC4, 0xA4, 0x83, 0x9F,
    0x5C, 0x40, 0x6C, 0xE5, 0xCD, 0xC4, 0x91, 0x46, 0x3D, 0x00, 0x00, 0x00]);
const LIN = new Float32Array(256);
for (let i = 0; i < 256; i++) { const c = i / 255; LIN[i] = c <= 0.04045 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4); }
const M1 = [[0.4122214708, 0.5363325363, 0.0514459929], [0.2119034982, 0.6806995451, 0.1073969566], [0.0883024619, 0.2817188376, 0.6299787005]];
const M2 = [[0.2104542553, 0.7936177850, -0.0040720468], [1.9779984951, -2.4285922050, 0.4505937099], [0.0259040371, 0.7827717662, -0.8086757660]];
function inv3(m) {
    const [a, b, c] = m[0], [d, e, f] = m[1], [g, h, i] = m[2];
    const A = e * i - f * h, B = -(d * i - f * g), Cc = d * h - e * g;
    const det = a * A + b * B + c * Cc;
    return [[A / det, -(b * i - c * h) / det, (b * f - c * e) / det],
            [B / det, (a * i - c * g) / det, -(a * f - c * d) / det],
            [Cc / det, -(a * h - b * g) / det, (a * e - b * d) / det]];
}
const M1I = inv3(M1), M2I = inv3(M2);

/** rgb: Uint8Array with `stride` bytes per pixel (3 or 4). Returns Float32Array n*3 (L,a,b). */
function rgbToOklab(rgb, n, stride) {
    stride = stride || 3;
    const out = new Float32Array(n * 3);
    for (let i = 0, p = 0; i < n; i++, p += stride) {
        const r = LIN[rgb[p]], g = LIN[rgb[p + 1]], b = LIN[rgb[p + 2]];
        const l = Math.cbrt(M1[0][0] * r + M1[0][1] * g + M1[0][2] * b);
        const m = Math.cbrt(M1[1][0] * r + M1[1][1] * g + M1[1][2] * b);
        const s = Math.cbrt(M1[2][0] * r + M1[2][1] * g + M1[2][2] * b);
        out[3 * i] = M2[0][0] * l + M2[0][1] * m + M2[0][2] * s;
        out[3 * i + 1] = M2[1][0] * l + M2[1][1] * m + M2[1][2] * s;
        out[3 * i + 2] = M2[2][0] * l + M2[2][1] * m + M2[2][2] * s;
    }
    return out;
}
function oklabToRgb(L, A, B) {
    const l = M2I[0][0] * L + M2I[0][1] * A + M2I[0][2] * B;
    const m = M2I[1][0] * L + M2I[1][1] * A + M2I[1][2] * B;
    const s = M2I[2][0] * L + M2I[2][1] * A + M2I[2][2] * B;
    const l3 = l * l * l, m3 = m * m * m, s3 = s * s * s;
    const res = [];
    for (let k = 0; k < 3; k++) {
        let v = M1I[k][0] * l3 + M1I[k][1] * m3 + M1I[k][2] * s3;
        v = Math.min(1, Math.max(0, v));
        v = v <= 0.0031308 ? 12.92 * v : 1.055 * Math.pow(v, 1 / 2.4) - 0.055;
        res.push(Math.min(255, Math.max(0, Math.round(v * 255))));
    }
    return res;
}
function labHist(lab, n) {
    const h = new Float32Array(288);
    for (let i = 0; i < n; i++) {
        const L = Math.min(7, Math.max(0, Math.floor(lab[3 * i] * 8)));
        const a = Math.min(5, Math.max(0, Math.floor((lab[3 * i + 1] + 0.2) / 0.4 * 6)));
        const b = Math.min(5, Math.max(0, Math.floor((lab[3 * i + 2] + 0.2) / 0.4 * 6)));
        h[L * 36 + a * 6 + b]++;
    }
    for (let i = 0; i < 288; i++) h[i] /= Math.max(1, n);
    return h;
}
function mulberry32(a) {
    return function () {
        a |= 0; a = a + 0x6D2B79F5 | 0;
        let t = Math.imul(a ^ a >>> 15, 1 | a);
        t = t + Math.imul(t ^ t >>> 7, 61 | t) ^ t;
        return ((t ^ t >>> 14) >>> 0) / 4294967296;
    };
}
/** x: Float32Array n*3; fixed: array of [L,a,b] centroids that never move. */
function kmeans(x, n, k, fixed, iters, seed) {
    iters = iters || 24;
    const rnd = mulberry32(seed || 1);
    const C = new Float64Array(k * 3);
    const nf = fixed ? fixed.length : 0;
    const d2 = new Float64Array(n);
    const dist = (i, c) => { const a = x[3 * i] - C[3 * c], b = x[3 * i + 1] - C[3 * c + 1], e = x[3 * i + 2] - C[3 * c + 2]; return a * a + b * b + e * e; };
    let start;
    if (nf) { for (let c = 0; c < nf; c++) for (let j = 0; j < 3; j++) C[3 * c + j] = fixed[c][j]; start = nf; }
    else { const i = Math.floor(rnd() * n); for (let j = 0; j < 3; j++) C[j] = x[3 * i + j]; start = 1; }
    for (let i = 0; i < n; i++) { let m = Infinity; for (let c = 0; c < start; c++) m = Math.min(m, dist(i, c)); d2[i] = m; }
    for (let c = start; c < k; c++) {
        let tot = 0; for (let i = 0; i < n; i++) tot += d2[i];
        if (tot <= 1e-12) { for (let j = 0; j < 3; j++) C[3 * c + j] = C[3 * (c - 1) + j]; continue; }
        let r = rnd() * tot, pick = n - 1;
        for (let i = 0; i < n; i++) { r -= d2[i]; if (r <= 0) { pick = i; break; } }
        for (let j = 0; j < 3; j++) C[3 * c + j] = x[3 * pick + j];
        for (let i = 0; i < n; i++) d2[i] = Math.min(d2[i], dist(i, c));
    }
    const assign = new Int32Array(n), dmin = new Float64Array(n);
    for (let it = 0; it < iters; it++) {
        for (let i = 0; i < n; i++) {
            let best = 0, bd = Infinity;
            for (let c = 0; c < k; c++) { const d = dist(i, c); if (d < bd) { bd = d; best = c; } }
            assign[i] = best; dmin[i] = bd;
        }
        let moved = 0;
        const sum = new Float64Array(k * 3), cnt = new Int32Array(k);
        for (let i = 0; i < n; i++) { const c = assign[i]; cnt[c]++; for (let j = 0; j < 3; j++) sum[3 * c + j] += x[3 * i + j]; }
        for (let c = nf; c < k; c++) {
            let nc;
            if (cnt[c]) nc = [sum[3 * c] / cnt[c], sum[3 * c + 1] / cnt[c], sum[3 * c + 2] / cnt[c]];
            else { let wi = 0; for (let i = 1; i < n; i++) if (dmin[i] > dmin[wi]) wi = i; nc = [x[3 * wi], x[3 * wi + 1], x[3 * wi + 2]]; dmin[wi] = 0; }
            for (let j = 0; j < 3; j++) { moved = Math.max(moved, Math.abs(nc[j] - C[3 * c + j])); C[3 * c + j] = nc[j]; }
        }
        if (moved < 1e-4) break;
    }
    return C;
}
function palToLab(pal) { return rgbToOklab(pal, pal.length / 3, 3); }
function matchOrder(prev, pal, keep0) {
    const pl = palToLab(prev), nl = palToLab(pal);
    const pairs = [];
    for (let i = 0; i < 16; i++) for (let j = 0; j < 16; j++) {
        const a = nl[3 * i] - pl[3 * j], b = nl[3 * i + 1] - pl[3 * j + 1], c = nl[3 * i + 2] - pl[3 * j + 2];
        pairs.push([Math.sqrt(a * a + b * b + c * c), i, j]);
    }
    pairs.sort((p, q) => p[0] - q[0]);
    const out = new Uint8Array(48), un = new Set(), up = new Set();
    let worst = 0;
    if (keep0) { out.set(pal.subarray(0, 3), 0); un.add(0); up.add(0); }
    for (const [d, i, j] of pairs) {
        if (un.has(i) || up.has(j)) continue;
        out.set(pal.subarray(3 * i, 3 * i + 3), 3 * j); un.add(i); up.add(j);
        worst = Math.max(worst, d);
        if (un.size === 16) break;
    }
    return { pal: out, worst };
}
/** Palette for one segment from its frames' pixel samples. */
function segmentPalette(sampleList, k, blackFixed, rnd) {
    let total = 0;
    for (const sm of sampleList) total += sm.length / 3;
    const keepP = Math.min(1, 30000 / Math.max(1, total)), pts = [];
    for (const sm of sampleList) for (let i = 0; i < sm.length; i += 3) if (keepP >= 1 || rnd() < keepP) pts.push(sm[i], sm[i + 1], sm[i + 2]);
    const x = Float32Array.from(pts);
    const Cc = kmeans(x, x.length / 3, k, blackFixed ? [[0, 0, 0]] : null);
    const pal = new Uint8Array(48);
    for (let c = 0; c < k; c++) pal.set(oklabToRgb(Cc[3 * c], Cc[3 * c + 1], Cc[3 * c + 2]), 3 * c);
    if (blackFixed) pal[0] = pal[1] = pal[2] = 0;
    const usable = new Array(16).fill(false);
    for (let c = 0; c < k; c++) usable[c] = true;
    return { pal, usable };
}
/** Reorders pal like prev; returns null if it is practically the same palette. */
function continuePalette(prev, pal, k, blackFixed) {
    if (!prev) return pal;
    if (k === 16) { const r = matchOrder(prev, pal, blackFixed); return r.worst < 0.02 ? null : r.pal; }
    const pad = (p) => { const q = new Uint8Array(48); q.set(p.subarray(0, 3 * k)); for (let c = k; c < 16; c++) q.set(p.subarray(0, 3), 3 * c); return q; };
    return matchOrder(pad(prev), pad(pal), blackFixed).worst < 0.02 ? null : pal;
}
/** Returns [{start, pal: Uint8Array(48), usable: bool[16]}]. */
function planPalettes(hists, samples, mode, blackFixed, colours, opts) {
    opts = opts || {};
    const cut = opts.cut || 0.5, drift = opts.drift || 0.75, minLen = opts.minLen || 6;
    const T = hists.length;
    if (mode === "fixed") {
        const u = new Array(16).fill(true); u[0] = false;
        return [{ start: 0, pal: DEFAULT_PALETTE.slice(), usable: u }];
    }
    const segs = [0];
    if (mode === "scene") {
        let acc = Float32Array.from(hists[0]), n = 1;
        for (let t = 1; t < T; t++) {
            let dc = 0, dd = 0;
            for (let i = 0; i < 288; i++) { dc += Math.abs(hists[t][i] - hists[t - 1][i]); dd += Math.abs(hists[t][i] - acc[i] / n); }
            if (dc > cut || (dd > drift && t - segs[segs.length - 1] >= minLen)) { segs.push(t); acc = Float32Array.from(hists[t]); n = 1; }
            else { for (let i = 0; i < 288; i++) acc[i] += hists[t][i]; n++; }
        }
    }
    const rnd = mulberry32(7);
    const k = Math.max(2, Math.min(16, colours || 16));
    const fixed = blackFixed ? [[0, 0, 0]] : null;
    const plans = [];
    let prev = null;
    for (let s = 0; s < segs.length; s++) {
        const s0 = segs[s], s1 = s + 1 < segs.length ? segs[s + 1] : T;
        let total = 0;
        for (let t = s0; t < s1; t++) total += samples[t].length / 3;
        const keepP = Math.min(1, 30000 / total);
        const pts = [];
        for (let t = s0; t < s1; t++) {
            const sm = samples[t];
            for (let i = 0; i < sm.length; i += 3) if (keepP >= 1 || rnd() < keepP) pts.push(sm[i], sm[i + 1], sm[i + 2]);
        }
        const x = Float32Array.from(pts);
        const C = kmeans(x, x.length / 3, k, fixed);
        let pal = new Uint8Array(48);
        for (let c = 0; c < k; c++) pal.set(oklabToRgb(C[3 * c], C[3 * c + 1], C[3 * c + 2]), 3 * c);
        if (blackFixed) pal[0] = pal[1] = pal[2] = 0;
        const usable = new Array(16).fill(false);
        for (let c = 0; c < k; c++) usable[c] = true;
        if (prev) {
            if (k === 16) {
                const r = matchOrder(prev, pal, blackFixed);
                if (r.worst < 0.02) continue;
                pal = r.pal;
            } else {
                const pad = (p) => { const q = new Uint8Array(48); q.set(p.subarray(0, 3 * k)); for (let c = k; c < 16; c++) q.set(p.subarray(0, 3), 3 * c); return q; };
                if (matchOrder(pad(prev), pad(pal), blackFixed).worst < 0.02) continue;
            }
        }
        plans.push({ start: s0, pal, usable });
        prev = pal;
        if (opts.progress) opts.progress((s + 1) / segs.length);
    }
    return plans;
}
const BAYER8 = [0, 32, 8, 40, 2, 34, 10, 42, 48, 16, 56, 24, 50, 18, 58, 26, 12, 44, 4, 36, 14, 46, 6, 38,
    60, 28, 52, 20, 62, 30, 54, 22, 3, 35, 11, 43, 1, 33, 9, 41, 51, 19, 59, 27, 49, 17, 57, 25,
    15, 47, 7, 39, 13, 45, 5, 37, 63, 31, 55, 23, 61, 29, 53, 21];
class Quantizer {
    constructor(pal, usable, w, h, dither, stability) {
        this.lab = palToLab(pal);
        this.usable = usable;
        this.stab = stability === undefined ? 0.03 : stability;
        this.n = w * h;
        this.offset = null;
        if (dither > 0) {
            const ul = [];
            for (let c = 0; c < 16; c++) if (usable[c]) ul.push(c);
            const nn = [];
            for (const a of ul) {
                let m = Infinity;
                for (const b of ul) if (a !== b) {
                    const d = Math.hypot(this.lab[3 * a] - this.lab[3 * b], this.lab[3 * a + 1] - this.lab[3 * b + 1], this.lab[3 * a + 2] - this.lab[3 * b + 2]);
                    if (d >= 1e-3) m = Math.min(m, d);
                }
                if (isFinite(m)) nn.push(m);
            }
            nn.sort((p, q) => p - q);
            const spread = dither * (nn.length ? nn[nn.length >> 1] : 0.1);
            this.offset = new Float32Array(this.n * 3);
            for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) {
                const i = y * w + x, b = BAYER8[(y & 7) * 8 + (x & 7)], r = BAYER8[(7 - (x & 7)) * 8 + (y & 7)], t = BAYER8[(x & 7) * 8 + (y & 7)];
                this.offset[3 * i] = ((b + 0.5) / 64 - 0.5) * spread;
                this.offset[3 * i + 1] = ((r + 0.5) / 64 - 0.5) * spread * 0.6;
                this.offset[3 * i + 2] = ((t + 0.5) / 64 - 0.5) * spread * 0.6;
            }
        }
    }
    quantize(lab, prev) {
        const n = this.n, P = this.lab, U = this.usable, off = this.offset, stab = this.stab;
        const out = new Uint8Array(n);
        for (let i = 0; i < n; i++) {
            let L = lab[3 * i], A = lab[3 * i + 1], B = lab[3 * i + 2];
            if (off) { L += off[3 * i]; A += off[3 * i + 1]; B += off[3 * i + 2]; }
            let best = 0, bd = Infinity;
            for (let c = 0; c < 16; c++) {
                if (!U[c]) continue;
                const a = L - P[3 * c], b = A - P[3 * c + 1], e = B - P[3 * c + 2];
                const d = a * a + b * b + e * e;
                if (d < bd) { bd = d; best = c; }
            }
            if (prev && stab > 0) {
                const p = prev[i];
                if (U[p] && p !== best) {
                    const a = L - P[3 * p], b = A - P[3 * p + 1], e = B - P[3 * p + 2];
                    if (Math.sqrt(a * a + b * b + e * e) - Math.sqrt(bd) <= stab) best = p;
                }
            }
            out[i] = best;
        }
        return out;
    }
}

// ===================== motion search (port of video_codec.motion_search) =====================
const BLOCK = 8;
function motionSearch(nw, pv, W, H, radius, penalty) {
    radius = radius || 6; penalty = penalty === undefined ? 5 : penalty;
    const BW = Math.ceil(W / BLOCK), BH = Math.ceil(H / BLOCK);
    const vecs = new Map();
    const pred = Uint8Array.from(pv);
    let anyDiff = false;
    for (let i = 0; i < nw.length; i++) if (nw[i] !== pv[i]) { anyDiff = true; break; }
    if (!anyDiff) return { vecs, pred };
    for (let by = 0; by < BH; by++) for (let bx = 0; bx < BW; bx++) {
        const y0 = by * BLOCK, x0 = bx * BLOCK, h = Math.min(BLOCK, H - y0), w = Math.min(BLOCK, W - x0);
        let best = 0;
        for (let y = 0; y < h; y++) { const r = (y0 + y) * W + x0; for (let x = 0; x < w; x++) if (nw[r + x] !== pv[r + x]) best++; }
        if (best === 0) continue;
        let bdx = 0, bdy = 0;
        for (let dy = -radius; dy <= radius; dy++) {
            if (y0 + dy < 0 || y0 + dy + h > H) continue;
            for (let dx = -radius; dx <= radius; dx++) {
                if ((dx === 0 && dy === 0) || x0 + dx < 0 || x0 + dx + w > W) continue;
                let cost = penalty;
                for (let y = 0; y < h && cost < best; y++) {
                    const r = (y0 + y) * W + x0, s = (y0 + y + dy) * W + x0 + dx;
                    for (let x = 0; x < w; x++) if (nw[r + x] !== pv[s + x]) cost++;
                }
                if (cost < best) { best = cost; bdx = dx; bdy = dy; }
            }
        }
        if (bdx || bdy) {
            vecs.set(by * BW + bx, [bdx, bdy]);
            for (let y = 0; y < h; y++) for (let x = 0; x < w; x++) pred[(y0 + y) * W + x0 + x] = pv[(y0 + y + bdy) * W + x0 + x + bdx];
        }
    }
    return { vecs, pred };
}
