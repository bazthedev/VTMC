"""Command-line front end.

    python vtmc_cli.py video.mp4 -o video.ts      (or .png / .uf2 for a ready-made project)
    python vtmc_cli.py music.mp3 -o music.ts --audio-only --namespace music
"""
import argparse
import sys
from fractions import Fraction

from vtmc.convert import Settings, convert, convert_audio


def main():
    ap = argparse.ArgumentParser(description="Convert a video (or audio) to MakeCode Arcade code. "
                                             "The output type follows the extension: .ts, .png or .uf2")
    ap.add_argument("input")
    ap.add_argument("-o", "--output", required=True, help="output .ts, .png or .uf2 file")
    ap.add_argument("--audio-only", action="store_true", help="convert only the sound (any audio or video file)")
    ap.add_argument("--namespace", default="vtmcAudio", help="audio-only: name used in code, e.g. music.play()")
    ap.add_argument("--no-autoplay", action="store_true", help="audio-only: don't start playing automatically")
    ap.add_argument("--fps", help="output frame rate (default: source, max 30; up to 60 allowed)")
    ap.add_argument("--size", choices=["fit", "fill", "stretch", "custom"], default="fit")
    ap.add_argument("--custom", help="picture size for --size custom, e.g. 120x90; above 160x120 the "
                                     "screen itself is resized with userconfig (max 640x480)")
    ap.add_argument("--scale", type=float, default=1.0, help="video size for fit/fill/stretch, 1.0 = full screen")
    ap.add_argument("--palette", choices=["scene", "global", "fixed"], default="scene")
    ap.add_argument("--colours", type=int, default=16, help="adaptive palette size 2..16")
    ap.add_argument("--dither", type=float, default=0.0)
    ap.add_argument("--stability", type=float, default=0.03)
    ap.add_argument("--no-audio", action="store_true")
    ap.add_argument("--audio", choices=["pcm", "synth"], default="pcm",
                    help="pcm = sampled recording (simulator), synth = sine tones (smallest)")
    ap.add_argument("--pcm-quality", choices=["high", "standard", "small", "tiny"], default="standard")
    ap.add_argument("--slots", type=int, default=16, help="synth channels")
    ap.add_argument("--hop", type=int, default=20, help="synth step in ms")
    ap.add_argument("--start", type=float, default=0.0)
    ap.add_argument("--end", type=float)
    ap.add_argument("--no-loop", action="store_true")
    ap.add_argument("--no-motion", action="store_true", help="disable motion compensation")
    ap.add_argument("--preview", action="store_true", help="also write <output>_preview.mp4 (.wav for audio)")
    a = ap.parse_args()
    cw, ch = 160, 120
    if a.custom:
        cw, ch = (int(v) for v in a.custom.lower().split("x"))
    s = Settings(fps=Fraction(a.fps) if a.fps else None, size=a.size, scale=a.scale,
                 custom_w=cw, custom_h=ch, palette=a.palette, colours=a.colours, dither=a.dither,
                 stability=a.stability, audio=not a.no_audio, audio_mode=a.audio,
                 pcm_quality=a.pcm_quality, slots=max(1, min(16, a.slots)), hop_ms=a.hop,
                 start=a.start, end=a.end, loop=not a.no_loop, preview=a.preview,
                 motion=not a.no_motion, namespace=a.namespace, autoplay=not a.no_autoplay)
    last = [None]

    def prog(ph, f):
        if ph != last[0]:
            last[0] = ph
            print(f"[{ph}]", file=sys.stderr)

    fn = convert_audio if a.audio_only else convert
    print(fn(a.input, a.output, s, progress=prog, log=print))


if __name__ == "__main__":
    main()
