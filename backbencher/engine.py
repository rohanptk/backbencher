"""Offline Hinglish lecture transcriber: audio in, romanized .srt/.txt + ready-to-paste notes prompt out."""
import hashlib, json, os, re, subprocess, sys, time, urllib.request
from pathlib import Path

APP = "Backbencher"
SR = 16000
PROMPTS = Path(__file__).resolve().parent / "prompts"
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
