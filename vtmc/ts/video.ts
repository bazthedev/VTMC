    // ---------------- video (range-coded) ----------------
    const W = $VW
    const H = $VH
    const X0 = $VX
    const Y0 = $VY
    const FPS = $FPS
    const FRAMES = $NFRAMES
    const SEG = $SEG
$CTX
    const PR: number[] = []
    let rcBuf: Buffer = null
    let rcPos = 0
    let rcRange = 0
    let rcCode = 0

    function rcStart(b: Buffer) {
        rcBuf = b
        rcRange = 0xffffff
        rcCode = (b[1] << 16) | (b[2] << 8) | b[3]
        rcPos = 4
    }

    function bit(ci: number): number {
        const p = PR[ci]
        const bound = (rcRange >> 11) * p
        let r = 0
        if (rcCode < bound) {
            rcRange = bound
            PR[ci] = p + ((2048 - p) >> 4)
        } else {
            rcCode -= bound
            rcRange -= bound
            PR[ci] = p - (p >> 4)
            r = 1
        }
        while (rcRange < 0x10000) {
            rcRange = rcRange << 8
            rcCode = (rcCode << 8) | (rcPos < rcBuf.length ? rcBuf[rcPos] : 0)
            rcPos++
        }
        return r
    }

    function dbit(): number {
        const bound = (rcRange >> 11) * 1024
        let r = 0
        if (rcCode < bound) rcRange = bound
        else { rcCode -= bound; rcRange -= bound; r = 1 }
        while (rcRange < 0x10000) {
            rcRange = rcRange << 8
            rcCode = (rcCode << 8) | (rcPos < rcBuf.length ? rcBuf[rcPos] : 0)
            rcPos++
        }
        return r
    }

    function len(base: number): number {
        let k = 0
        while (k < KMAX && bit(base + k)) k++
        let v = 1
        for (let i = 0; i < k; i++) v = (v << 1) | bit(base + LMB + k * LMB + i)
        return v - 1
    }

    function tree(base: number, bits: number): number {
        let m = 1
        for (let i = 0; i < bits; i++) m = (m << 1) | bit(base + m)
        return m - (1 << bits)
    }

    let img: Image = null
    let prevImg: Image = null
    const BW = Math.idiv(W + 7, 8)
    const BH = Math.idiv(H + 7, 8)
    const rowFlag: number[] = []
    const cand: number[] = [0, 0, 0, 0, 0]
    let nc = 0
    let candOld = 0
    let vFrame = -1
    let px = 0
    let py = 0

    function adv(n: number) {
        px += n
        if (px >= W) { py += Math.idiv(px, W); px = px % W }
    }

    function fill(n: number, c: number) {
        while (n > 0) {
            if (px == 0 && n >= W) {
                const rows = Math.idiv(n, W)
                img.fillRect(X0, Y0 + py, W, rows, c)
                py += rows
                n -= rows * W
            } else {
                const k = Math.min(n, W - px)
                img.fillRect(X0 + px, Y0 + py, k, 1, c)
                n -= k
                px += k
                if (px >= W) { px = 0; py++ }
            }
        }
    }

    function addCand(c: number) {
        if (c < 0 || c == candOld) return
        for (let i = 0; i < nc; i++) if (cand[i] == c) return
        cand[nc++] = c
    }

    function nextFrame() {
        const f = vFrame + 1
        if (f % SEG == 0) rcStart(b64($DNS.VIDEO[Math.idiv(f, SEG)]))
        if (bit(C_PAL)) {
            const pb = control.createBuffer(48)
            for (let i = 0; i < 48; i++) {
                let v = 0
                for (let k = 0; k < 8; k++) v = (v << 1) | dbit()
                pb[i] = v
            }
            image.setPalette(pb)
        }
        if (bit(C_MOT)) {
            // motion: copy 8x8 blocks from the previous frame at small offsets
            prevImg.copyFrom(img)
            let mx = 0, my = 0
            for (let i = 0; i < BW; i++) rowFlag[i] = 0
            for (let by = 0; by < BH; by++) {
                let left = 0
                for (let bx = 0; bx < BW; bx++) {
                    const moved = bit(C_MV + left + 2 * rowFlag[bx])
                    if (moved) {
                        if (!bit(C_MVSAME)) { mx = tree(C_MVX, 4) - 8; my = tree(C_MVY, 4) - 8 }
                        const x = bx * 8, y = by * 8
                        const w = Math.min(8, W - x), h = Math.min(8, H - y)
                        img.blit(X0 + x, Y0 + y, w, h, prevImg, X0 + x + mx, Y0 + y + my, w, h, false, false)
                    }
                    rowFlag[bx] = moved
                    left = moved
                }
            }
        }
        px = 0
        py = 0
        let last1 = 0
        while (!bit(C_END)) {
            adv(len(C_SKIP + last1 * LENSZ))
            const x = X0 + px, y = Y0 + py
            candOld = img.getPixel(x, y)
            nc = 0
            const up = py > 0 ? img.getPixel(x, y - 1) : -1
            const lf = px > 0 ? img.getPixel(x - 1, y) : -1
            addCand(up)
            addCand(lf)
            addCand(py > 0 && px + 1 < W ? img.getPixel(x + 1, y - 1) : -1)
            addCand(px + 1 < W ? img.getPixel(x + 1, y) : -1)
            addCand(py > 0 && px > 0 ? img.getPixel(x - 1, y - 1) : -1)
            const sit = (py > 0 && px > 0 && up == lf) ? 1 : 0
            let col = -1, src = 2
            for (let i = 0; i < nc; i++) {
                if (bit(C_CAND + i * 2 + sit)) { col = cand[i]; src = i == 0 ? 0 : 1; break }
            }
            if (col < 0) col = tree(C_COL, 4)
            const r = 1 + len(C_RUN + src * LENSZ)
            fill(r, col)
            last1 = r == 1 ? 1 : 0
        }
        vFrame = f
    }
