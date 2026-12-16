    // ---------------- playback control ----------------
    const TOTAL_MS = $TOTAL_MS
    let t0 = 0
    let playing = false
    let looping = false
    let pending = false
    let loopStarted = false

    function tick() {
        if (pending) { pending = false; begin() }   // started here so all data is initialised
        if (!playing) return
        const t = game.runtime() - t0
        audioTick(t)
        if (t >= TOTAL_MS) {
            if (looping) begin()
            else playing = false
        }
    }

    function begin() {
        audioReset()
        t0 = game.runtime() + 100
        playing = true
    }

    /**
     * Plays the sound from the start; loop = true repeats it.
     */
    export function play(loop: boolean = false) {
        if (playing) stop()
        looping = loop
        pending = true
        if (!loopStarted) {
            loopStarted = true
            // runs independently of scenes, so the sound keeps going in any scene
            control.runInParallel(function () {
                while (true) {
                    tick()
                    pause(20)
                }
            })
        }
    }

    /**
     * Stops the sound (music.stopAllSounds also stops other sounds that are playing).
     */
    export function stop() {
        pending = false
        if (!playing) return
        playing = false
        music.stopAllSounds()
    }

    export function isPlaying(): boolean {
        return playing || pending
    }
