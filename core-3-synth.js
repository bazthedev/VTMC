// ===================== synthesised audio (port of vtmc/audio_codec.py) =====================
const FMIN_CODE_HZ = 40, VOL_STEP_DB = 1.5, MAX_SUM = 3900, TARGET_SUM = 3300;
const ZONE_EDGES = [50, 220, 550, 1300, 3000, 7500], ZONE_SHARE = [2, 3, 3, 2, 2];
function volTable() { const t = [0]; for (let c = 1; c < 32; c++) t.push(Math.round(1024 * Math.pow(10, (c - 31) * VOL_STEP_DB / 20))); return t; }
function codeHz(c) { return Math.round(FMIN_CODE_HZ * Math.pow(2, c / 128)); }
function aWeightDb(f) {
    const f2 = f * f;
    const ra = (12194 ** 2 * f2 * f2) / ((f2 + 20.6 ** 2) * Math.sqrt((f2 + 107.7 ** 2) * (f2 + 737.9 ** 2)) * (f2 + 12194 ** 2));
    return 20 * Math.log10(Math.max(ra, 1e-12)) + 2;
}
function fft(re, im) {
    const n = re.length;
    for (let i = 1, j = 0; i < n; i++) {
        let bit = n >> 1;
        for (; j & bit; bit >>= 1) j ^= bit;
        j ^= bit;
        if (i < j) { let t = re[i]; re[i] = re[j]; re[j] = t; t = im[i]; im[i] = im[j]; im[j] = t; }
    }
    for (let len = 2; len <= n; len <<= 1) {
        const ang = -2 * Math.PI / len, wr = Math.cos(ang), wi = Math.sin(ang);
        for (let i = 0; i < n; i += len) {
            let cr = 1, ci = 0;
            for (let k = 0; k < len / 2; k++) {
                const a = i + k, b = a + len / 2;
                const tr = re[b] * cr - im[b] * ci, ti = re[b] * ci + im[b] * cr;
                re[b] = re[a] - tr; im[b] = im[a] - ti; re[a] += tr; im[a] += ti;
                const nr = cr * wr - ci * wi; ci = cr * wi + ci * wr; cr = nr;
            }
        }
    }
}
function hanning(m) { const w = new Float64Array(m); for (let i = 0; i < m; i++) w[i] = 0.5 - 0.5 * Math.cos(2 * Math.PI * i / (m - 1)); return w; }
async function findPeaks(pcm, sr, hop, nPoints, fmin, fmax, floorDb, edges, progress) {
    const configs = sr >= 16000 ? [[2048, fmin, 650], [1024, 650, fmax]] : [[1024, fmin, fmax]];
    const pad = 2048, x = new Float32Array(pad + pcm.length + pad + 4096);
    x.set(pcm, pad);
    const nz = edges.length - 1, zoneE = new Float64Array(nPoints * nz);
    const per = []; for (let j = 0; j < nPoints; j++) per.push([]);
    let done = 0;
    for (const [win, flo, fhi] of configs) {
        const w = hanning(win), nfft = win * 4;
        let ws = 0; for (let i = 0; i < win; i++) ws += w[i];
        const scale = 2 / ws;
        const kmin = Math.max(2, Math.floor(flo * nfft / sr)), kmax = Math.min(nfft / 2 - 2, Math.ceil(fhi * nfft / sr));
        const lobe = 2.5 * sr / win;
        const re = new Float64Array(nfft), im = new Float64Array(nfft);
        for (let i = 0; i < win; i++) re[i] = Math.sin(2 * Math.PI * 1000 * i / sr) * w[i];
        fft(re, im);
        let eUnit = 0; for (let k = 0; k <= nfft / 2; k++) eUnit += (re[k] * re[k] + im[k] * im[k]) * scale * scale;
        const zr = [];
        for (let zi = 0; zi < nz; zi++) {
            const lo = Math.max(edges[zi], flo), hi = Math.min(edges[zi + 1], fhi);
            if (hi > lo) zr.push([zi, Math.ceil(lo * nfft / sr), Math.ceil(hi * nfft / sr)]);
        }
        const M = kmax - kmin + 1, nb = Math.ceil(M / 8);
        const Ls = new Float64Array(M + 2), bmin = new Float64Array(nb), valley = new Float64Array(nb);
        for (let j = 0; j < nPoints; j++) {
            const st = Math.round(j * hop) + pad - (win >> 1);
            re.fill(0); im.fill(0);
            for (let i = 0; i < win; i++) re[i] = x[Math.min(x.length - 1, st + i)] * w[i];
            fft(re, im);
            for (const [zi, a, b] of zr) {
                let e = 0;
                for (let k = a; k < b; k++) e += (re[k] * re[k] + im[k] * im[k]) * scale * scale;
                zoneE[j * nz + zi] += e / eUnit;
            }
            for (let k = 0; k < M + 2; k++) { const kk = kmin - 1 + k; Ls[k] = 20 * Math.log10(Math.sqrt(re[kk] * re[kk] + im[kk] * im[kk]) * scale + 1e-10); }
            for (let b = 0; b < nb; b++) { let m = 200; for (let i = b * 8; i < Math.min(M, b * 8 + 8); i++) m = Math.min(m, Ls[i + 1]); bmin[b] = m; }
            for (let b = 0; b < nb; b++) {
                let lm = 200, rm = 200;
                for (let k = 1; k <= 6; k++) { if (b - k >= 0) lm = Math.min(lm, bmin[b - k]); if (b + k < nb) rm = Math.min(rm, bmin[b + k]); }
                valley[b] = Math.max(lm, rm);
            }
            for (let i = 0; i < M; i++) {
                const c = Ls[i + 1], l = Ls[i], r = Ls[i + 2];
                if (!(c > l && c >= r && c > floorDb)) continue;
                const den = l - 2 * c + r;
                const p = Math.max(-0.5, Math.min(0.5, den < 0 ? 0.5 * (l - r) / den : 0));
                per[j].push([(i + kmin + p) * sr / nfft, c - 0.25 * (l - r) * p, lobe, c - valley[i >> 3]]);
            }
            if ((++done & 255) === 0) { if (progress) progress(0.6 * done / (configs.length * nPoints)); await yieldNow(); }
        }
    }
    return { per, zoneE, nz };
}
function zoneSlots(slots) {
    const tot = ZONE_SHARE.reduce((a, b) => a + b, 0);
    const share = ZONE_SHARE.map(v => v * slots / tot), n = share.map(Math.floor);
    let rem = slots - n.reduce((a, b) => a + b, 0);
    const order = share.map((v, i) => [-(v - n[i]), i]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
    for (let k = 0; k < rem; k++) n[order[k][1]]++;
    if (slots >= n.length) {
        for (let i = 0; i < n.length; i++) if (n[i] === 0) n[i] = 1;
        while (n.reduce((a, b) => a + b, 0) > slots) { let mi = 0; for (let i = 1; i < n.length; i++) if (n[i] > n[mi]) mi = i; n[mi]--; }
    }
    return n;
}
async function synthAnalyze(pcm, sr, hopMs, nPoints, slots, progress) {
    const relDb = 45, floorDb = -66, minProm = 6, energy = 0.7, hop = sr * hopMs / 1000;
    const fmax = Math.min(ZONE_EDGES[ZONE_EDGES.length - 1], sr * 0.45);
    const edges = ZONE_EDGES.filter(e => e < fmax).concat([fmax]);
    const { per, zoneE, nz } = await findPeaks(pcm, sr, hop, nPoints, ZONE_EDGES[0], fmax, floorDb, edges, progress);
    const N = slots, counts = zoneSlots(N), zones = [];
    let s0 = 0;
    counts.forEach((n, zi) => { if (n) { const zs = []; for (let k = 0; k < n; k++) zs.push(s0 + k); zones.push([zi, ZONE_EDGES[zi], ZONE_EDGES[zi + 1], zs]); } s0 += n; });
    const F = new Float64Array(nPoints * N), A = new Float64Array(nPoints * N);
    const active = new Array(N).fill(false), died = new Array(N).fill(-10), curF = new Array(N).fill(1), curW = new Array(N).fill(0);
    const tol = 0.08;
    for (let j = 0; j < nPoints; j++) {
        let pk = per[j], allc = [];
        if (pk.length) {
            let mx = -Infinity; for (const q of pk) mx = Math.max(mx, q[1]);
            pk = pk.filter(q => q[1] > mx - relDb && q[3] >= minProm);
            const wg = pk.map(q => q[1] + aWeightDb(q[0]));
            const order = wg.map((v, i) => i).sort((a, b) => wg[b] - wg[a]);
            const kept = [];
            for (const i of order) {
                if (kept.some(k => Math.abs(pk[i][0] - pk[k][0]) < pk[k][2])) continue;
                kept.push(i);
                if (kept.length >= N * 3) break;
            }
            allc = kept.map(i => [pk[i][0], pk[i][1], wg[i]]);
        }
        for (const [zi, flo, fhi, zs] of zones) {
            const cands = allc.filter(c => c[0] >= flo && c[0] < fhi).slice(0, zs.length * 2);
            const used = new Array(cands.length).fill(false), cont = new Map();
            for (const s of zs.filter(s => active[s]).sort((a, b) => curW[b] - curW[a])) {
                let best = -1, bd = tol;
                const ls = Math.log2(curF[s]);
                cands.forEach((c, ci) => { if (!used[ci]) { const d = Math.abs(Math.log2(c[0]) - ls); if (d < bd) { best = ci; bd = d; } } });
                if (best >= 0) { cont.set(s, best); used[best] = true; }
            }
            const newc = []; cands.forEach((c, ci) => { if (!used[ci]) newc.push(ci); });
            const free = zs.filter(s => !active[s] && died[s] <= j - 2);
            if (newc.length && !free.length && cont.size) {
                let weakest = -1;
                for (const [s, ci] of cont) if (weakest < 0 || cands[ci][2] < cands[cont.get(weakest)][2]) weakest = s;
                if (cands[newc[0]][2] > cands[cont.get(weakest)][2] + 10) cont.delete(weakest);
            }
            for (const s of zs) {
                if (active[s] && !cont.has(s)) { active[s] = false; died[s] = j; }
                if (!cont.has(s)) F[j * N + s] = j ? F[(j - 1) * N + s] : 0;
            }
            for (const ci of newc) {
                if (!free.length) break;
                const s = free.shift(), [fc, dbc, wc] = cands[ci];
                if (j) F[(j - 1) * N + s] = fc;
                F[j * N + s] = fc; A[j * N + s] = Math.pow(10, dbc / 20); active[s] = true; curF[s] = fc; curW[s] = wc;
            }
            for (const [s, ci] of cont) { const [fc, dbc, wc] = cands[ci]; F[j * N + s] = fc; A[j * N + s] = Math.pow(10, dbc / 20); curF[s] = fc; curW[s] = wc; }
            const on = zs.filter(s => A[j * N + s] > 0);
            if (on.length && zi < nz) {
                let pks = 0; for (const s of on) pks += A[j * N + s] ** 2;
                const ez = Math.max(zoneE[j * nz + zi], pks), g = Math.pow(Math.sqrt(ez / pks), energy);
                for (const s of on) A[j * N + s] *= g;
            }
        }
        if (progress && j % 500 === 0) { progress(0.6 + 0.4 * j / nPoints); await yieldNow(); }
    }
    return { F, A };
}
function percentile(arr, q) {
    if (!arr.length) return 1;
    const s = Float64Array.from(arr).sort(), pos = q / 100 * (s.length - 1), lo = Math.floor(pos), hi = Math.min(s.length - 1, lo + 1);
    return s[lo] + (s[hi] - s[lo]) * (pos - lo);
}
function synthQuantize(F, A, P, N) {
    const S = []; for (let j = 0; j < P; j++) { let t = 0; for (let s = 0; s < N; s++) t += A[j * N + s]; if (t > 1e-6) S.push(t); }
    const ref = percentile(S, 99.5), g = TARGET_SUM / Math.max(ref, 1e-9);
    const fq = new Int32Array(P * N), ac = new Int32Array(P * N);
    for (let j = 0; j < P; j++) {
        let tot = 0; for (let s = 0; s < N; s++) tot += A[j * N + s] * g;
        const lim = tot > MAX_SUM ? MAX_SUM / tot : 1;
        for (let s = 0; s < N; s++) {
            const V = Math.min(A[j * N + s] * g * lim, 1024);
            let c = V > 0 ? Math.round(31 + 20 * Math.log10(Math.max(V, 1e-9) / 1024) / VOL_STEP_DB) : 0;
            c = Math.max(0, Math.min(31, c));
            ac[j * N + s] = j === 0 ? 0 : c;
            fq[j * N + s] = Math.max(0, Math.min(1023, Math.round(128 * Math.log2(Math.max(F[j * N + s], FMIN_CODE_HZ) / FMIN_CODE_HZ))));
        }
    }
    for (let s = 0; s < N; s++) {
        let lastRel = -1;
        for (let j = 0; j < P; j++) {
            const rel = ac[j * N + s] > 0 || (j > 0 && ac[(j - 1) * N + s] > 0) || (j + 1 < P && ac[(j + 1) * N + s] > 0);
            if (rel) lastRel = j;
            else fq[j * N + s] = lastRel >= 0 ? fq[lastRel * N + s] : 0;
        }
    }
    return { fq, ac };
}
function synthEncodeChunks(fq, ac, P, N, chunk) {
    const sf = new Int32Array(N), sa = new Int32Array(N), chunks = [];
    for (let k0 = 0; k0 < P; k0 += chunk) {
        const out = new ByteOut();
        for (let j = k0; j < Math.min(P, k0 + chunk); j++) {
            let mask = 0; const toks = [];
            for (let s = 0; s < N; s++) {
                const f = fq[j * N + s], a = ac[j * N + s];
                if (f === sf[s] && a === sa[s]) continue;
                mask |= 1 << s;
                const da = a - sa[s], df = f - sf[s];
                if (da >= -3 && da <= 4 && df >= -8 && df <= 7) toks.push(0x80 | ((da + 3) << 4) | (df + 8));
                else if (df === 0) toks.push(a);
                else if (df >= -128 && df <= 127) toks.push(0x20 | a, df & 0xFF);
                else toks.push(0x40 | a, f & 0xFF, f >> 8);
                sf[s] = f; sa[s] = a;
            }
            out.push(mask & 0xFF); if (N > 8) out.push(mask >> 8);
            for (const t of toks) out.push(t);
        }
        chunks.push(out.bytes());
    }
    return chunks;
}
function synthDecodeChunks(chunks, N) {
    const sf = new Int32Array(N), sa = new Int32Array(N), F = [], Av = [];
    for (const d of chunks) {
        let p = 0;
        while (p < d.length) {
            let mask = d[p++]; if (N > 8) mask |= d[p++] << 8;
            for (let s = 0; s < N; s++) if (mask & (1 << s)) {
                const b = d[p++];
                if (b & 0x80) { sa[s] += ((b >> 4) & 7) - 3; sf[s] += (b & 15) - 8; }
                else { sa[s] = b & 31; const m = (b >> 5) & 3; if (m === 1) { const v = d[p++]; sf[s] += v > 127 ? v - 256 : v; } else if (m === 2) { sf[s] = d[p] | (d[p + 1] << 8); p += 2; } }
            }
            F.push(...sf); Av.push(...sa);
        }
    }
    return { fq: Int32Array.from(F), ac: Int32Array.from(Av), P: F.length / N };
}
function synthRender(fq, ac, P, N, hopMs, chunk, sr) {
    sr = sr || 22050;
    const VT = volTable(), out = new Float32Array(Math.ceil((P * hopMs / 1000 + 0.2) * sr));
    const rnd = mulberry32(3), hopS = hopMs / 1000;
    for (let k0 = 0; k0 < P; k0 += chunk) {
        const n = Math.min(chunk, P - k0), lead = k0 > 0 ? 1 : 0;
        for (let s = 0; s < N; s++) {
            let any = lead && ac[(k0 - 1) * N + s] > 0;
            for (let j = k0; j < k0 + n && !any; j++) if (ac[j * N + s] > 0) any = true;
            if (!any) continue;
            const ins = [];
            if (lead) ins.push([codeHz(fq[(k0 - 1) * N + s]), codeHz(fq[k0 * N + s]), 0, VT[ac[k0 * N + s]]]);
            for (let j = k0; j < k0 + n; j++) {
                const f0 = codeHz(fq[j * N + s]), v0 = VT[ac[j * N + s]];
                if (j < k0 + n - 1) ins.push([f0, codeHz(fq[(j + 1) * N + s]), v0, VT[ac[(j + 1) * N + s]]]);
                else ins.push([f0, f0, v0, 0]);
            }
            let t = (k0 - lead) * hopS, ph = rnd() * 2 * Math.PI;
            for (const [f0, f1, v0, v1] of ins) {
                const a = Math.round(t * sr), b = Math.round((t + hopS) * sr), m = b - a;
                t += hopS;
                for (let i = 0; i < m; i++) {
                    const tt = i / m;
                    ph += 2 * Math.PI * (f0 + (f1 - f0) * tt) / sr;
                    if ((v0 || v1) && a + i < out.length) out[a + i] += Math.sin(ph) * (v0 + (v1 - v0) * tt) / 4096;
                }
                ph %= 2 * Math.PI;
            }
        }
    }
    return out;
}
