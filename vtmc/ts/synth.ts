    // ---------------- synthesised audio (sine tones, queuePlayInstructions) ----------------
    //% shim=music::queuePlayInstructions
    function queuePlayInstructions(timeDelta: number, buf: Buffer) { }

    const HOP = $HOP
    const CHUNK = $CHUNK
    const SLOTS = $SLOTS
    const POINTS = $POINTS
    const LOOKAHEAD = 400
    const VT = [$VT]
    let aNext = 0
    const fc: number[] = []
    const ac: number[] = []
    const lastF: number[] = []
    const lastA: number[] = []

    function hz(code: number): number {
        return Math.round(40 * Math.pow(2, code / 128))
    }

    function ins(b: Buffer, i: number, f0: number, f1: number, v0: number, v1: number) {
        const o = i * 12
        b[o] = 3 // sine
        b[o + 1] = 0
        b.setNumber(NumberFormat.UInt16LE, o + 2, f0)
        b.setNumber(NumberFormat.UInt16LE, o + 4, HOP)
        b.setNumber(NumberFormat.UInt16LE, o + 6, v0)
        b.setNumber(NumberFormat.UInt16LE, o + 8, v1)
        b.setNumber(NumberFormat.UInt16LE, o + 10, f1)
    }

    // Queues audio chunk k; `when` = ms from now until the chunk's first point.
    function queueChunk(k: number, when: number) {
        const data = unpack($DNS.AUDIO[k])
        cur = 0
        const n = Math.min(CHUNK, POINTS - k * CHUNK)
        const pf: number[] = []
        const pa: number[] = []
        for (let i = 0; i < n; i++) {
            let mask = data[cur++]
            if (SLOTS > 8) mask |= data[cur++] << 8
            for (let s = 0; s < SLOTS; s++) {
                if (mask & (1 << s)) {
                    const b = data[cur++]
                    if (b & 0x80) {
                        ac[s] += ((b >> 4) & 7) - 3
                        fc[s] += (b & 15) - 8
                    } else {
                        ac[s] = b & 31
                        const m = (b >> 5) & 3
                        if (m == 1) { let d = data[cur++]; if (d > 127) d -= 256; fc[s] += d }
                        else if (m == 2) { fc[s] = data[cur] | (data[cur + 1] << 8); cur += 2 }
                    }
                }
                pf.push(fc[s])
                pa.push(ac[s])
            }
        }
        // chunk k > 0 starts one step early and cross-fades with the end of chunk k-1
        const lead = k > 0 ? 1 : 0
        const total = lead + n
        let skip = 0
        let w = when - lead * HOP
        if (w < 0) { skip = Math.ceil(-w / HOP); w += skip * HOP } // running late: drop the past
        if (skip < total) {
            for (let s = 0; s < SLOTS; s++) {
                let any = lead > 0 && lastA[s] > 0
                for (let i = 0; i < n && !any; i++) if (pa[i * SLOTS + s] > 0) any = true
                if (!any) continue
                const buf = control.createBuffer((total - skip) * 12)
                let o = 0
                for (let h = skip; h < total; h++) {
                    if (lead > 0 && h == 0) {
                        ins(buf, o++, hz(lastF[s]), hz(pf[s]), 0, VT[pa[s]])
                    } else {
                        const j = h - lead
                        const f0 = hz(pf[j * SLOTS + s])
                        const v0 = VT[pa[j * SLOTS + s]]
                        if (j < n - 1) ins(buf, o++, f0, hz(pf[(j + 1) * SLOTS + s]), v0, VT[pa[(j + 1) * SLOTS + s]])
                        else ins(buf, o++, f0, f0, v0, 0)
                    }
                }
                queuePlayInstructions(w, buf)
            }
        }
        for (let s = 0; s < SLOTS; s++) {
            lastF[s] = pf[(n - 1) * SLOTS + s]
            lastA[s] = pa[(n - 1) * SLOTS + s]
        }
    }

    function synthReset() {
        aNext = 0
        for (let s = 0; s < SLOTS; s++) { fc[s] = 0; ac[s] = 0; lastF[s] = 0; lastA[s] = 0 }
    }

    function synthTick(t: number) {
        const chunks = SLOTS > 0 ? $DNS.AUDIO.length : 0
        while (aNext < chunks && aNext * CHUNK * HOP - HOP - t < LOOKAHEAD) {
            queueChunk(aNext, aNext * CHUNK * HOP - t)
            aNext++
        }
    }
