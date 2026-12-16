    // ---------------- sampled audio (simulator) ----------------
    //% shim=AudioContextManager::startSamplePlayback
    function playSample(sample: Buffer, format: number, range: number, rate: number, gain: number): void { }

    const PCM_RATE = $PCM_RATE
    const PCM_BITS = $PCM_BITS
    const PCM_L = $PCM_L
    const PCM_OV = $PCM_OV
    const PCM_N = $PCM_N
    const PCM_GAIN = $PCM_GAIN
    const PCM_LEVELS = 1 << PCM_BITS
    const PCM_MASK = PCM_LEVELS - 1
    const DQ = [$PCM_DQ]
    const PCM_CHUNKS = PCM_N > 0 ? Math.idiv(PCM_N + PCM_L - 1, PCM_L) : 0

    let pcmNext = 0        // next chunk to start playing
    let readyK = -1        // chunk index held in readyBuf
    let readyBuf: Buffer = null
    let decK = -1
    let decBuf: Buffer = null
    let decSrc: Buffer = null
    let decLen = 0
    let decPos = 0
    let sp = 0
    let left = 0
    let acc = 0
    let nb = 0
    let sfb = 0
    let h0 = 0, h1 = 0, h2 = 0, h3 = 0, w0 = 0, w1 = 0, w2 = 0, w3 = 0

    function s16(b: Buffer, o: number): number {
        const v = b[o] | (b[o + 1] << 8)
        return v > 32767 ? v - 65536 : v
    }

    function pcmBegin(k: number) {
        decK = k
        decSrc = b64($DNS.AUDIO[k])
        decLen = Math.min(PCM_L + PCM_OV, PCM_N - k * PCM_L)
        decBuf = control.createBuffer(decLen * 2)
        h0 = s16(decSrc, 0); h1 = s16(decSrc, 2); h2 = s16(decSrc, 4); h3 = s16(decSrc, 6)
        w0 = s16(decSrc, 8); w1 = s16(decSrc, 10); w2 = s16(decSrc, 12); w3 = s16(decSrc, 14)
        sp = 16
        left = 0
        decPos = 0
    }

    // decodes up to `count` samples of the current chunk; true when the chunk is complete
    function pcmDecode(count: number): boolean {
        const end = Math.min(decLen, decPos + count)
        const fadeIn = decK > 0
        const fadeOut = decK < PCM_CHUNKS - 1
        for (let i = decPos; i < end; i++) {
            if (left == 0) { sfb = decSrc[sp++] * PCM_LEVELS; left = 20; acc = 0; nb = 0 }
            while (nb < PCM_BITS) { acc |= decSrc[sp++] << nb; nb += 8 }
            const d = DQ[sfb + (acc & PCM_MASK)]
            acc = acc >> PCM_BITS
            nb -= PCM_BITS
            left--
            let r = Math.floor((h0 * w0 + h1 * w1 + h2 * w2 + h3 * w3) / 8192) + d
            if (r > 32767) r = 32767
            else if (r < -32768) r = -32768
            const dl = d >> 4
            w0 += h0 < 0 ? -dl : dl
            w1 += h1 < 0 ? -dl : dl
            w2 += h2 < 0 ? -dl : dl
            w3 += h3 < 0 ? -dl : dl
            h0 = h1; h1 = h2; h2 = h3; h3 = r
            if (fadeIn && i < PCM_OV) r = Math.floor(r * i / PCM_OV)
            else if (fadeOut && i >= decLen - PCM_OV) r = Math.floor(r * (decLen - i) / PCM_OV)
            r += 32768
            decBuf[2 * i] = r & 255
            decBuf[2 * i + 1] = r >> 8
        }
        decPos = end
        return end >= decLen
    }

    function pcmTick(t: number) {
        if (pcmNext >= PCM_CHUNKS) return
        if (readyK == pcmNext) {
            const startMs = pcmNext * PCM_L * 1000 / PCM_RATE
            if (t >= startMs) {
                // start on the video clock; if this frame came late, skip what is already past
                const off = Math.round((t - startMs) * PCM_RATE / 1000)
                if (off < decLen) playSample(off > 0 ? readyBuf.slice(off * 2) : readyBuf, NumberFormat.UInt16LE, 65535, PCM_RATE, PCM_GAIN)
                pcmNext++
                readyK = -1
            }
        }
        if (readyK < 0 && pcmNext < PCM_CHUNKS) {
            if (decK != pcmNext) pcmBegin(pcmNext)
            if (pcmDecode(Math.idiv(PCM_RATE, 8))) { readyK = decK; readyBuf = decBuf }
        }
    }

    function pcmReset() {
        pcmNext = 0
        readyK = -1
        decK = -1
        if (PCM_CHUNKS > 0) {
            // the first chunk is decoded before the clock starts
            pcmBegin(0)
            pcmDecode(PCM_L + PCM_OV)
            readyK = 0
            readyBuf = decBuf
        }
    }

    function audioReset() {
        synthReset()
        pcmReset()
    }

    function audioTick(t: number) {
        if (SLOTS > 0) synthTick(t)
        if (PCM_CHUNKS > 0) pcmTick(t)
    }
