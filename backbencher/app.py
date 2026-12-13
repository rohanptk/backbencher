"""Backbencher window: welcome (first run), queue of recordings, recent transcripts, settings."""
import json, queue, shutil, sys, threading, time, traceback, webbrowser
import tkinter as tk
from collections import deque
from datetime import date
from pathlib import Path
from tkinter import filedialog, messagebox

import customtkinter as ctk
from tkinterdnd2 import DND_FILES, TkinterDnD

from . import engine as E, gpu as G, notes as N, system as S

THEME = Path(__file__).with_name("theme.json")
TOK = {k: tuple(v) for k, v in json.loads(THEME.read_text(encoding="utf-8"))["backbencher"].items()}
LOG = E.DATA / "backbencher.log"
USER_PROMPTS = E.DATA / "prompts"
DEFAULT_OPTS = {"srt": True, "txt": True, "prompt_md": True, "prompt_txt": False, "clipboard": True, "notes": False}
OPT_LABELS = [("srt", "Transcript .srt"), ("txt", "Transcript .txt"), ("prompt_md", "Notes prompt .md"),
              ("prompt_txt", "Notes prompt .txt"), ("clipboard", "Copy notes prompt when done"), ("notes", "Write notes")]
ON_HIGHLIGHT = "#1F2430"  # dark text on the yellow highlighter in both modes


def font(size, weight="normal"):
    return ctk.CTkFont(size=size, weight=weight)


def fmt_minutes(sec):
    h, m = divmod(max(1, round(sec / 60)), 60)
    return f"{h} h {m} min" if h else f"{m} min"


def rule(parent, color=TOK["rule"], **size):
    """1-3 px line. CTkFrame draws nothing that thin, so use a plain Tk frame and follow light/dark mode."""
    f = tk.Frame(parent, bg=color[ctk.get_appearance_mode() == "Dark"], highlightthickness=0, **size)
    ctk.AppearanceModeTracker.add(lambda mode: f.winfo_exists() and f.configure(bg=color[mode == "Dark"]))
    return f


def plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def mru(items, value):
    return [value] + [i for i in items if i != value]


def notes_args(cfg):
    return {"model": cfg.get("ollama_model") or None, "ratio": cfg.get("ollama_ratio", N.OUT_RATIO)}


def learn_ratio(cfg, transcript, notes):
    """Remember how long the notes run per transcript word, so the next progress estimate starts closer."""
    words = len(transcript.split())
    if words > 500:
        cfg["ollama_ratio"] = round(len(notes.split()) / words, 3)


def eta_text(frac, started):
    if frac < 0.03:
        return ""
    el = time.time() - started
    return f"   ~{fmt_minutes(el / frac * (1 - frac))} left"


def gpu_on(cfg, gpu):
    """GPU mode is on, this laptop has a supported card, and the files are there."""
    return bool(cfg.get("gpu") and gpu and G.installed(gpu[0]))


def active_speed(cfg, gpu):
    if gpu_on(cfg, gpu):
        return cfg.get("gpu_speed") or cfg["speed"] * G.SPEEDUP[gpu[0]]
    return cfg["speed"]


def power_warning(state, gpu):
    if gpu:
        return {"battery": "On battery: GPU mode drains it fast. Plug in the main charger.",
                "draining": "This charger can't keep up with GPU mode. Expect slower runs or a draining battery."}.get(state)
    return "On battery: plug in, this takes a while." if state == "battery" else None


def size_text(mb):
    return f"{mb / 1024:.1f} GB" if mb >= 1024 else f"{mb} MB"


def offer_text(cfg, gpu):
    cpu, mb = 90 * 60 / cfg["speed"], G.download_mb(gpu[0])
    return (f"Your laptop has an {gpu[1]}. GPU mode transcribes a 90-minute class in about "
            f"{fmt_minutes(cpu / G.SPEEDUP[gpu[0]])} instead of {fmt_minutes(cpu)}.\n"
            + (f"It's a one-time {size_text(mb)} download." if mb else "It's ready to use, no download needed.")
            + " Best when plugged into your main charger.")


def should_offer(cfg, gpu, platform=sys.platform):
    return platform == "win32" and gpu is not None and not cfg.get("gpu_offer_seen") and not cfg.get("gpu")


def gpu_notes(app):
    """Words for the line under the recordings when GPU mode is on but can't be used."""
    if app.gpu_missing:
        return ["GPU mode is on, but your graphics card is switched off (Eco mode in Armoury Crate or a similar setting). Using CPU."]
    return []


def install_gpu(app, pack, status, done):
    """Download GPU mode in a worker thread, then turn it on; done(error or None) runs on the Tk thread.
    False if a download is already running (popup and Settings would write the same file)."""
    if app.installing:
        return False
    app.installing = True
    def finish(err):
        app.installing = False
        done(err)
    def work():
        try:
            G.install(pack, lambda m: app.ui(status, m))
            app.cfg["gpu"] = True
            app.ui(app.save)
            app.ui(finish, None)
        except Exception as ex:
            traceback.print_exc()
            app.ui(finish, str(ex).splitlines()[0][:200])
    threading.Thread(target=work, daemon=True).start()
    return True


class GpuOffer(ctk.CTkToplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Faster transcription")
        self.transient(app)
        self.resizable(False, False)
        ctk.CTkLabel(self, text="Faster transcription is available", font=font(16, "bold")).pack(anchor="w", padx=20, pady=(18, 6))
        self.msg = ctk.CTkLabel(self, text=offer_text(app.cfg, app.gpu), wraplength=420, justify="left")
        self.msg.pack(anchor="w", padx=20)
        box = ctk.CTkFrame(self, fg_color="transparent"); box.pack(anchor="e", padx=20, pady=16)
        self.later = ctk.CTkButton(box, text="Not now", width=100, fg_color="transparent", border_width=1,
                                   text_color=TOK["ink"], hover_color=TOK["rule"], command=self.not_now)
        self.later.pack(side="left", padx=(0, 8))
        self.on = ctk.CTkButton(box, text="Turn on GPU mode", width=160, command=self.turn_on)
        self.on.pack(side="left")
        self.after(100, self.lift)

    def not_now(self):
        self.app.cfg["gpu_offer_seen"] = True
        self.app.save()
        self.destroy()

    def turn_on(self):
        self.app.cfg["gpu_offer_seen"] = True
        self.on.configure(state="disabled", text="Downloading…"); self.later.configure(state="disabled")
        def done(err):
            if not self.winfo_exists():
                return
            if err:
                self.msg.configure(text=f"Couldn't turn on GPU mode: {err}\nYou can try again in Settings.")
                self.later.configure(state="normal", text="Close", command=self.destroy)
            else:
                self.destroy()
            if isinstance(self.app.screen, Main):
                self.app.screen.refresh()
        if not install_gpu(self.app, self.app.gpu[0], lambda m: self.winfo_exists() and self.msg.configure(text=m), done):
            self.msg.configure(text="GPU mode is already downloading. You can follow it in Settings.")
            self.later.configure(state="normal", text="Close", command=self.destroy)


class App(ctk.CTk, TkinterDnD.DnDWrapper):
    def __init__(self):
        super().__init__()
        try:
            self.TkdndVersion = TkinterDnD._require(self)
        except Exception:  # drag and drop is a nicety: Browse still works without it
            traceback.print_exc()
            self.TkdndVersion = None
        self.title("Backbencher")
        self.geometry("860x680")
        self.minsize(700, 540)
        self.cfg = E.load_settings()
        self.cfg.setdefault("terms", []); self.cfg.setdefault("courses", [])
        self.cfg.setdefault("opts", dict(DEFAULT_OPTS)); self.cfg.setdefault("speed", 4.0)
        self.events = queue.Queue()  # worker threads hand UI updates to the Tk thread through this
        self.busy = False
        card = self.cfg.get("gpu_card")
        self.gpu = tuple(card) if card else None  # (pack, card name); the last one seen until Windows answers
        self.gpu_missing = False  # GPU mode is on, but the card has gone (Eco mode)
        self.installing = False
        self.live_gpu = None  # the running GPU engine, closed with the window
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        self.after(120, self.poll)
        self.screen = None
        ready = self.cfg.get("cohort") and self.cfg.get("out_root") and E.find_models(E.app_dir(), E.DATA)
        self.show(Main if ready else Welcome)
        if sys.platform == "win32":
            threading.Thread(target=lambda: self.ui(self.gpu_detected, G.detect_gpus()), daemon=True).start()

    def gpu_detected(self, names, platform=sys.platform):
        if names is None:  # Windows didn't answer in time: keep the card we knew
            return
        gpu = G.pick_pack(names)
        self.gpu_missing = bool(gpu is None and self.cfg.get("gpu") and self.cfg.get("gpu_card"))
        if gpu and self.cfg.get("gpu_card") != list(gpu):
            self.cfg["gpu_card"] = list(gpu)
            self.save()
        self.gpu = gpu
        if isinstance(self.screen, Main):
            self.screen.refresh()
            if should_offer(self.cfg, gpu, platform):
                GpuOffer(self)

    def show(self, cls):
        if self.screen:
            self.screen.destroy()
        self.screen = cls(self)
        self.screen.pack(fill="both", expand=True, padx=24, pady=18)
        if cls is Main and should_offer(self.cfg, self.gpu):  # finished first-run setup after the GPU was found
            GpuOffer(self)

    def ui(self, fn, *args):
        self.events.put((fn, args))

    def poll(self):
        try:
            while True:
                fn, args = self.events.get_nowait()
                try:
                    fn(*args)
                except Exception:  # e.g. an update for a row the user already removed; must not stop the loop
                    traceback.print_exc()
        except queue.Empty:
            pass
        self.after(120, self.poll)

    def save(self):
        E.save_settings(self.cfg)

    def on_close(self):
        if self.busy and not messagebox.askyesno("Stop transcribing?", "Finished recordings are kept.", parent=self):
            return
        if self.live_gpu:
            self.live_gpu.close()
        self.destroy()


# ---------------------------------------------------------------- welcome
class Welcome(ctk.CTkFrame):
    def __init__(self, app):
        super().__init__(app, fg_color="transparent")
        self.app, self.cancel = app, threading.Event()
        cfg = app.cfg
        ctk.CTkLabel(self, text="Set up Backbencher", font=font(22, "bold")).pack(anchor="w")
        ctk.CTkLabel(self, text="Three things, once. After this it opens straight to your recordings.",
                     font=font(13), text_color=TOK["muted"]).pack(anchor="w", pady=(2, 18))

        box = self.step("1", "Your cohort", "Used to name the top folder of your transcripts.")
        self.cohort = ctk.CTkEntry(box, width=360, placeholder_text="e.g. PGP 2026, Section B", font=font(14))
        if cfg.get("cohort"):
            self.cohort.insert(0, cfg["cohort"])
        self.cohort.bind("<KeyRelease>", lambda e: self.refresh())
        self.cohort.pack(side="left")

        self.folder = Path(cfg.get("out_root") or Path.home() / "Documents" / "Backbencher")
        box = self.step("2", "Transcripts folder", "Everything Backbencher writes goes in here, sorted by term and course.")
        self.folder_lbl = ctk.CTkLabel(box, text=str(self.folder), font=font(13))
        self.folder_lbl.pack(side="left")
        ctk.CTkButton(box, text="Change", width=80, command=self.pick_folder).pack(side="left", padx=10)

        box = self.step("3", "Speech model", "Runs on this laptop, so your recordings never leave it.")
        self.model_lbl = ctk.CTkLabel(box, text="", font=font(13), wraplength=480, justify="left")
        self.model_lbl.pack(side="left")
        self.model_btn = ctk.CTkButton(box, text="Download (1 GB)", width=140, command=self.download)
        self.models = E.find_models(E.app_dir(), E.DATA)
        if self.models:
            self.model_lbl.configure(text="Ready")
        else:
            self.model_lbl.configure(text="Needs a one-time download. You can fill in the rest meanwhile.")
            self.model_btn.pack(side="left", padx=10)

        self.start = ctk.CTkButton(self, text="Start", width=140, height=36, font=font(14, "bold"), command=self.finish)
        self.start.pack(anchor="w", pady=(24, 0))
        self.refresh()

    def step(self, num, title, hint):
        """One numbered setup step; returns the frame its input goes in."""
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(fill="x", pady=8)
        ctk.CTkLabel(row, text=num, font=font(20, "bold"), text_color=TOK["ink"], width=32, anchor="nw").grid(row=0, column=0, rowspan=3, sticky="n")
        ctk.CTkLabel(row, text=title, font=font(15, "bold")).grid(row=0, column=1, sticky="w")
        ctk.CTkLabel(row, text=hint, font=font(12), text_color=TOK["muted"]).grid(row=1, column=1, sticky="w")
        box = ctk.CTkFrame(row, fg_color="transparent")
        box.grid(row=2, column=1, sticky="w", pady=(6, 0))
        return box

    def pick_folder(self):
        d = filedialog.askdirectory(title="Transcripts folder", initialdir=self.folder.parent if self.folder.parent.exists() else Path.home())
        if d:
            self.folder = Path(d)
            self.folder_lbl.configure(text=str(self.folder))

    def download(self):
        self.model_btn.configure(state="disabled", text="Downloading…")
        def work():
            try:
                self.models = E.ensure_models(lambda m: self.app.ui(lambda: self.model_lbl.configure(text=m)), self.cancel)
                self.app.ui(self.downloaded, None)
            except Exception as ex:
                traceback.print_exc()
                self.app.ui(self.downloaded, str(ex))
        threading.Thread(target=work, daemon=True).start()

    def downloaded(self, error):
        if error:
            self.model_lbl.configure(text=error, text_color=TOK["margin"])
            self.model_btn.configure(state="normal", text="Try again")
        else:
            self.model_lbl.configure(text="Ready", text_color=TOK["text"])
            self.model_btn.pack_forget()
        self.refresh()

    def refresh(self):
        ok = self.cohort.get().strip() and self.models
        self.start.configure(state="normal" if ok else "disabled")

    def finish(self):
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
        except OSError as ex:
            messagebox.showerror("Can't use that folder", f"{ex}\nPick another folder.", parent=self.app)
            return
        self.app.cfg.update(cohort=self.cohort.get().strip(), out_root=str(self.folder))
        self.app.save()
        self.app.show(Main)

    def destroy(self):
        self.cancel.set()
        super().destroy()


# ---------------------------------------------------------------- queue row
class Row(ctk.CTkFrame):
    def __init__(self, main, path):
        super().__init__(main.list, fg_color="transparent")
        self.main, self.path, self.duration = main, Path(path), 0.0
        self.state, self.cancel, self.lines = "checking", threading.Event(), deque(maxlen=3)
        self.base = self.prompt = None
        self.columnconfigure(0, weight=1)

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.grid(row=0, column=0, sticky="ew", pady=(10, 2))
        top.columnconfigure(0, weight=1)
        self.title = ctk.CTkEntry(top, font=font(15), border_width=0, fg_color="transparent")
        self.title.insert(0, self.path.stem.replace("_", " ").strip())
        self.title.grid(row=0, column=0, sticky="ew")
        self.date = ctk.CTkEntry(top, width=104, font=font(12), border_width=0, fg_color="transparent", justify="right")
        self.date.insert(0, date.fromtimestamp(self.path.stat().st_mtime).isoformat() if self.path.exists() else "")
        self.date.grid(row=0, column=1)
        self.dur = ctk.CTkLabel(top, text="", font=font(12), text_color=TOK["muted"], width=64)
        self.dur.grid(row=0, column=2)
        self.action = ctk.CTkButton(top, text="Remove", width=72, height=24, font=font(12), fg_color="transparent",
                                    text_color=TOK["muted"], hover_color=TOK["rule"], command=self.on_action)
        self.action.grid(row=0, column=3, padx=(6, 0))

        self.status = ctk.CTkLabel(self, text="Checking the file…", font=font(12), text_color=TOK["muted"], anchor="w", justify="left", wraplength=640)
        self.status.grid(row=1, column=0, sticky="w", padx=6)
        self.bar = ctk.CTkProgressBar(self, height=8)
        self.bar.set(0)
        self.preview_old = ctk.CTkLabel(self, text="", font=font(12), text_color=TOK["muted"], anchor="w", justify="left", wraplength=640)
        self.preview_new = ctk.CTkLabel(self, text="", font=font(12), fg_color=TOK["hi"], text_color=ON_HIGHLIGHT,
                                        corner_radius=3, anchor="w", justify="left", wraplength=640)
        self.actions = ctk.CTkFrame(self, fg_color="transparent")
        rule(self, height=1).grid(row=9, column=0, sticky="ew", pady=(10, 0))

    # ---- state changes (UI thread only)
    def set_status(self, text, color=None):
        self.status.configure(text=text, text_color=color or TOK["muted"])

    def checked(self, duration):
        if duration is None:
            self.state = "bad"
            self.set_status("Couldn't read this file. It may be incomplete; try re-exporting it from your recorder app.", TOK["margin"])
        else:
            self.state, self.duration = "ready", duration
            self.dur.configure(text=fmt_minutes(duration))
            self.set_status("Ready")
        self.main.refresh()

    def set_waiting(self):
        self.state = "waiting"
        self.set_status("Waiting")
        self.action.configure(text="Cancel")

    def set_running(self):
        self.state = "running"
        self.bar.grid(row=2, column=0, sticky="ew", padx=6, pady=(4, 2))
        self.set_status("Starting…")

    def progress(self, frac, started):
        self.bar.set(frac)
        self.set_status(f"{frac:.0%}" + (eta_text(frac, started) or f"   ~{fmt_minutes(E.eta_seconds(self.duration, self.main.app.cfg['speed']))} left"))

    def add_preview(self, text):
        self.lines.append(text if len(text) < 160 else text[:157] + "…")
        older = list(self.lines)[:-1]
        self.preview_old.configure(text="\n".join(older))
        self.preview_new.configure(text=f" {self.lines[-1]} ")
        if older:
            self.preview_old.grid(row=3, column=0, sticky="w", padx=6, pady=(4, 0))
        self.preview_new.grid(row=4, column=0, sticky="w", padx=6, pady=(2, 0))

    def clear_live(self):
        for w in (self.bar, self.preview_old, self.preview_new):
            w.grid_forget()

    def set_done(self, segs, base, prompt):
        self.state, self.base, self.prompt = "done", base, prompt
        self.clear_live()
        words = sum(len(t.split()) for _, _, t in segs)
        unclear = E.unclear_ratio(segs)
        msg = f"{words:,} words, {unclear:.0%} unclear"
        if unclear > 0.3:
            msg += "\nLots of unclear audio. Sitting closer or asking the professor to use the mic helps."
        self.summary = msg
        self.set_status(msg, TOK["text"])
        self.action.configure(text="Remove")
        self.show_actions()

    def show_actions(self):
        for w in self.actions.winfo_children():
            w.destroy()
        result_actions(self.actions, self.main.app, self.base, self.prompt)
        self.actions.grid(row=5, column=0, sticky="w", padx=2, pady=(6, 0))

    def set_notes(self, msg, frac=0.0, started=None):
        self.state = "notes"
        self.action.configure(text="Cancel")
        self.bar.grid(row=2, column=0, sticky="ew", padx=6, pady=(4, 2))
        self.bar.set(frac)
        eta = eta_text(frac, started) if started else ""
        self.set_status(f"{self.summary}\n{msg}: {frac:.0%}{eta}\nThe transcript is already saved.", TOK["text"])

    def notes_finished(self, error=None):
        self.state = "done"
        self.bar.grid_forget()
        self.action.configure(text="Remove")
        if error is None:
            self.set_status(f"{self.summary}\nNotes saved.", TOK["text"])
        else:
            self.set_status(f"{self.summary}\n{error}", TOK["margin"])
        self.show_actions()

    def set_failed(self, error):
        self.state = "failed"
        self.clear_live()
        self.set_status(str(error).splitlines()[0][:200], TOK["margin"])
        self.action.configure(text="Remove")
        ctk.CTkButton(self.actions, text="Details", width=70, height=24, font=font(12),
                      command=lambda: messagebox.showinfo("What went wrong", f"{error}\n\nFull details are in {LOG}", parent=self.main.app)).pack(side="left", padx=4)
        self.actions.grid(row=5, column=0, sticky="w", padx=2, pady=(6, 0))

    def set_cancelled(self):
        self.state = "cancelled"
        self.clear_live()
        self.set_status("Cancelled. Nothing was saved for this recording.")
        self.action.configure(text="Remove")

    def on_action(self):
        if self.state in ("waiting", "running", "notes"):
            self.cancel.set()
            self.set_status("Cancelling…")
        else:
            self.main.rows.remove(self)
            self.destroy()
            self.main.refresh()

    def out_name(self):
        try:
            d = date.fromisoformat(self.date.get().strip()).isoformat()
        except ValueError:
            d = date.fromtimestamp(self.path.stat().st_mtime).isoformat()
        return f"{d} {E.safe_name(self.title.get().strip() or self.path.stem)}"


def result_actions(parent, app, base, prompt):
    """Copy notes prompt / Open transcript / Show in folder, shared by finished rows and Recent."""
    txt = base.with_name(base.name + ".txt")
    srt = base.with_name(base.name + ".srt")
    transcript = txt if txt.exists() else srt
    def copy():
        text = prompt
        if text is None:
            saved = [base.with_name(f"{base.name} - notes prompt{x}") for x in (".md", ".txt")]
            saved = [p for p in saved if p.exists()]
            text = saved[0].read_text(encoding="utf-8") if saved else E.build_prompt(app.current_prompt_text(), txt.read_text(encoding="utf-8"))
        app.clipboard_clear(); app.clipboard_append(text)
        btn.configure(text="Notes prompt copied")
        app.after(2500, lambda: btn.winfo_exists() and btn.configure(text="Copy notes prompt"))
    btn = ctk.CTkButton(parent, text="Copy notes prompt", width=150, height=26, font=font(12), command=copy)
    btn.pack(side="left", padx=4)
    if not txt.exists() and prompt is None:
        btn.configure(state="disabled")
    notes = N.notes_path(base)
    if notes.exists():
        ctk.CTkButton(parent, text="Open notes", width=110, height=26, font=font(12), command=lambda: S.open_path(notes)).pack(side="left", padx=4)
    elif txt.exists():
        def make():
            nb.configure(state="disabled", text="Starting…")
            transcript, prompt_text, kw = txt.read_text(encoding="utf-8"), app.current_prompt_text(), notes_args(app.cfg)
            def work():
                try:
                    t0 = time.time()
                    def show(m, f):
                        app.ui(lambda: nb.winfo_exists() and nb.configure(text=f"Notes {f:.0%}{eta_text(f, t0).replace('   ~', ', ')}"))
                    text = N.make_notes(transcript, prompt_text, status=show, **kw)
                    out = N.save_notes(base, text)
                    learn_ratio(app.cfg, transcript, text)
                    app.ui(app.save)
                    app.ui(lambda: nb.winfo_exists() and nb.configure(state="normal", text="Open notes", command=lambda: S.open_path(out)))
                except Exception as ex:
                    traceback.print_exc()
                    app.ui(lambda e=str(ex): (nb.winfo_exists() and nb.configure(state="normal", text="Make notes"), messagebox.showerror("Couldn't write notes", e, parent=app)))
            threading.Thread(target=work, daemon=True).start()  # shortcut: no cancel for this button; closing the app stops it
        nb = ctk.CTkButton(parent, text="Make notes", width=150, height=26, font=font(12), command=make)
        nb.pack(side="left", padx=4)
    for label, fn in (("Open transcript", lambda: S.open_path(transcript)), ("Show in folder", lambda: S.open_path(transcript, reveal=True))):
        ctk.CTkButton(parent, text=label, width=120, height=26, font=font(12), fg_color="transparent", border_width=1,
                      text_color=TOK["ink"], hover_color=TOK["rule"], command=fn,
                      state="normal" if transcript.exists() else "disabled").pack(side="left", padx=4)


# ---------------------------------------------------------------- main screen
class Main(ctk.CTkFrame):
    def __init__(self, app):
        super().__init__(app, fg_color="transparent")
        self.app, self.rows = app, []
        self.gpu_note = ""  # "GPU mode didn't work this time", kept until the next run
        cfg = app.cfg
        app.current_prompt_text = self.prompt_text

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x")
        ctk.CTkLabel(head, text="Backbencher", font=font(22, "bold"), text_color=TOK["ink"]).pack(side="left")
        ctk.CTkButton(head, text="Settings", width=84, fg_color="transparent", border_width=1, text_color=TOK["ink"],
                      hover_color=TOK["rule"], command=lambda: Settings(app, self)).pack(side="right")
        self.view = ctk.CTkSegmentedButton(head, values=["New", "Recent"], command=self.switch, font=font(13))
        self.view.set("New")
        self.view.pack(side="right", padx=12)

        crumb = ctk.CTkFrame(self, fg_color="transparent")
        crumb.pack(fill="x", pady=(14, 8))
        self.cohort_lbl = ctk.CTkLabel(crumb, text=cfg["cohort"], font=font(14, "bold"), text_color=TOK["ink"])
        self.cohort_lbl.pack(side="left")
        ctk.CTkLabel(crumb, text="  ›  ", font=font(14), text_color=TOK["muted"]).pack(side="left")
        self.term = ctk.CTkComboBox(crumb, values=cfg["terms"], width=150, font=font(14), command=lambda v: self.refresh())
        self.term.set(cfg.get("term", ""))
        self.term.pack(side="left")
        ctk.CTkLabel(crumb, text="  ›  ", font=font(14), text_color=TOK["muted"]).pack(side="left")
        self.course = ctk.CTkComboBox(crumb, values=cfg["courses"], width=300, font=font(14), command=lambda v: self.refresh())
        self.course.set(cfg.get("course", ""))
        self.course.pack(side="left")
        for cb in (self.term, self.course):
            cb.bind("<KeyRelease>", lambda e: self.refresh())
        self.dest = ctk.CTkLabel(self, text="", font=font(12), text_color=TOK["muted"], anchor="w")
        self.dest.pack(fill="x", pady=(0, 6))

        # queue: a ruled page with a red margin line
        self.page = ctk.CTkFrame(self, fg_color="transparent")
        self.page.pack(fill="both", expand=True)
        rule(self.page, TOK["margin"], width=2).pack(side="left", fill="y", padx=(4, 14))
        self.list = ctk.CTkScrollableFrame(self.page, fg_color="transparent")
        self.list.pack(side="left", fill="both", expand=True)
        self.drop = ctk.CTkFrame(self.list, fg_color=TOK["surface"], border_width=1, border_color=TOK["rule"], corner_radius=10)
        self.drop_msg = ctk.CTkLabel(self.drop, text="Drop class recordings here", font=font(16))
        self.drop_msg.pack(pady=(28, 4))
        ctk.CTkLabel(self.drop, text="Audio or video from any recorder app. You can drop a whole folder.", font=font(12), text_color=TOK["muted"]).pack()
        ctk.CTkButton(self.drop, text="Browse", width=110, command=self.browse).pack(pady=(10, 28))
        self.drop.pack(fill="x", pady=10)

        self.recent = ctk.CTkScrollableFrame(self.page, fg_color="transparent")

        # save options (collapsible)
        self.opts = {k: ctk.BooleanVar(value=cfg["opts"].get(k, v)) for k, v in DEFAULT_OPTS.items()}
        self.opt_toggle = ctk.CTkButton(self, text="", anchor="w", fg_color="transparent", text_color=TOK["text"],
                                        hover_color=TOK["rule"], font=font(13), command=self.toggle_opts)
        self.opt_toggle.pack(fill="x", pady=(10, 0))
        self.opt_box = ctk.CTkFrame(self, fg_color="transparent")
        for i, (k, label) in enumerate(OPT_LABELS):
            ctk.CTkCheckBox(self.opt_box, text=label, variable=self.opts[k], font=font(13), command=self.refresh).grid(row=i // 3, column=i % 3, sticky="w", padx=8, pady=4)
        prompts = sorted(p.stem for p in USER_PROMPTS.glob("*.txt")) or ["(no prompts)"]
        ctk.CTkLabel(self.opt_box, text="Notes prompt", font=font(13)).grid(row=2, column=0, sticky="w", padx=8, pady=4)
        self.prompt = ctk.CTkOptionMenu(self.opt_box, values=prompts, font=font(13), command=lambda v: self.refresh())
        self.prompt.set(cfg.get("prompt") if cfg.get("prompt") in prompts else prompts[0])
        self.prompt.grid(row=2, column=1, sticky="w", padx=8)
        self.opts_open = "opts_seen" not in cfg  # open on first run, collapsed afterwards

        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.pack(fill="x", side="bottom", pady=(8, 0))
        foot.columnconfigure(0, weight=1)
        self.pre = ctk.CTkLabel(foot, text="", font=font(13), anchor="w", justify="left", wraplength=520)
        self.pre.grid(row=0, column=0, sticky="w")
        self.warn = ctk.CTkLabel(foot, text="", font=font(13), anchor="w", justify="left", text_color=TOK["margin"], wraplength=520)
        self.warn.grid(row=1, column=0, sticky="w")
        self.go = ctk.CTkButton(foot, text="", height=38, width=220, font=font(14, "bold"), command=self.start)
        self.go.grid(row=0, column=1, rowspan=2, sticky="e")
        self.next_bar = ctk.CTkFrame(self, fg_color=TOK["surface"], border_width=1, border_color=TOK["rule"], corner_radius=8)
        self.next_msg = ctk.CTkLabel(self.next_bar, text="", font=font(13))
        self.next_msg.pack(side="left", padx=12, pady=8)
        for label, url in (("Open Gemini", "https://gemini.google.com/app"), ("Open Claude", "https://claude.ai/new")):
            ctk.CTkButton(self.next_bar, text=label, width=110, height=28, command=lambda u=url: webbrowser.open(u)).pack(side="right", padx=6)

        if app.TkdndVersion:
            app.drop_target_register(DND_FILES)
            app.dnd_bind("<<Drop>>", lambda e: self.add(app.tk.splitlist(e.data)))
        self.render_opts()
        self.refresh()

    # ---- options
    def toggle_opts(self):
        self.opts_open = not self.opts_open
        self.render_opts()

    def render_opts(self):
        chosen = [label for k, label in OPT_LABELS if self.opts[k].get()]
        arrow = "▾" if self.opts_open else "▸"
        self.opt_toggle.configure(text=f"{arrow}  Save: {', '.join(chosen) if chosen else 'nothing selected'}")
        if self.opts_open:
            self.opt_box.pack(fill="x", after=self.opt_toggle)
        else:
            self.opt_box.pack_forget()

    def prompt_text(self):
        p = USER_PROMPTS / f"{self.prompt.get()}.txt"
        return p.read_text(encoding="utf-8") if p.exists() else ""

    # ---- adding files
    def browse(self):
        files = filedialog.askopenfilenames(parent=self.app, title="Class recordings", filetypes=[
            ("Audio and video", " ".join(f"*{x}" for x in sorted(E.AUDIO_EXTS))), ("All files", "*.*")])
        self.add(files)

    def add(self, paths):
        known = {r.path for r in self.rows}
        new = [Row(self, p) for p in E.expand_inputs(paths) if p not in known and p.is_file()]
        for r in new:
            r.pack(fill="x", before=self.drop)
        self.rows += new
        def probe():
            for r in new:
                d = E.probe_duration(r.path)
                self.app.ui(r.checked, d)
        threading.Thread(target=probe, daemon=True).start()
        self.refresh()

    # ---- pre-flight line and button
    def refresh(self):
        term, course = self.term.get().strip(), self.course.get().strip()
        self.dest.configure(text=f"Transcripts go in {Path(self.app.cfg['out_root']) / E.safe_name(self.app.cfg['cohort']) / E.safe_name(term) / E.safe_name(course)}"
                            if term and course else "Pick or type a term and a course. They decide which folder your transcripts go in.")
        if self.app.busy:
            return
        self.app.cfg["opts"] = {k: v.get() for k, v in self.opts.items()}
        self.render_opts()
        ready = [r for r in self.rows if r.state == "ready"]
        self.drop_msg.configure(text="Drop more recordings here" if self.rows else "Drop class recordings here")
        if not ready:
            self.pre.configure(text="Add recordings to get started." if not self.rows else "Nothing ready to transcribe yet.")
            self.warn.configure(text="")
            self.go.configure(text="Transcribe", state="disabled")
            return
        total = sum(r.duration for r in ready)
        gpu = gpu_on(self.app.cfg, self.app.gpu)
        eta = E.eta_seconds(total, active_speed(self.app.cfg, self.app.gpu))
        self.pre.configure(text=f"{plural(len(ready), 'recording')}, {fmt_minutes(total)} of audio, about {fmt_minutes(eta)} on this laptop"
                                + (" with GPU mode." if gpu else "."))
        warns = ([self.gpu_note] if self.gpu_note else []) + gpu_notes(self.app)
        if pw := power_warning(S.power_state(), gpu):
            warns.append(pw)
        root = Path(self.app.cfg["out_root"])
        if root.exists() and S.free_disk_mb(root) < 500:
            warns.append("Low disk space.")
        self.warn.configure(text="  ".join(warns))
        self.go.configure(text=f"Transcribe {plural(len(ready), 'recording')}", state="normal")

    # ---- run the queue
    def start(self):
        cfg, term, course = self.app.cfg, self.term.get().strip(), self.course.get().strip()
        if not term or not course:
            self.warn.configure(text="Fill in the term and course first, so the transcripts land in the right folder.")
            return
        try:
            out_dir = E.resolve_out_dir(cfg["out_root"], cfg["cohort"], term, course)
        except FileNotFoundError as ex:
            self.warn.configure(text=str(ex))
            return
        cfg.update(term=term, course=course, terms=mru(cfg["terms"], term), courses=mru(cfg["courses"], course),
                   prompt=self.prompt.get(), opts_seen=True)
        self.term.configure(values=cfg["terms"]); self.course.configure(values=cfg["courses"])
        self.app.save()
        opts = dict(cfg["opts"])
        wants_prompt = opts["prompt_md"] or opts["prompt_txt"] or opts["clipboard"]
        prompt_text = self.prompt_text() if wants_prompt else None
        jobs = [r for r in self.rows if r.state == "ready"]
        for r in jobs:
            r.set_waiting()
        names = {r: E.fit_name(out_dir, r.out_name()).name for r in jobs}  # read Tk entries here, not from the worker thread
        self.app.busy = True
        self.gpu_note = ""
        self.go.configure(text="Transcribing…", state="disabled")
        self.opts_open = False
        self.render_opts()
        notes = (self.prompt_text(), notes_args(cfg)) if opts.get("notes") else None
        pack = self.app.gpu[0] if gpu_on(cfg, self.app.gpu) else None
        threading.Thread(target=self.work, args=(jobs, names, out_dir, opts, prompt_text, course, notes, pack), daemon=True).start()
        self.after(10_000, self.power_tick)

    def work(self, jobs, names, out_dir, opts, prompt_text, course, notes=None, pack=None):
        ui = self.app.ui
        try:
            models = E.ensure_models(lambda m: ui(lambda: self.pre.configure(text=m)))
            ui(lambda: self.pre.configure(text="Loading the speech model…"))
            tr = None
            if pack:
                try:
                    tr = self.app.live_gpu = G.GpuTranscriber(models, pack)
                except G.GpuFailed:
                    traceback.print_exc()
                    ui(self.gpu_fell_back)
            tr = tr or E.Transcriber(models)
        except Exception as ex:
            traceback.print_exc()
            for r in jobs:
                ui(r.set_failed, ex)
            ui(self.finished)
            return
        total = sum(r.duration for r in jobs) or 1
        done = 0.0
        with S.keep_awake(), S.full_speed():
            for r in jobs:
                if r.cancel.is_set():
                    ui(r.set_cancelled)
                    continue
                ui(r.set_running)
                t0 = time.time()
                def prog(frac, _msg, r=r, t0=t0, done=done):
                    ui(r.progress, frac, t0)
                    ui(self.app.title, f"{(done + frac * r.duration) / total:.0%} · Backbencher")
                try:
                    try:
                        segs = tr.run(r.path, prog, cancel=r.cancel, on_text=lambda t, r=r: ui(r.add_preview, t))
                    except G.GpuFailed:  # driver reset, out of GPU memory: this recording and the rest go to the CPU
                        traceback.print_exc()
                        tr.close(); self.app.live_gpu = None
                        ui(self.gpu_fell_back)
                        tr, t0 = E.Transcriber(models), time.time()
                        segs = tr.run(r.path, prog, cancel=r.cancel, on_text=lambda t, r=r: ui(r.add_preview, t))
                    prompt, where = E.save_outputs(segs, out_dir / names[r], opts, prompt_text, E.DATA / "Unsaved")
                    base = where / names[r]
                    wall = time.time() - t0
                    if r.duration > 60:
                        self.app.cfg["gpu_speed" if isinstance(tr, G.GpuTranscriber) else "speed"] = round(r.duration / wall, 2)
                    ui(self.one_done, r, segs, base, prompt, opts, course, where != out_dir)
                    if notes:
                        self.write_notes(r, base, E.build_txt(segs), notes)
                except E.Cancelled:
                    ui(r.set_cancelled)
                except Exception as ex:
                    traceback.print_exc()
                    ui(r.set_failed, ex)
                done += r.duration
        if self.app.live_gpu:
            self.app.live_gpu.close(); self.app.live_gpu = None
        ui(self.finished)

    def power_tick(self):
        """During a GPU run, every 10 s: a travel charger keeps up at idle and only falls behind under load."""
        if not self.app.busy:
            return
        if self.app.live_gpu:
            self.warn.configure(text="  ".join(filter(None, [self.gpu_note, power_warning(S.power_state(), True)])))
        self.after(10_000, self.power_tick)

    def gpu_fell_back(self):
        self.gpu_note = "GPU mode didn't work this time, used CPU."
        self.warn.configure(text=self.gpu_note)

    def write_notes(self, r, base, txt, notes):
        """Worker thread: notes for one finished transcript. Failures never touch the saved transcript."""
        ui = self.app.ui
        t0 = time.time()
        ui(r.set_notes, "Getting the notes model ready", 0.0)
        try:
            text = N.make_notes(txt, notes[0], status=lambda m, f: ui(r.set_notes, m, f, t0), cancel=r.cancel, **notes[1])
            N.save_notes(base, text)
            learn_ratio(self.app.cfg, txt, text)
            ui(r.notes_finished)
            ui(lambda: (self.next_msg.configure(text="Notes saved next to the transcript."),
                        self.next_bar.pack(fill="x", pady=(10, 0), before=self.opt_toggle)))
        except E.Cancelled:
            ui(r.notes_finished, "Notes cancelled.")
        except Exception as ex:
            traceback.print_exc()
            ui(r.notes_finished, f"Couldn't write notes: {str(ex).splitlines()[0][:200]}")

    def one_done(self, r, segs, base, prompt, opts, course, moved=False):
        r.set_done(segs, base, prompt)
        if moved:
            r.set_status(r.status.cget("text") + f"\nCouldn't save in your Transcripts folder (is the drive still connected?), so it's in {base.parent}", TOK["margin"])
        if prompt and opts["clipboard"]:
            self.app.clipboard_clear(); self.app.clipboard_append(prompt)
            self.next_msg.configure(text="Notes prompt copied. Paste it into Claude or Gemini.")
        elif prompt:
            self.next_msg.configure(text="Notes prompt saved next to the transcript. Upload it to Claude or Gemini.")
        if prompt:
            self.next_bar.pack(fill="x", pady=(10, 0), before=self.opt_toggle)
        S.notify("Transcribed", f"{course}: {r.title.get()}", self.app)

    def finished(self):
        self.app.busy = False
        self.app.title("Backbencher")
        self.app.save()
        self.go.configure(text="Transcribed", state="disabled")
        self.app.after(3000, self.refresh)

    # ---- recent
    def switch(self, view):
        if view == "Recent":
            self.list.pack_forget()
            for w in self.recent.winfo_children():
                w.destroy()
            root = Path(self.app.cfg["out_root"])
            items = E.last_transcripts(root) if root.exists() else []
            if not items:
                ctk.CTkLabel(self.recent, text="Nothing transcribed yet. Your last 15 transcripts will show up here.",
                             font=font(13), text_color=TOK["muted"]).pack(anchor="w", pady=20)
            for p in items:
                row = ctk.CTkFrame(self.recent, fg_color="transparent")
                row.pack(fill="x", pady=(10, 0))
                ctk.CTkLabel(row, text=p.stem, font=font(15), anchor="w").pack(anchor="w", padx=6)
                rel = p.parent.relative_to(root) if p.parent.is_relative_to(root) else p.parent
                ctk.CTkLabel(row, text=" › ".join(rel.parts), font=font(12), text_color=TOK["muted"]).pack(anchor="w", padx=6)
                acts = ctk.CTkFrame(row, fg_color="transparent")
                acts.pack(anchor="w", pady=(4, 0))
                result_actions(acts, self.app, p.with_suffix(""), None)
                rule(row, height=1).pack(fill="x", pady=(10, 0))
            self.recent.pack(side="left", fill="both", expand=True)
        else:
            self.recent.pack_forget()
            self.list.pack(side="left", fill="both", expand=True)


# ---------------------------------------------------------------- settings
class Settings(ctk.CTkToplevel):
    def __init__(self, app, main):
        super().__init__(app)
        self.app, self.main = app, main
        self.title("Settings")
        self.geometry("560x620")
        self.transient(app)
        cfg = app.cfg
        pad = {"anchor": "w", "padx": 20}

        ctk.CTkLabel(self, text="Cohort", font=font(14, "bold")).pack(pady=(18, 2), **pad)
        box = ctk.CTkFrame(self, fg_color="transparent"); box.pack(**pad)
        self.cohort = ctk.CTkEntry(box, width=280); self.cohort.insert(0, cfg["cohort"]); self.cohort.pack(side="left")
        ctk.CTkButton(box, text="Save", width=70, command=self.save_cohort).pack(side="left", padx=8)

        ctk.CTkLabel(self, text="Transcripts folder", font=font(14, "bold")).pack(pady=(14, 2), **pad)
        box = ctk.CTkFrame(self, fg_color="transparent"); box.pack(**pad)
        self.folder = ctk.CTkLabel(box, text=cfg["out_root"], wraplength=360, justify="left"); self.folder.pack(side="left")
        ctk.CTkButton(box, text="Change", width=80, command=self.change_folder).pack(side="left", padx=8)

        ctk.CTkLabel(self, text="Speech model", font=font(14, "bold")).pack(pady=(14, 2), **pad)
        found = E.find_models(E.app_dir(), E.DATA)
        bundled = found is not None and found == E.app_dir() / "models"
        self.model = ctk.CTkLabel(self, text="Included with this copy of the app" if bundled else ("Ready" if found else "Not downloaded"), wraplength=500, justify="left")
        self.model.pack(**pad)
        if not bundled:
            ctk.CTkButton(self, text="Download again", width=130, command=self.redownload).pack(pady=(4, 0), **pad)

        self.gpu_switch = None
        if app.gpu:  # only laptops with a dedicated graphics card see this
            ctk.CTkLabel(self, text="Speed", font=font(14, "bold")).pack(pady=(14, 2), **pad)
            box = ctk.CTkFrame(self, fg_color="transparent"); box.pack(**pad)
            self.gpu_switch = ctk.CTkSwitch(box, text="GPU mode", command=self.toggle_gpu)
            self.gpu_switch.pack(side="left")
            self.gpu_info = ctk.CTkLabel(box, text="", text_color=TOK["muted"], wraplength=300, justify="left")
            self.gpu_info.pack(side="left", padx=10)
            self.gpu_remove = ctk.CTkButton(box, text="Remove download", width=130, fg_color="transparent", border_width=1,
                                            text_color=TOK["ink"], hover_color=TOK["rule"], command=self.remove_gpu)
            self.show_gpu()

        ctk.CTkLabel(self, text="Notes", font=font(14, "bold")).pack(pady=(14, 2), **pad)
        ctk.CTkLabel(self, text="Written on this laptop through Ollama. Model name:",
                     text_color=TOK["muted"], wraplength=500, justify="left").pack(**pad)
        box = ctk.CTkFrame(self, fg_color="transparent"); box.pack(pady=(6, 0), **pad)
        self.nmodel = ctk.CTkEntry(box, width=200)
        self.nmodel.insert(0, cfg.get("ollama_model") or N.DEFAULT_MODEL)
        self.nmodel.pack(side="left")
        ctk.CTkButton(box, text="Save", width=60, command=self.save_notes).pack(side="left", padx=8)

        ctk.CTkLabel(self, text=f"This laptop transcribes at about {cfg['speed']:.1f}x real time.", text_color=TOK["muted"]).pack(pady=(14, 2), **pad)
        box = ctk.CTkFrame(self, fg_color="transparent"); box.pack(pady=(8, 0), **pad)
        ctk.CTkButton(box, text="Open prompts folder", command=lambda: S.open_path(USER_PROMPTS)).pack(side="left")
        ctk.CTkButton(box, text="Open log", command=lambda: LOG.exists() and S.open_path(LOG)).pack(side="left", padx=8)
        self.after(100, self.lift)

    def show_gpu(self, msg=None):
        pack, have = self.app.gpu[0], G.installed(self.app.gpu[0])
        (self.gpu_switch.select if gpu_on(self.app.cfg, self.app.gpu) else self.gpu_switch.deselect)()
        self.gpu_info.configure(text=msg or (f"uses {size_text(G.PACKS[pack]['mb'] + G.MODEL['mb'] + G.VAD['mb'])}" if have
                                             else f"{size_text(G.download_mb(pack))} download, {self.app.gpu[1]}"))
        if have:
            self.gpu_remove.pack(side="left")
        else:
            self.gpu_remove.pack_forget()

    def toggle_gpu(self):
        pack = self.app.gpu[0]
        if not self.gpu_switch.get():
            self.app.cfg["gpu"] = False; self.app.save(); self.show_gpu(); self.main.refresh()
        elif G.installed(pack):
            self.app.cfg["gpu"] = True; self.app.save(); self.show_gpu(); self.main.refresh()
        elif self.app.installing:
            self.gpu_switch.deselect(); self.show_gpu("Already downloading. This turns on by itself when it's done.")
        else:
            self.gpu_switch.configure(state="disabled")
            def done(err):
                if self.winfo_exists():
                    self.gpu_switch.configure(state="normal")
                    self.show_gpu(f"Couldn't turn on GPU mode: {err}" if err else None)
                self.main.refresh()
            install_gpu(self.app, pack, lambda m: self.winfo_exists() and self.gpu_info.configure(text=m), done)

    def remove_gpu(self):
        if self.app.busy:
            self.show_gpu("Wait for the current transcription to finish.")
            return
        G.remove(self.app.gpu[0])
        self.app.cfg["gpu"] = False; self.app.save(); self.show_gpu(); self.main.refresh()

    def save_notes(self):
        self.app.cfg["ollama_model"] = self.nmodel.get().strip()
        self.app.save()

    def save_cohort(self):
        v = self.cohort.get().strip()
        if v:
            self.app.cfg["cohort"] = v; self.app.save()
            self.main.cohort_lbl.configure(text=v)

    def change_folder(self):
        d = filedialog.askdirectory(parent=self, title="Transcripts folder")
        if d:
            self.app.cfg["out_root"] = d; self.app.save()
            self.folder.configure(text=d)
            self.main.refresh()

    def redownload(self):
        if self.app.busy or not messagebox.askyesno("Download again?", "This deletes the downloaded speech model (1 GB) and downloads it again.", parent=self):
            return
        for n in E.FILES:
            (E.MODELS / n).unlink(missing_ok=True)
        def work():
            try:
                E.ensure_models(lambda m: self.app.ui(lambda: self.model.configure(text=m)))
                self.app.ui(lambda: self.model.configure(text="Ready"))
            except Exception as ex:
                traceback.print_exc()
                self.app.ui(lambda e=str(ex): self.model.configure(text=e))
        threading.Thread(target=work, daemon=True).start()


def seed_prompts():
    USER_PROMPTS.mkdir(parents=True, exist_ok=True)
    for p in E.PROMPTS.glob("*.txt"):
        if not (USER_PROMPTS / p.name).exists():
            shutil.copy(p, USER_PROMPTS / p.name)


def run():
    E.redirect_stderr(LOG)
    print(f"--- Backbencher started {time.strftime('%Y-%m-%d %H:%M:%S')}", file=__import__("sys").stderr)
    try:
        seed_prompts()
        ctk.set_appearance_mode("system")
        ctk.set_default_color_theme(str(THEME))
        App().mainloop()
    except Exception:
        traceback.print_exc()
        messagebox.showerror("Backbencher couldn't start", f"Details are in {LOG}")


def smoke():
    """Build the real window, check a failing UI update can't stall later ones, close. Used by CI."""
    seed_prompts()
    ctk.set_default_color_theme(str(THEME))
    app = App()
    ran = []
    app.ui(lambda: 1 / 0)  # e.g. a probe result arriving for a row the user already removed
    app.ui(lambda: ran.append(True))
    deadline = time.time() + 5
    while not ran and time.time() < deadline:
        app.update(); time.sleep(0.05)
    app.destroy()
    assert ran, "UI updates stopped after one failed"
    _smoke_gpu()


def _smoke_gpu():
    """GPU mode UI without a GPU: card detection and installs are faked."""
    import types
    started, gate = [], threading.Event()
    fake = types.SimpleNamespace(installing=False, cfg={}, save=lambda: None, ui=lambda fn, *a: fn(*a))
    real_install = G.install
    G.install = lambda pack, status, cancel=None: (started.append(pack), gate.wait(5))
    try:  # popup and Settings, or Settings twice: one download at a time (no window needed)
        assert install_gpu(fake, "vulkan", lambda m: None, lambda e: None) is True
        assert install_gpu(fake, "vulkan", lambda m: None, lambda e: None) is False and fake.installing
        gate.set()
        deadline = time.time() + 5
        while fake.installing and time.time() < deadline:
            time.sleep(0.02)
        assert started == ["vulkan"] and not fake.installing and fake.cfg["gpu"] is True
    finally:
        G.install = real_install
    rtx = ("vulkan", "NVIDIA GeForce RTX 5070 Laptop GPU")
    assert power_warning("battery", True) == "On battery: GPU mode drains it fast. Plug in the main charger."
    assert power_warning("draining", True) == "This charger can't keep up with GPU mode. Expect slower runs or a draining battery."
    assert power_warning("ac", True) is None and power_warning(None, True) is None
    assert power_warning("battery", False) == "On battery: plug in, this takes a while." and power_warning("draining", False) is None
    real_installed = G.installed
    G.installed = lambda pack: True
    try:
        assert active_speed({"speed": 4.0, "gpu": True}, rtx) == 4.0 * G.SPEEDUP["vulkan"]
        assert active_speed({"speed": 4.0, "gpu": True, "gpu_speed": 12.0}, rtx) == 12.0
        assert active_speed({"speed": 4.0, "gpu": False, "gpu_speed": 12.0}, rtx) == 4.0
        assert active_speed({"speed": 4.0, "gpu": True}, None) == 4.0
    finally:
        G.installed = real_installed
    G_dl = G.download_mb
    G.download_mb = lambda pack: 575
    try:
        t = offer_text({"speed": 3.8}, rtx)
        assert "NVIDIA GeForce RTX 5070 Laptop GPU" in t and "about 8 min instead of 24 min" in t and "575 MB" in t, t
        assert should_offer({}, rtx, "win32") and not should_offer({"gpu_offer_seen": True}, rtx, "win32")
        assert not should_offer({}, None, "win32") and not should_offer({}, rtx, "darwin")
        assert not should_offer({"gpu": True}, rtx, "win32")  # already turned on in Settings
        G.download_mb = lambda pack: 0
        assert "no download needed" in offer_text({"speed": 3.8}, rtx) and "0 MB" not in offer_text({"speed": 3.8}, rtx)
        G.download_mb = lambda pack: 575
        app = App()
        app.save = lambda: None
        app.cfg = {**app.cfg, "speed": 3.8}
        app.cfg.pop("gpu_offer_seen", None)
        app.gpu_detected([rtx[1]], platform="win32")
        offers = [w for w in app.winfo_children() if isinstance(w, GpuOffer)]
        assert len(offers) == 1
        offers[0].not_now()
        assert app.cfg["gpu_offer_seen"] and not app.cfg.get("gpu")
        app.gpu_detected(["Intel(R) UHD Graphics", rtx[1]], platform="win32")  # second launch: no popup
        assert not [w for w in app.winfo_children() if isinstance(w, GpuOffer) and w.winfo_exists()]
        assert app.cfg["gpu_card"] == list(rtx)
        app.gpu_detected(None, platform="win32")  # Windows too slow to answer: keep the card we know
        assert app.gpu == rtx and not app.gpu_missing
        app.cfg["gpu"] = True
        app.gpu_detected(["Intel(R) UHD Graphics"], platform="win32")  # card switched off (Eco mode)
        assert app.gpu is None and app.gpu_missing and "switched off" in " ".join(gpu_notes(app))
        app.cfg["gpu"] = False
        app.gpu_detected([rtx[1]], platform="win32")
        assert not app.gpu_missing and gpu_notes(app) == []
        app.cfg["gpu"] = False
        if isinstance(app.screen, Main):
            m, real_state = app.screen, S.power_state
            try:  # during a GPU run, a travel charger only falls behind under load: checked every 10 s
                app.busy, app.live_gpu = True, object()
                S.power_state = lambda: "draining"
                m.power_tick()
                assert "can't keep up" in m.warn.cget("text")
                S.power_state = lambda: "ac"
                m.gpu_note = "GPU mode didn't work this time, used CPU."
                m.power_tick()
                assert m.warn.cget("text") == m.gpu_note
                app.live_gpu = None  # CPU run: the 10 s check leaves the line alone
                S.power_state = lambda: "draining"
                m.power_tick()
                assert m.warn.cget("text") == m.gpu_note
            finally:
                S.power_state, app.busy, app.live_gpu, m.gpu_note = real_state, False, None, ""
            s = Settings(app, app.screen)
            assert s.gpu_switch is not None
            s.destroy()
            app.gpu = None
            s = Settings(app, app.screen)
            assert s.gpu_switch is None  # no dedicated GPU: no Speed row
            s.destroy()
        app.destroy()
    finally:
        G.download_mb = G_dl
