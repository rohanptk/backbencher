# /// script
# requires-python = ">=3.10,<3.14"
# dependencies = ["sherpa-onnx>=2.0", "numpy", "imageio-ffmpeg"]
# ///
"""Offline Hinglish lecture transcriber: audio in, romanized .srt/.txt + ready-to-paste notes prompt out."""
import hashlib, json, os, queue, re, subprocess, sys, threading, time, urllib.request
from datetime import date
from pathlib import Path

APP = "Backbencher"
SR = 16000
HERE = Path(__file__).resolve().parent
PROMPTS = HERE / "prompts"
if sys.platform == "win32":
    DATA = Path(os.environ.get("APPDATA", Path.home())) / APP
elif sys.platform == "darwin":
    DATA = Path.home() / "Library" / "Application Support" / APP
else:
    DATA = Path.home() / ".config" / APP
SETTINGS = DATA / "settings.json"
MODELS = DATA / "models"
HF = "https://huggingface.co/daxpatel235/sherpa-onnx-whisper-hindi2hinglish-apex-int8/resolve/main/"
# name -> (url, sha256); hashes from the model card, pinned so a swapped upload is caught
FILES = {
    "encoder.int8.onnx": (HF + "encoder.int8.onnx", "10b2367b4b2322af17d514f0fe4e3478ea961430c8f7e4abeee8fef8467f5117"),
    "decoder.int8.onnx": (HF + "decoder.int8.onnx", "0027d77940755df96a66dfdca0b15626c6c9772ca5fc48a37dd6b48bdd044065"),
    "tokens.txt": (HF + "tokens.txt", "febeed8e568f92d9ca984580bc2e6b605b867dc5ba4486f9646de381b44a8226"),
    "silero_vad.onnx": ("https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/silero_vad.onnx",
                        "9e2449e1087496d8d4caba907f23e0bd3f78d91fa552479bb9c23ac09cbb1fd6"),
}
CHECKS = {"srt": True, "txt": True, "prompt_md": True, "prompt_txt": False, "clipboard": True}


# ---------- text helpers ----------
def srt_time(sec):
    ms = int(round(sec * 1000))
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"


def dedupe_loops(text):
    """Collapse Whisper's hallucination loops ("ras, ras, ras, ...") to a single occurrence."""
    return re.sub(r"\b(\w+(?:\W+\w+){0,7}?)(?:[\s,.!?]+\1\b){2,}[.,]?", r"\1", text, flags=re.I)


def safe_name(s):
    return re.sub(r'[<>:"/\\|?*]+', "-", s).strip(" .") or "Untitled"


def build_srt(segs):
    return "\n".join(f"{i}\n{srt_time(s)} --> {srt_time(e)}\n{t or '[inaudible]'}\n"
                     for i, (s, e, t) in enumerate(segs, 1))


def build_txt(segs, para_gap=3.0):
    paras, cur, last_end = [], [], None
    for s, e, t in segs:
        if not t:
            continue
        if cur and s - last_end > para_gap:
            paras.append(" ".join(cur)); cur = []
        cur.append(t); last_end = e
    if cur:
        paras.append(" ".join(cur))
    return "\n\n".join(paras) + "\n"


def build_prompt(prompt_text, transcript):
    marker = "[PASTE YOUR RAW CLASS TRANSCRIPT HERE]"
    if marker in prompt_text:
        return prompt_text.replace(marker, transcript)
    return f"{prompt_text.rstrip()}\n\n---\nTRANSCRIPT:\n\n{transcript}"


def selftest():
    assert srt_time(0) == "00:00:00,000"
    assert srt_time(3725.5) == "01:02:05,500"
    assert dedupe_loops("chakarcha grass and ras, ras, ras, ras, ras, ras") == "chakarcha grass and ras"
    assert dedupe_loops("head head head head h") == "head h"
    assert dedupe_loops("I will add to the ritchi, I will add to the ritchi, I will add to the ritchi") == "I will add to the ritchi"
    assert dedupe_loops("of of the") == "of of the"  # a double is normal speech, only 3+ is a loop
    assert safe_name('Term 4: "Q/A"') == "Term 4- -Q-A-"
    assert build_txt([(0, 1, "a"), (1.5, 2, "b"), (9, 10, "c"), (11, 12, "")]) == "a b\n\nc\n"
    assert "X" in build_prompt("go [PASTE YOUR RAW CLASS TRANSCRIPT HERE]", "X")
    assert build_prompt("go", "X").endswith("X")
    print("selftest ok")


# ---------- models ----------
def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def ensure_models(status):
    MODELS.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in FILES.items():
        dst = MODELS / name
        if dst.exists():
            continue
        tmp = dst.with_suffix(".part")
        with urllib.request.urlopen(url) as r, open(tmp, "wb") as f:
            total, done = int(r.headers.get("Content-Length", 0)), 0
            while b := r.read(1 << 20):
                f.write(b); done += len(b)
                status(f"Downloading model (one time): {name} {done >> 20}/{total >> 20} MB")
        status(f"Verifying {name}...")
        if sha256(tmp) != digest:
            tmp.unlink()
            raise RuntimeError(f"Download of {name} is corrupted (checksum mismatch). Try again.")
        tmp.replace(dst)


# ---------- transcription ----------
def load_audio(path):
    import imageio_ffmpeg, numpy as np
    # shortcut: whole file held in RAM (~230 MB per hour of audio); stream it if 3h+ recordings become common
    cmd = [imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-protocol_whitelist", "file", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"]
    p = subprocess.run(cmd, capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError(f"Could not read audio from {Path(path).name}: {p.stderr.decode(errors='ignore')[-300:]}")
    return np.frombuffer(p.stdout, dtype=np.float32)


class Transcriber:
    def __init__(self):
        import sherpa_onnx as so
        self.so = so
        m = str(MODELS) + os.sep
        self.rec = so.OfflineRecognizer.from_whisper(
            encoder=m + "encoder.int8.onnx", decoder=m + "decoder.int8.onnx", tokens=m + "tokens.txt",
            language="en",  # the Hinglish model writes Hindi in Latin script under the "en" token
            task="transcribe", num_threads=min(8, os.cpu_count() or 4))

    def speech_chunks(self, a):
        c = self.so.VadModelConfig()
        c.silero_vad.model = str(MODELS / "silero_vad.onnx")
        c.silero_vad.min_silence_duration = 0.3
        c.silero_vad.max_speech_duration = 15
        c.sample_rate = SR
        vad = self.so.VoiceActivityDetector(c, buffer_size_in_seconds=60)
        segs = []
        def pull():
            while not vad.empty():
                segs.append((vad.front.start, vad.front.start + len(vad.front.samples))); vad.pop()
        for i in range(0, len(a), 512):
            vad.accept_waveform(a[i:i + 512]); pull()
        vad.flush(); pull()
        # glue neighbouring speech into <=15 s chunks: Whisper does better with context than with fragments
        chunks = []
        for s, e in segs:
            if chunks and e - chunks[-1][0] <= 15 * SR and s - chunks[-1][1] < 1.5 * SR:
                chunks[-1][1] = e; chunks[-1][2].append((s, e))
            else:
                chunks.append([s, e, [(s, e)]])
        return chunks

    def decode(self, a, s, e):
        st = self.rec.create_stream()
        st.accept_waveform(SR, a[max(0, s):min(len(a), e)])
        self.rec.decode_stream(st)
        t = st.result.text.strip()
        return "" if t.lower() in ("", "nan") else dedupe_loops(t)  # the model emits "nan" for unclear audio

    def run(self, path, progress):
        a = load_audio(path)
        chunks = self.speech_chunks(a)
        out, t0 = [], time.time()
        for i, (s, e, parts) in enumerate(chunks):
            t = self.decode(a, s, e)
            if not t and len(parts) > 1:  # the "nan" answer depends on where the cut falls: retry smaller cuts
                t = " ".join(filter(None, (self.decode(a, ps, pe) for ps, pe in parts)))
            if not t:
                t = self.decode(a, s - SR, e + SR)
            out.append((s / SR, e / SR, t))
            frac = e / len(a)
            el = time.time() - t0
            progress(frac, f"{Path(path).name}: {frac:.0%}, about {el / max(frac, 1e-3) * (1 - frac) / 60:.0f} min left")
        return out


# ---------- settings ----------
def load_settings():
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_settings(s):
    DATA.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, indent=2), encoding="utf-8")


# ---------- GUI ----------
def main():
    import tkinter as tk
    from tkinter import ttk, filedialog, simpledialog, messagebox

    root = tk.Tk()
    root.title("Backbencher - offline Hinglish lecture transcriber")
    root.withdraw()
    cfg = load_settings()
    while not cfg.get("cohort"):
        v = simpledialog.askstring("First run", "Your cohort (e.g. PGP 2026, Section B):", parent=root)
        if v is None:
            return
        cfg["cohort"] = v.strip()
    if not cfg.get("out_root"):
        messagebox.showinfo("First run", "Pick the folder where all transcripts should be saved.")
        d = filedialog.askdirectory(title="Transcripts folder")
        if not d:
            return
        cfg["out_root"] = d
    cfg.setdefault("terms", []); cfg.setdefault("courses", []); cfg.setdefault("checks", dict(CHECKS))
    save_settings(cfg)
    root.deiconify()

    pad = {"padx": 6, "pady": 3}
    frm = ttk.Frame(root, padding=10); frm.grid(sticky="nsew")
    root.columnconfigure(0, weight=1); root.rowconfigure(0, weight=1)

    cohort_var = tk.StringVar(value=cfg["cohort"])
    ttk.Label(frm, text="Cohort:").grid(row=0, column=0, sticky="w", **pad)
    ttk.Label(frm, textvariable=cohort_var).grid(row=0, column=1, sticky="w", **pad)
    def change_cohort():
        v = simpledialog.askstring("Cohort", "Cohort:", initialvalue=cohort_var.get(), parent=root)
        if v and v.strip():
            cohort_var.set(v.strip()); cfg["cohort"] = v.strip(); save_settings(cfg)
    ttk.Button(frm, text="Change", command=change_cohort).grid(row=0, column=2, sticky="w", **pad)

    ttk.Label(frm, text="Term:").grid(row=1, column=0, sticky="w", **pad)
    term = ttk.Combobox(frm, values=cfg["terms"]); term.set(cfg.get("term", ""))
    term.grid(row=1, column=1, columnspan=2, sticky="ew", **pad)
    ttk.Label(frm, text="Course:").grid(row=2, column=0, sticky="w", **pad)
    course = ttk.Combobox(frm, values=cfg["courses"]); course.set(cfg.get("course", ""))
    course.grid(row=2, column=1, columnspan=2, sticky="ew", **pad)
    ttk.Label(frm, text="(pick from the list or type a new one)", foreground="gray").grid(row=3, column=1, sticky="w", padx=6)

    files = []
    ttk.Label(frm, text="Recordings:").grid(row=4, column=0, sticky="nw", **pad)
    lb = tk.Listbox(frm, height=4, width=60); lb.grid(row=4, column=1, columnspan=2, sticky="ew", **pad)
    def add_files():
        for f in filedialog.askopenfilenames(title="Audio files", filetypes=[
                ("Audio/video", "*.aac *.m4a *.mp3 *.wav *.ogg *.opus *.flac *.wma *.amr *.3gp *.mp4 *.mkv *.webm"),
                ("All files", "*.*")]):
            if f not in files:
                files.append(f); lb.insert("end", Path(f).name)
    def clear_files():
        files.clear(); lb.delete(0, "end")
    bf = ttk.Frame(frm); bf.grid(row=5, column=1, sticky="w")
    ttk.Button(bf, text="Add audio...", command=add_files).pack(side="left", padx=6)
    ttk.Button(bf, text="Clear", command=clear_files).pack(side="left")

    checks = {k: tk.BooleanVar(value=cfg["checks"].get(k, v)) for k, v in CHECKS.items()}
    of = ttk.LabelFrame(frm, text="Save", padding=6); of.grid(row=6, column=0, columnspan=3, sticky="ew", **pad)
    for i, (k, label) in enumerate([("srt", "Transcript .srt"), ("txt", "Transcript .txt"),
                                    ("prompt_md", "Notes prompt .md (upload to Claude/Gemini)"),
                                    ("prompt_txt", "Notes prompt .txt"), ("clipboard", "Copy notes prompt to clipboard")]):
        ttk.Checkbutton(of, text=label, variable=checks[k]).grid(row=i // 2, column=i % 2, sticky="w", padx=4)

    prompt_files = sorted(PROMPTS.glob("*.txt")) if PROMPTS.exists() else []
    ttk.Label(frm, text="Notes prompt:").grid(row=7, column=0, sticky="w", **pad)
    prompt = ttk.Combobox(frm, state="readonly", values=[p.stem for p in prompt_files])
    if prompt_files:
        prompt.set(cfg.get("prompt") if cfg.get("prompt") in prompt["values"] else prompt_files[0].stem)
    prompt.grid(row=7, column=1, columnspan=2, sticky="ew", **pad)

    bar = ttk.Progressbar(frm, maximum=1.0); bar.grid(row=8, column=0, columnspan=3, sticky="ew", **pad)
    status = tk.StringVar(value=f"Saving to {cfg['out_root']}")
    ttk.Label(frm, textvariable=status, wraplength=480).grid(row=9, column=0, columnspan=3, sticky="w", **pad)
    go = ttk.Button(frm, text="Transcribe"); go.grid(row=10, column=2, sticky="e", **pad)
    frm.columnconfigure(1, weight=1)

    events = queue.Queue()  # worker thread -> UI thread

    def poll():
        try:
            while True:
                kind, val = events.get_nowait()
                if kind == "status":
                    status.set(val)
                elif kind == "progress":
                    bar["value"], txt = val; status.set(txt)
                elif kind == "clip":
                    root.clipboard_clear(); root.clipboard_append(val)
                elif kind == "done":
                    go["state"] = "normal"; status.set(val)
                    if val.startswith("Error"):
                        messagebox.showerror("Transcription failed", val)
        except queue.Empty:
            pass
        root.after(200, poll)

    def worker(jobs, opts, prompt_text, out_dir):
        try:
            ensure_models(lambda m: events.put(("status", m)))
            events.put(("status", "Loading model..."))
            tr = Transcriber()
            for f in jobs:
                segs = tr.run(f, lambda fr, m: events.put(("progress", (fr, m))))
                p = Path(f)
                base = out_dir / f"{date.fromtimestamp(p.stat().st_mtime).isoformat()} {safe_name(p.stem)}"
                txt = build_txt(segs)
                if opts["srt"]:
                    base.with_name(base.name + ".srt").write_text(build_srt(segs), encoding="utf-8")
                if opts["txt"]:
                    base.with_name(base.name + ".txt").write_text(txt, encoding="utf-8")
                if prompt_text is not None:
                    full = build_prompt(prompt_text, txt)
                    if opts["prompt_md"]:
                        base.with_name(base.name + " - notes prompt.md").write_text(full, encoding="utf-8")
                    if opts["prompt_txt"]:
                        base.with_name(base.name + " - notes prompt.txt").write_text(full, encoding="utf-8")
                    if opts["clipboard"]:
                        events.put(("clip", full))  # last file wins when several are queued
            events.put(("done", f"Done. Saved in {out_dir}"))
            if sys.platform == "win32":
                os.startfile(out_dir)
            elif sys.platform == "darwin":
                subprocess.run(["open", str(out_dir)])
        except Exception as ex:  # surface every failure in the window instead of dying silently
            events.put(("done", f"Error: {ex}"))

    def start():
        t, c = term.get().strip(), course.get().strip()
        if not (t and c and files):
            messagebox.showwarning("Missing info", "Fill in Term and Course and add at least one recording.")
            return
        for key, val, box in (("terms", t, term), ("courses", c, course)):
            if val not in cfg[key]:
                cfg[key].append(val); box["values"] = cfg[key]
        cfg.update(term=t, course=c, prompt=prompt.get(), checks={k: v.get() for k, v in checks.items()})
        save_settings(cfg)
        opts = cfg["checks"]
        if not (opts["srt"] or opts["txt"] or opts["prompt_md"] or opts["prompt_txt"] or opts["clipboard"]):
            messagebox.showwarning("Nothing to save", "Tick at least one output.")
            return
        want_prompt = opts["prompt_md"] or opts["prompt_txt"] or opts["clipboard"]
        prompt_text = (PROMPTS / f"{prompt.get()}.txt").read_text(encoding="utf-8") if want_prompt and prompt.get() else None
        out_dir = Path(cfg["out_root"]) / safe_name(cfg["cohort"]) / safe_name(t) / safe_name(c)
        out_dir.mkdir(parents=True, exist_ok=True)
        go["state"] = "disabled"; bar["value"] = 0
        threading.Thread(target=worker, args=(list(files), opts, prompt_text, out_dir), daemon=True).start()

    go["command"] = start
    poll()
    root.mainloop()


if __name__ == "__main__":
    selftest() if "--selftest" in sys.argv else main()
