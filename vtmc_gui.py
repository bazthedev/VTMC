"""VTMC v3 - graphical front end.   python vtmc_gui.py"""
import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from fractions import Fraction
from tkinter import filedialog, messagebox

from vtmc import VERSION
from vtmc.convert import Settings, convert, convert_audio, estimate
from vtmc.media import probe

BG, PANEL, SURF = "#0d0d0d", "#141414", "#1f1f1f"
ACC, ACC2, TXT, DIM = "#ff6a00", "#ff9a3c", "#f0e6d3", "#7d6f63"
OK, ERR, WARN = "#4caf50", "#f44336", "#f5c518"
F_TITLE = ("Courier New", 20, "bold")
F_HEAD = ("Courier New", 10, "bold")
F_BODY = ("Courier New", 10)
F_MONO = ("Courier New", 9)

FPS_CHOICES = ["Source (max 30)", "60", "50", "30", "25", "24", "20", "15", "12", "10"]
SIZE_CHOICES = [("fit", "Fit (letterbox, keeps shape)"), ("fill", "Fill (crop to 4:3)"),
                ("stretch", "Stretch to screen"), ("custom", "Custom size (W x H below)")]
SCALE_CHOICES = ["100%", "75%", "50%"]
PAL_CHOICES = [("scene", "Adaptive per scene (best colour)"),
               ("global", "Adaptive, one palette for the whole video"),
               ("fixed", "MakeCode default palette")]
COLOUR_CHOICES = ["16", "12", "8", "6", "4", "2"]
AUDIO_CHOICES = [("pcm:high", "Sampled - high (16 kHz, ~11 KB/s)"),
                 ("pcm:standard", "Sampled - standard (16 kHz, ~9 KB/s)"),
                 ("pcm:small", "Sampled - small (11 kHz, ~6 KB/s)"),
                 ("pcm:tiny", "Sampled - tiny (8 kHz, ~3 KB/s)"),
                 ("synth:16", "Synthesised tones (~1.4 KB/s, robotic)"),
                 ("none", "No audio")]


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"VTMC v{VERSION} - Video to MakeCode Arcade")
        self.configure(bg=BG)
        self.resizable(False, False)
        self.q = queue.Queue()
        self.busy = False
        self.cancel_flag = False
        self.duration = None
        self._build()
        self.after(50, self._poll)

    # ---------- layout helpers ----------
    def _section(self, parent, text):
        f = tk.Frame(parent, bg=BG)
        f.pack(fill="x", pady=(10, 3))
        tk.Label(f, text=f"── {text} ", font=F_HEAD, bg=BG, fg=ACC).pack(side="left")
        tk.Frame(f, bg=DIM, height=1).pack(side="left", fill="x", expand=True)

    def _entry(self, parent, var, width=8):
        return tk.Entry(parent, textvariable=var, width=width, font=F_MONO, bg=SURF, fg=TXT,
                        insertbackground=ACC, relief="flat", bd=4)

    def _option(self, parent, var, choices):
        m = tk.OptionMenu(parent, var, *choices)
        m.config(font=F_MONO, bg=SURF, fg=TXT, activebackground=ACC, activeforeground=BG,
                 relief="flat", highlightthickness=0, bd=0, width=18, anchor="w")
        m["menu"].config(font=F_MONO, bg=SURF, fg=TXT, activebackground=ACC)
        return m

    def _radios(self, parent, var, choices):
        for val, label in choices:
            tk.Radiobutton(parent, text=label, variable=var, value=val, bg=BG, fg=TXT,
                           selectcolor=SURF, activebackground=BG, activeforeground=ACC2,
                           font=F_BODY, anchor="w").pack(anchor="w", padx=6)

    def _row(self, parent, label):
        r = tk.Frame(parent, bg=BG)
        r.pack(fill="x", pady=2)
        tk.Label(r, text=label, font=F_BODY, bg=BG, fg=DIM, width=16, anchor="w").pack(side="left")
        return r

    def _button(self, parent, text, cmd, big=False):
        return tk.Button(parent, text=text, command=cmd, cursor="hand2", relief="flat", bd=0,
                         font=("Courier New", 12 if big else 9, "bold"),
                         bg=ACC if big else SURF, fg=BG if big else ACC2,
                         activebackground=ACC2, activeforeground=BG,
                         padx=18 if big else 8, pady=8 if big else 2)

    def _build(self):
        bar = tk.Frame(self, bg=ACC, height=50)
        bar.pack(fill="x")
        bar.pack_propagate(False)
        tk.Label(bar, text="◈  VIDEO → MAKECODE ARCADE  ◈", font=F_TITLE, bg=ACC, fg=BG).pack(expand=True)

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", padx=12, pady=4)
        left = tk.Frame(body, bg=BG)
        right = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True, padx=(0, 10))
        right.pack(side="left", fill="both", expand=True)

        # mode
        self._section(left, "MODE")
        self.v_mode = tk.StringVar(value="video")
        self._radios(left, self.v_mode, [("video", "Video → video player"),
                                         ("audio", "Audio only → sound for your own game")])
        r = self._row(left, "Audio name")
        self.v_ns = tk.StringVar(value="vtmcAudio")
        self._entry(r, self.v_ns, 14).pack(side="left")
        self.v_autoplay = tk.BooleanVar(value=True)
        tk.Checkbutton(r, text="start automatically", variable=self.v_autoplay, bg=BG, fg=TXT,
                       selectcolor=SURF, activebackground=BG, font=F_MONO).pack(side="left", padx=6)

        # files
        self._section(left, "FILES")
        self.v_in, self.v_out = tk.StringVar(), tk.StringVar()
        for label, var, cmd in (("Video", self.v_in, self._pick_in), ("Output .ts", self.v_out, self._pick_out)):
            r = self._row(left, label)
            self._entry(r, var, 34).pack(side="left", fill="x", expand=True)
            self._button(r, "…", cmd).pack(side="left", padx=(4, 0))
        self.info_lbl = tk.Label(left, text="", font=F_MONO, bg=BG, fg=DIM, anchor="w", justify="left")
        self.info_lbl.pack(fill="x")

        # timing
        self._section(left, "CLIP & TIMING")
        self.v_start, self.v_end = tk.StringVar(value="0"), tk.StringVar(value="")
        r = self._row(left, "Start / end (s)")
        self._entry(r, self.v_start).pack(side="left")
        tk.Label(r, text=" to ", bg=BG, fg=DIM, font=F_BODY).pack(side="left")
        self._entry(r, self.v_end).pack(side="left")
        tk.Label(r, text=" (blank = end)", bg=BG, fg=DIM, font=F_MONO).pack(side="left")
        self.v_fps = tk.StringVar(value=FPS_CHOICES[0])
        self._option(self._row(left, "Frame rate"), self.v_fps, FPS_CHOICES).pack(side="left")
        self.v_loop = tk.BooleanVar(value=True)
        tk.Checkbutton(left, text="Loop the video", variable=self.v_loop, bg=BG, fg=TXT, selectcolor=SURF,
                       activebackground=BG, font=F_BODY).pack(anchor="w", padx=6)

        # picture size
        self._section(left, "PICTURE SIZE")
        self.v_size = tk.StringVar(value="fit")
        self._radios(left, self.v_size, SIZE_CHOICES)
        self.v_scale = tk.StringVar(value="100%")
        self._option(self._row(left, "Scale"), self.v_scale, SCALE_CHOICES).pack(side="left")
        r = self._row(left, "Custom W x H")
        self.v_cw, self.v_ch = tk.StringVar(value="160"), tk.StringVar(value="120")
        self._entry(r, self.v_cw, 5).pack(side="left")
        tk.Label(r, text=" x ", bg=BG, fg=DIM, font=F_BODY).pack(side="left")
        self._entry(r, self.v_ch, 5).pack(side="left")
        tk.Label(r, text=" (>160x120 resizes the screen)", bg=BG, fg=DIM, font=F_MONO).pack(side="left")

        # colour
        self._section(right, "COLOUR")
        self.v_pal = tk.StringVar(value="scene")
        self._radios(right, self.v_pal, PAL_CHOICES)
        self.v_colours = tk.StringVar(value="16")
        self._option(self._row(right, "Colours"), self.v_colours, COLOUR_CHOICES).pack(side="left")
        self.v_dither = tk.IntVar(value=0)
        r = self._row(right, "Dithering")
        tk.Scale(r, from_=0, to=100, orient="horizontal", variable=self.v_dither, length=170,
                 bg=BG, fg=TXT, troughcolor=SURF, highlightthickness=0, font=F_MONO,
                 activebackground=ACC).pack(side="left")
        self.v_motion = tk.BooleanVar(value=True)
        tk.Checkbutton(right, text="Motion compensation (smaller files)", variable=self.v_motion, bg=BG,
                       fg=TXT, selectcolor=SURF, activebackground=BG, font=F_BODY).pack(anchor="w", padx=6)

        # audio
        self._section(right, "AUDIO")
        self.v_audio = tk.StringVar(value="pcm:standard")
        self._radios(right, self.v_audio, AUDIO_CHOICES)

        # output
        self._section(right, "CHECK")
        self.v_preview = tk.BooleanVar(value=True)
        tk.Checkbutton(right, text="Also write a preview .mp4 (what MakeCode will show/play)",
                       variable=self.v_preview, bg=BG, fg=TXT, selectcolor=SURF, activebackground=BG,
                       font=F_BODY).pack(anchor="w", padx=6)

        # progress / log
        bottom = tk.Frame(self, bg=PANEL)
        bottom.pack(fill="both", expand=True, padx=12, pady=(8, 6))
        top = tk.Frame(bottom, bg=PANEL)
        top.pack(fill="x", padx=10, pady=(8, 2))
        self.phase = tk.Label(top, text="Ready", font=F_HEAD, bg=PANEL, fg=DIM)
        self.phase.pack(side="left")
        self.pct = tk.Label(top, text="", font=F_HEAD, bg=PANEL, fg=ACC)
        self.pct.pack(side="right")
        self.bar_bg = tk.Frame(bottom, bg="#2a2a2a", height=14)
        self.bar_bg.pack(fill="x", padx=10)
        self.bar = tk.Frame(self.bar_bg, bg=ACC, height=14, width=0)
        self.bar.place(x=0, y=0, relheight=1)
        logf = tk.Frame(bottom, bg=PANEL)
        logf.pack(fill="both", expand=True, padx=10, pady=8)
        self.log = tk.Text(logf, height=11, width=100, bg="#0a0a0a", fg=DIM, font=F_MONO, relief="flat",
                           state="disabled", wrap="word")
        self.log.pack(side="left", fill="both", expand=True)
        sb = tk.Scrollbar(logf, command=self.log.yview)
        sb.pack(side="right", fill="y")
        self.log.configure(yscrollcommand=sb.set)
        for tag, col in (("ok", OK), ("err", ERR), ("warn", WARN), ("info", ACC2)):
            self.log.tag_config(tag, foreground=col)

        btns = tk.Frame(self, bg=BG)
        btns.pack(fill="x", padx=12, pady=(0, 12))
        self.b_est = self._button(btns, "ESTIMATE SIZE", self._estimate)
        self.b_est.pack(side="left")
        self.b_folder = self._button(btns, "OPEN OUTPUT FOLDER", self._open_folder)
        self.b_folder.pack(side="left", padx=6)
        self.b_cancel = self._button(btns, "CANCEL", self._cancel)
        self.b_cancel.pack(side="left")
        self.b_go = self._button(btns, "▶  CONVERT", self._convert, big=True)
        self.b_go.pack(side="right")

    # ---------- actions ----------
    def _pick_in(self):
        p = filedialog.askopenfilename(title="Choose a video",
                                       filetypes=[("Video or audio", "*.mp4 *.mkv *.mov *.avi *.webm *.wmv *.m4v *.gif "
                                                   "*.mp3 *.wav *.ogg *.flac *.m4a *.aac *.opus *.wma"),
                                                  ("All files", "*.*")])
        if not p:
            return
        self.v_in.set(p)
        if not self.v_out.get():
            self.v_out.set(os.path.splitext(p)[0] + ".ts")
        try:
            i = probe(p)
            self.duration = i.duration
            if i.width:
                self.info_lbl.config(text=f"{i.width}x{i.height}, {float(i.fps):.3f} fps, {i.duration:.1f} s, "
                                          f"audio: {'yes' if i.has_audio else 'no'}", fg=DIM)
            else:
                self.v_mode.set("audio")
                self.info_lbl.config(text=f"audio file, {i.duration:.1f} s", fg=DIM)
        except Exception as e:
            self.info_lbl.config(text=str(e), fg=ERR)

    def _pick_out(self):
        p = filedialog.asksaveasfilename(
            title="Save as", defaultextension=".ts",
            filetypes=[("TypeScript code to paste (.ts)", "*.ts"),
                       ("MakeCode project picture - drag onto the editor (.png)", "*.png"),
                       ("MakeCode project UF2 - import into the editor (.uf2)", "*.uf2")])
        if p:
            self.v_out.set(p)

    def _settings(self):
        fps = self.v_fps.get()
        end = self.v_end.get().strip()
        am = self.v_audio.get()
        return Settings(
            fps=None if fps.startswith("Source") else Fraction(fps),
            size=self.v_size.get(), scale=int(self.v_scale.get().rstrip("%")) / 100,
            custom_w=int(self.v_cw.get() or 160), custom_h=int(self.v_ch.get() or 120),
            namespace=self.v_ns.get().strip() or "vtmcAudio", autoplay=self.v_autoplay.get(),
            palette=self.v_pal.get(), colours=int(self.v_colours.get()),
            dither=self.v_dither.get() / 100, motion=self.v_motion.get(),
            audio=am != "none", audio_mode=am.split(":")[0] if am != "none" else "pcm",
            pcm_quality=am.split(":")[1] if am.startswith("pcm") else "standard",
            slots=int(am.split(":")[1]) if am.startswith("synth") else 16,
            start=float(self.v_start.get() or 0),
            end=float(end) if end else None, loop=self.v_loop.get(), preview=self.v_preview.get())

    def _check_inputs(self, need_out=True):
        if not os.path.isfile(self.v_in.get()):
            messagebox.showerror("VTMC", "Choose a video file first.")
            return False
        if need_out and not self.v_out.get():
            messagebox.showerror("VTMC", "Choose where to save the output.")
            return False
        try:
            self._settings()
        except ValueError:
            messagebox.showerror("VTMC", "Start/end must be numbers (seconds) and the custom size whole numbers.")
            return False
        return True

    def _run(self, job):
        self.busy = True
        self.cancel_flag = False
        for b in (self.b_go, self.b_est):
            b.config(state="disabled")

        def worker():
            try:
                job()
            except Exception as e:
                self.q.put(("log", f"ERROR: {e}", "err"))
                self.q.put(("phase", "Error", ERR))
            finally:
                self.q.put(("done",))
        threading.Thread(target=worker, daemon=True).start()

    def _convert(self):
        if self.busy or not self._check_inputs():
            return
        s, src, out = self._settings(), self.v_in.get(), self.v_out.get()
        self._log("─" * 60)

        audio_only = self.v_mode.get() == "audio"
        if audio_only and not s.audio:
            messagebox.showerror("VTMC", "Choose an audio quality (not 'No audio') for audio-only mode.")
            return

        def job():
            fn = convert_audio if audio_only else convert
            st = fn(src, out, s, progress=lambda ph, f: self.q.put(("prog", ph, f)),
                         log=lambda m: self.q.put(("log", m, "info")),
                         cancel=lambda: self.cancel_flag)
            mb = st["ts_bytes"] / 1024 / 1024
            what = f"{st['frames']} frames" if "frames" in st else f"{st['duration']:.1f} s of audio"
            self.q.put(("log", f"✔ Done in {st['seconds']:.0f}s: {what}, {st['ts_size']}", "ok"))
            if mb > 4:
                self.q.put(("log", "△ Large file: the MakeCode editor may be slow with it. Try a lower frame "
                                   "rate, fewer colours, a smaller scale or a shorter clip.", "warn"))
            if out.lower().endswith((".png", ".uf2")):
                self.q.put(("log", "Open arcade.makecode.com and drag the file onto the page (or Import → "
                                   "Import File). It also opens directly in the MakeCode Arcade Emulator.", "info"))
            elif audio_only:
                self.q.put(("log", f"Paste the .ts into your project (or add it as a new file), then call "
                                   f"{s.namespace}.play() where you want the sound.", "info"))
            else:
                self.q.put(("log", "Open arcade.makecode.com → New Project → JavaScript tab → select all → "
                                   "paste the contents of the .ts file.", "info"))
            self.q.put(("phase", "✔ Complete", OK))
        self._run(job)

    def _estimate(self):
        if self.busy or not self._check_inputs(need_out=False):
            return
        s, src = self._settings(), self.v_in.get()

        audio_only = self.v_mode.get() == "audio"

        def job():
            e = estimate(src, s, progress=lambda ph, f: self.q.put(("prog", ph, f)),
                         cancel=lambda: self.cancel_flag, audio_only=audio_only)
            mb = e["total_bytes"] / 1024 / 1024
            tag = "ok" if mb < 2 else ("warn" if mb < 5 else "err")
            self.q.put(("log", f"Estimated output: about {mb:.1f} MB for {e['duration']:.0f} s "
                               f"({e['per_second'] / 1024:.1f} KB per second of video)", tag))
            self.q.put(("phase", "Estimate ready", OK))
        self._run(job)

    def _cancel(self):
        self.cancel_flag = True

    def _open_folder(self):
        d = os.path.dirname(self.v_out.get() or self.v_in.get())
        if d and os.path.isdir(d):
            if sys.platform == "win32":
                os.startfile(d)
            else:
                subprocess.Popen(["xdg-open", d])

    # ---------- UI updates ----------
    def _log(self, msg, tag=None):
        self.log.config(state="normal")
        self.log.insert("end", msg + "\n", tag)
        self.log.see("end")
        self.log.config(state="disabled")

    def _poll(self):
        try:
            while True:
                m = self.q.get_nowait()
                if m[0] == "log":
                    self._log(m[1], m[2])
                elif m[0] == "prog":
                    self.phase.config(text=m[1], fg=ACC2)
                    self.pct.config(text=f"{int(m[2] * 100)} %")
                    self.bar.place_configure(width=max(2, int(self.bar_bg.winfo_width() * m[2])))
                elif m[0] == "phase":
                    self.phase.config(text=m[1], fg=m[2])
                elif m[0] == "done":
                    self.busy = False
                    for b in (self.b_go, self.b_est):
                        b.config(state="normal")
        except queue.Empty:
            pass
        self.after(50, self._poll)


if __name__ == "__main__":
    App().mainloop()
