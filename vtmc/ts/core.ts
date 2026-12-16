    const B64 = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"

    let cur = 0
    let lut: Buffer = null

    function rv(b: Buffer): number {
        let v = 0, sh = 0, c = 0
        do { c = b[cur++]; v |= (c & 0x7f) << sh; sh += 7 } while (c & 0x80)
        return v
    }

    // base64 text -> bytes
    function b64(s: string): Buffer {
        if (!lut) {
            lut = control.createBuffer(128)
            lut.fill(255)
            for (let i = 0; i < 64; i++) lut[B64.charCodeAt(i)] = i
        }
        const len = s.length
        let valid = 0
        for (let i = 0; i < len; i++) {
            const c = s.charCodeAt(i)
            if (c < 128 && lut[c] < 64) valid++
        }
        const src = control.createBuffer((valid * 6) >> 3)
        let acc = 0, bits = 0, o = 0
        for (let i = 0; i < len; i++) {
            const c = s.charCodeAt(i)
            if (c >= 128) continue
            const v = lut[c]
            if (v > 63) continue
            acc = ((acc << 6) | v) & 0xffffff
            bits += 6
            if (bits >= 8) { bits -= 8; src[o++] = (acc >> bits) & 0xff }
        }
        return src
    }

    // base64 text -> bytes -> LZ77 decompress
    function unpack(s: string): Buffer {
        const src = b64(s)
        cur = 0
        const dst = control.createBuffer(rv(src))
        const end = src.length
        let op = 0
        while (cur < end) {
            const t = src[cur++]
            let lit = t >> 4
            if (lit == 15) lit += rv(src)
            for (let k = 0; k < lit; k++) dst[op++] = src[cur++]
            if (cur >= end) break
            const off = src[cur] | (src[cur + 1] << 8)
            cur += 2
            let m = (t & 15) + 4
            if ((t & 15) == 15) m += rv(src)
            for (let k = 0; k < m; k++) { dst[op] = dst[op - off]; op++ }
        }
        return dst
    }
