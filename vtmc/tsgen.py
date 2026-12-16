"""Assembles the generated MakeCode code from the parts in vtmc/ts/.

kind "video": a full-screen video player (namespace vtmc, data in vtmcData).
kind "audio": a sound you can play from your own game (namespace given by the caller).
Returns (main_code, data_code). The player starts lazily on its first update, so the data may
live in a separate file and file order does not matter.

The parts are read once, when this module is imported, so a long conversion always uses the
same version of the template as the code that is running (even if the files are updated
meanwhile).
"""
import os
from string import Template

_DIR = os.path.join(os.path.dirname(__file__), "ts")
_PARTS = {f: open(os.path.join(_DIR, f), encoding="utf-8").read()
          for f in os.listdir(_DIR) if f.endswith(".ts")}

# placeholders that may be left out (anything else missing is a programming error)
OPTIONAL = {"USERCONFIG": ""}


def part(name):
    return _PARTS[name]


def _layout(kind, v):
    if kind == "video":
        v.setdefault("NS", "vtmc")
        v.setdefault("DNS", "vtmcData")
        main = [part("header_video.ts"), "namespace $NS {", part("core.ts"), part("video.ts"),
                part("synth.ts"), part("pcm.ts"), part("main_video.ts"), "}", ""]
        return main, part("data_video.ts"), "$NS.start()\n"
    v.setdefault("NS", "vtmcAudio")
    v.setdefault("DNS", v["NS"] + "Data")
    main = [part("header_audio.ts"), "namespace $NS {", part("core.ts"), part("synth.ts"),
            part("pcm.ts"), part("main_audio.ts"), "}", ""]
    start = "$NS.play(" + ("true" if v.get("LOOP") == "true" else "") + ")\n"
    return main, part("data_audio.ts"), start


def required(kind):
    """Names of the values the template needs (for checking before a long conversion)."""
    v = {}
    main, data, start = _layout(kind, v)
    names = set()
    for t in main + [data, start]:
        for m in Template.pattern.finditer(t):
            n = m.group("named") or m.group("braced")
            if n:
                names.add(n)
    return names - set(v) - set(OPTIONAL)


def check(kind, values):
    """Raises before any work is done if a template value would be missing."""
    missing = required(kind) - set(values)
    if missing:
        raise RuntimeError("Internal error: template values missing: " + ", ".join(sorted(missing)))


def assemble(kind, values, autoplay=True):
    v = dict(OPTIONAL)
    v.update(values)
    main, data, start = _layout(kind, v)
    if kind != "video" and not autoplay:
        start = ""
    main_code = Template("\n".join(main)).substitute(v)
    data_code = Template(data).substitute(v)
    start_code = Template(start).substitute(v)
    return main_code + start_code, data_code


def single_file(main_code, data_code):
    """One file for pasting: player first, data after (the start call stays valid)."""
    return main_code + "\n" + data_code
