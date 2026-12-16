"""VTMC v3 player - plays files made by VTMC v3 (.ts code, .png / .uf2 projects) on your PC,
showing and playing what MakeCode Arcade will.

    python vtmc_player.py [file]

Keys: Space play/pause, Left/Right seek 5 s, Home restart, L loop, M mute.
(Files from the original converter are played by the old video_player.py.)
"""
import os
import queue
import sys
import tempfile
import threading
import time
import tkinter as tk
import wave
from tkinter import filedialog, messagebox

import numpy as np
from PIL import Image, ImageTk

from vtmc import VERSION, playback

BG, PANEL, SURF = "#0d0d0d", "#141414", "#1f1f1f"
ACC, ACC2, TXT, DIM = "#ff6a00", "#ff9a3c", "#f0e6d3", "#7d6f63"
F_HEAD = ("Courier New", 10, "bold")
F_MONO = ("Courier New", 9)


# ---------------------------------------------------------------- sound output
class Sound:
    """Plays a float32 buffer from a given position. winsound on Windows (built in);
    sounddevice elsewhere if it is installed; otherwise silent."""

    def __init__(self):
        self.samples, self.rate = None, 0
        self.backend = None
        self.files = []
        if sys.platform == "win32":
            import winsound
            self.ws = winsound
            self.backend = "winsound"
        else:
            try:
                import sounddevice
                self.sd = sounddevice
                self.backend = "sounddevice"
            except Exception:
                self.backend = None

    def set(self, samples, rate):
        self.stop()
        self.samples, self.rate = samples, rate

    def play(self, t):
        self.stop()
        if self.samples is None or self.backend is None:
            return
        a = int(max(0.0, t) * self.rate)
        if a >= len(self.samples):
            return
        part = np.clip(self.samples[a:], -1, 1)
        if self.backend == "sounddevice":
            self.sd.play(part, self.rate)
            return
        fd, path = tempfile.mkstemp(prefix="vtmc_play_", suffix=".wav")
        os.close(fd)
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.rate)
            w.writeframes((part * 32767).astype("<i2").tobytes())
        self.files.append(path)
        self.ws.PlaySound(path, self.ws.SND_FILENAME | self.ws.SND_ASYNC | self.ws.SND_NODEFAULT)

    def stop(self):
        if self.backend == "winsound":
            self.ws.PlaySound(None, 0)
        elif self.backend == "sounddevice":
            self.sd.stop()
        for p in self.files[:-1]:          # the newest may still be in use
            try:
                os.remove(p)
            except OSError:
                pass
        self.files = self.files[-1:]

    def close(self):
        self.stop()
        for p in self.files:
            try:
                os.remove(p)
            except OSError:
                pass


# ---------------------------------------------------------------- app
class Player(tk.Tk):
    def __init__(self, path=None):
        super().__init__()
        self.title(f"VTMC v{VERSION} Player")
        self.configure(bg=BG)
        self.geometry("820x700")
        self.minsize(420, 360)
        self.media = None
        self.vdec = None
        self.sound = Sound()
        self.audio_ready = False
        self.playing = False
        self.pos = 0.0               # playback position (s) when paused / at clock start
        self.clock0 = 0.0
        self.photo = None
        self.dragging = False
        self.wave = None
        self.q = queue.Queue()        # results from the audio thread (tkinter is not thread-safe)
        self._build()
        self.protocol("WM_DELETE_WINDOW", self._quit)
        self.after(15, self._tick)
        if path:
            self.after(100, lambda: self.open(path))

    def _button(self, parent, text, cmd):
        return tk.Button(parent, text=text, command=cmd, cursor="hand2", relief="flat", bd=0,
                         font=("Courier New", 10, "bold"), bg=SURF, fg=ACC2,
                         activebackground=ACC, activeforeground=BG, padx=10, pady=4)

    def _build(self):
        bar = tk.Frame(self, bg=ACC, height=36)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        tk.Label(bar, text="◈  VTMC PLAYER  ◈", font=("Courier New", 14, "bold"), bg=ACC, fg=BG).pack(side="left", padx=10)
        self._button(bar, "OPEN…", self.choose).pack(side="right", padx=6, pady=4)

        self.view = tk.Label(self, bg="#000", text="Open a file made by VTMC v3\n(.ts, .png or .uf2)",
                             fg=DIM, font=F_MONO)
        self.view.pack(fill="both", expand=True, padx=8, pady=8)
        self.view.bind("<Configure>", lambda e: self._redraw())

        ctl = tk.Frame(self, bg=PANEL)
        ctl.pack(fill="x", padx=8, pady=(0, 4))
        self.b_play = self._button(ctl, "▶ PLAY", self.toggle)
        self.b_play.pack(side="left", padx=4, pady=6)
        self._button(ctl, "⏮", self.restart).pack(side="left", padx=2)
        self.v_loop = tk.BooleanVar(value=True)
        self.v_mute = tk.BooleanVar(value=False)
        for text, var, cmd in (("Loop", self.v_loop, None), ("Mute", self.v_mute, self._mute_changed)):
            tk.Checkbutton(ctl, text=text, variable=var, command=cmd, bg=PANEL, fg=TXT, selectcolor=SURF,
                           activebackground=PANEL, font=F_MONO).pack(side="left", padx=4)
        self.time_lbl = tk.Label(ctl, text="0:00.0 / 0:00.0", font=F_HEAD, bg=PANEL, fg=ACC)
        self.time_lbl.pack(side="right", padx=8)

        self.v_pos = tk.DoubleVar(value=0)
        self.seek = tk.Scale(self, from_=0, to=1, resolution=0.01, orient="horizontal", variable=self.v_pos,
                             showvalue=False, bg=BG, troughcolor=SURF, highlightthickness=0, activebackground=ACC,
                             sliderrelief="flat", command=self._seek_drag)
        self.seek.pack(fill="x", padx=8)
        self.seek.bind("<ButtonPress-1>", lambda e: setattr(self, "dragging", True))
        self.seek.bind("<ButtonRelease-1>", self._seek_release)

        self.info = tk.Label(self, text="", font=F_MONO, bg=BG, fg=DIM, anchor="w", justify="left")
        self.info.pack(fill="x", padx=10, pady=(2, 8))

        self.bind("<space>", lambda e: self.toggle())
        self.bind("<Home>", lambda e: self.restart())
        self.bind("<Left>", lambda e: self.jump(-5))
        self.bind("<Right>", lambda e: self.jump(5))
        self.bind("<l>", lambda e: self.v_loop.set(not self.v_loop.get()))
        self.bind("<m>", lambda e: (self.v_mute.set(not self.v_mute.get()), self._mute_changed()))

    # ---------- loading ----------
    def choose(self):
        p = filedialog.askopenfilename(title="Open a VTMC v3 file",
                                       filetypes=[("VTMC output", "*.ts *.txt *.png *.uf2"), ("All files", "*.*")])
        if p:
            self.open(p)

    def open(self, path):
        self.pause()
        try:
            media = playback.load(path)
        except Exception as e:
            messagebox.showerror("VTMC Player", str(e))
            return
        self.sound.set(None, 0)
        self.media = media
        self.vdec = playback.VideoDecoder(media) if media.kind == "video" else None
        self.pos = 0.0
        self.audio_ready = media.audio_mode is None
        self.wave = None
        self.seek.config(to=max(0.01, media.duration))
        self.title(f"VTMC Player - {os.path.basename(path)}")
        if media.kind == "video":
            extra = f"  (screen {media.SW}x{media.SH})" if (media.SW, media.SH) != (160, 120) else ""
            desc = f"video {media.W}x{media.H}{extra}, {media.fps:.3f} fps, {media.frames} frames"
        else:
            desc = "audio only"
        aud = {"pcm": "sampled audio", "synth": "synthesised-tone audio", None: "no audio"}[media.audio_mode]
        self.base_info = f"{os.path.basename(path)}  ·  {desc}  ·  {aud}  ·  {media.duration:.1f} s"
        self.info.config(text=self.base_info + ("  ·  preparing audio…" if media.audio_mode else ""))
        if self.sound.backend is None and media.audio_mode:
            self.base_info += "  ·  (no sound output available: pip install sounddevice)"
        self.v_loop.set(media.loop)
        if media.audio_mode:
            threading.Thread(target=self._load_audio, args=(media,), daemon=True).start()
        self._show_position(0.0, force=True)

    def _load_audio(self, media):
        try:
            self.q.put((media, playback.decode_audio(media), None))
        except Exception as e:
            self.q.put((media, None, str(e)))

    def _audio_loaded(self, media, res, err):
        if self.media is not media:
            return
        if err:
            self.info.config(text=self.base_info + f"  ·  audio error: {err}")
            self.audio_ready = True
            return
        if True:
            if res:
                self.sound.set(*res)
                if media.kind == "audio":
                    self.wave = self._waveform(res[0])
            self.audio_ready = True
            self.info.config(text=self.base_info)
            self._show_position(self.position(), force=True)
            if self.playing:
                self._start_sound()

    @staticmethod
    def _waveform(x, n=800):
        seg = np.array_split(np.abs(x), n)
        w = np.array([s.max() if len(s) else 0 for s in seg])
        return w / max(1e-6, w.max())

    # ---------- transport ----------
    def position(self):
        return self.pos + (time.perf_counter() - self.clock0 if self.playing else 0.0)

    def _start_sound(self):
        if self.audio_ready and not self.v_mute.get():
            self.sound.play(self.position())

    def play(self):
        if not self.media or self.playing:
            return
        if self.pos >= self.media.duration - 0.01:
            self.pos = 0.0
        self.playing = True
        self.clock0 = time.perf_counter()
        self._start_sound()
        self.b_play.config(text="⏸ PAUSE")

    def pause(self):
        if not self.playing:
            return
        self.pos = self.position()
        self.playing = False
        self.sound.stop()
        self.b_play.config(text="▶ PLAY")

    def toggle(self):
        self.pause() if self.playing else self.play()

    def restart(self):
        self.goto(0.0)

    def jump(self, dt):
        if self.media:
            self.goto(self.position() + dt)

    def goto(self, t):
        if not self.media:
            return
        was = self.playing
        self.pause()
        self.pos = max(0.0, min(self.media.duration, t))
        self._show_position(self.pos, force=True)
        if was:
            self.play()

    def _mute_changed(self):
        if self.playing:
            self.sound.stop()
            self._start_sound()

    def _seek_drag(self, value):
        if self.dragging and self.media:
            self._show_position(float(value), force=True, from_slider=True)

    def _seek_release(self, e):
        self.dragging = False
        self.goto(self.v_pos.get())

    # ---------- drawing ----------
    def _show_position(self, t, force=False, from_slider=False):
        m = self.media
        if not m:
            return
        if m.kind == "video":
            changed = self.vdec.advance_to(int(t * m.fps))
            if changed or force:
                self.frame = self.vdec.frame_rgb()
                self._redraw()
        else:
            self._redraw(t)
        if not from_slider and not self.dragging:
            self.v_pos.set(t)
        self.time_lbl.config(text=f"{self._fmt(t)} / {self._fmt(m.duration)}")

    @staticmethod
    def _fmt(t):
        return f"{int(t // 60)}:{t % 60:04.1f}"

    def _redraw(self, t=None):
        m = self.media
        if not m:
            return
        vw, vh = max(1, self.view.winfo_width() - 4), max(1, self.view.winfo_height() - 4)
        if m.kind == "video":
            if getattr(self, "frame", None) is None:
                return
            h, w = self.frame.shape[:2]
            k = max(1, min(vw // w, vh // h))
            img = Image.fromarray(self.frame).resize((w * k, h * k), Image.NEAREST)
        else:
            w, h = min(vw, 900), min(vh, 300)
            arr = np.zeros((h, w, 3), np.uint8)
            if self.wave is not None:
                cols = self.wave[(np.arange(w) * len(self.wave) // w)]
                hh = (cols * h * 0.45).astype(int)
                yy = np.arange(h)[:, None]
                arr[np.abs(yy - h // 2) <= hh[None, :]] = (155, 89, 182)
                x = int((t if t is not None else self.position()) / max(1e-6, m.duration) * (w - 1))
                arr[:, max(0, x - 1):x + 1] = (78, 201, 176)
            img = Image.fromarray(arr)
        self.photo = ImageTk.PhotoImage(img)
        self.view.config(image=self.photo, text="")

    def _tick(self):
        while not self.q.empty():
            self._audio_loaded(*self.q.get_nowait())
        if self.media and self.playing:
            t = self.position()
            if t >= self.media.duration:
                if self.v_loop.get():
                    self.pos, self.clock0 = 0.0, time.perf_counter()
                    self.sound.stop()
                    self._start_sound()
                    t = 0.0
                else:
                    self.pause()
                    self.pos = t = self.media.duration
            self._show_position(t)
        self.after(15, self._tick)

    def _quit(self):
        self.sound.close()
        self.destroy()


if __name__ == "__main__":
    Player(sys.argv[1] if len(sys.argv) > 1 else None).mainloop()
