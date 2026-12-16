    // ---------------- timing ----------------
    const TOTAL_MS = $TOTAL_MS
    const LOOP = $LOOP
    let t0 = 0
    let started = false

    function restart() {
        vFrame = -1
        for (let i = 0; i < NCTX; i++) PR[i] = 1024
        img.fill(0)
        audioReset()
        t0 = game.runtime() + 150
        started = true
    }

    function tick() {
        if (!started) restart()     // first update: all data is initialised by now
        const t = game.runtime() - t0
        audioTick(t)
        let target = Math.floor(t * FPS / 1000)
        if (target >= FRAMES) {
            if (LOOP && t >= TOTAL_MS) { restart(); return }
            target = FRAMES - 1
        }
        // catch up after a slow moment, but never stall the game for long
        let n = 0
        while (vFrame < target && n < 6) { nextFrame(); n++ }
    }

    export function start() {
        img = image.create(screen.width, screen.height)
        prevImg = image.create(screen.width, screen.height)
        scene.setBackgroundColor(0)
        scene.setBackgroundImage(img)
        game.onUpdate(tick)
    }
