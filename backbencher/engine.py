"""Offline Hinglish lecture transcriber: audio in, romanized .srt/.txt + ready-to-paste notes prompt out."""
import hashlib, http.client, json, os, re, socket, ssl, subprocess, sys, time, urllib.error, urllib.request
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
    # 80 chars keeps <root>/<cohort>/<term>/<course>/<name> under Windows' 260-char path limit
    return re.sub(r'[<>:"/\\|?*]+', "-", s).strip(" .")[:80].strip(" .") or "Untitled"


def unclear_ratio(segs):
    total = sum(e - s for s, e, _ in segs)
    return sum(e - s for s, e, t in segs if not t) / total if total else 0


def eta_seconds(audio_sec, speed):
    return audio_sec / speed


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
    _selftest_engine()
    print("selftest ok")


def _selftest_engine():
    import http.server, tempfile, threading, numpy as np
    assert pick_threads(16, None) == 8 and pick_threads(4, None) == 2
    assert pick_threads(20, 6) == 6 and pick_threads(1, None) == 2
    tried = []
    def attempt(addr):
        tried.append(addr)
        if addr != "good":
            raise TimeoutError("handshake timed out")
        return "conn"
    assert _first_working(["bad", "good", "unused"], attempt) == "conn" and tried == ["bad", "good"]
    try:
        _first_working(["bad1", "bad2"], attempt); raise AssertionError("no error")
    except TimeoutError:
        pass
    assert len(safe_name("x" * 300)) == 80
    assert unclear_ratio([(0, 10, "a"), (10, 20, "")]) == 0.5 and unclear_ratio([]) == 0
    assert eta_seconds(600, 4.0) == 150
    long = merge_segments([(0, 40 * SR)])  # VAD can overshoot its 15 s cap; Whisper drops audio past 30 s
    assert all(e - s <= 15 * SR for s, e, _ in long) and long[0][0] == 0 and long[-1][1] == 40 * SR
    assert merge_segments([(0, SR), (2 * SR, 3 * SR)]) == [[0, 3 * SR, [(0, SR), (2 * SR, 3 * SR)]]]
    assert len(merge_segments([(0, SR), (5 * SR, 6 * SR)])) == 2  # a 4 s pause starts a new chunk
    assert merge_segments([(5, 5)]) == []
    a16 = np.array([0, 16384, -32768], dtype=np.int16)
    assert np.allclose(to_float(a16), [0, 0.5, -1])
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        app_dir, data_dir = d / "app", d / "data"
        assert find_models(app_dir, data_dir) is None
        for base in (app_dir, data_dir):
            (base / "models").mkdir(parents=True)
            for n in FILES:
                (base / "models" / n).write_bytes(b"x")
        assert find_models(app_dir, data_dir) == app_dir / "models"
        (app_dir / "models" / "tokens.txt").unlink()
        assert find_models(app_dir, data_dir) == data_dir / "models"  # an incomplete bundled copy is skipped

        (d / "in" / "sub").mkdir(parents=True)
        for f in ("a.mp3", "sub/b.m4a"):
            (d / "in" / f).write_bytes(b"")
        (d / "in" / "c.pdf").write_text("not audio")
        assert [p.name for p in expand_inputs([str(d / "in"), str(d / "in" / "a.mp3")])] == ["a.mp3", "b.m4a"]
        assert probe_duration(d / "in" / "c.pdf") is None
        import imageio_ffmpeg
        tone = d / "tone.wav"
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "sine=d=2", str(tone)], check=True)
        assert 1.9 < probe_duration(tone) < 2.1
        notes = d / "notes.txt"; notes.write_text("lecture notes\n" * 50)
        assert probe_duration(notes) is None  # ffmpeg's tty demuxer happily "plays" text files
        silent = d / "screen.mp4"
        subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-v", "error", "-f", "lavfi", "-i", "color=d=2:s=64x64", str(silent)], check=True)
        assert probe_duration(silent) is None  # video with no sound track

        try:
            resolve_out_dir(str(d / "missing"), "C", "T", "X")
            raise AssertionError("missing root must raise")
        except FileNotFoundError:
            pass
        assert resolve_out_dir(str(d), "C", "Term 4", "X").is_dir()

        t = d / "t"; t.mkdir()
        for n in ("old.txt", "new.txt", "new - notes prompt.txt"):
            (t / n).write_text("x")
        os.utime(t / "old.txt", (1, 1))
        assert [p.name for p in last_transcripts(t)] == ["new.txt", "old.txt"]

        w = d / "w"; w.mkdir()
        segs = [(0.0, 2.0, "aaj hum pricing"), (2.5, 4.0, "")]
        prompt = write_outputs(segs, w / "2026-12-02 Lecture", {"srt": True, "txt": True, "prompt_md": True, "prompt_txt": False},
                               "Notes please [PASTE YOUR RAW CLASS TRANSCRIPT HERE]")
        assert sorted(p.name for p in w.iterdir()) == ["2026-12-02 Lecture - notes prompt.md", "2026-12-02 Lecture.srt", "2026-12-02 Lecture.txt"]
        assert "aaj hum pricing" in (w / "2026-12-02 Lecture - notes prompt.md").read_text(encoding="utf-8")
        assert prompt.startswith("Notes please aaj hum pricing")
        assert write_outputs(segs, w / "x", {"srt": False, "txt": True, "prompt_md": False, "prompt_txt": False}, None) is None

        payload, ranges, mode = os.urandom(3 << 20), [], {}
        class H(http.server.BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_GET(self):
                r = self.headers.get("Range")
                start = int(r.split("=")[1].rstrip("-")) if r else 0
                if r:
                    ranges.append(r)
                if start >= len(payload):
                    self.send_response(416); self.send_header("Content-Length", "0"); self.end_headers()
                    return
                body = payload[start:]
                self.send_response(206 if r else 200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                if mode.pop("cut", False):  # server hangs up half way, without an error
                    self.wfile.write(body[:len(body) // 2])
                    return
                self.wfile.write(body)
        srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        dst = d / "m.bin"
        dst.with_suffix(".part").write_bytes(payload[:1 << 20])
        _download(f"http://127.0.0.1:{srv.server_port}/m.bin", dst, hashlib.sha256(payload).hexdigest(), lambda m: None)
        assert dst.read_bytes() == payload and ranges == ["bytes=1048576-"]
        url, digest = f"http://127.0.0.1:{srv.server_port}/m.bin", hashlib.sha256(payload).hexdigest()
        mode["cut"] = True; ranges.clear()
        _download(url, d / "m2.bin", digest, lambda m: None, backoff=0)
        assert (d / "m2.bin").read_bytes() == payload and len(ranges) == 1  # resumed, partial file kept
        (d / "m3.part").write_bytes(payload)  # app closed during the checksum: .part is already complete
        _download(url, d / "m3.bin", digest, lambda m: None, backoff=0)
        assert (d / "m3.bin").read_bytes() == payload
        srv.shutdown()

        # a save that fails after a 20-min transcription must land somewhere, not be thrown away
        fb = d / "fallback"
        prompt, where = save_outputs(segs, d / "unplugged" / "2026-12-02 Lecture", {"txt": True}, None, fb)
        assert where == fb and (fb / "2026-12-02 Lecture.txt").read_text(encoding="utf-8").startswith("aaj hum pricing")
        assert len(str(fit_name(Path("C:/" + "x" * 200), "y" * 80))) <= 230


# ---------- models ----------
def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def app_dir():
    """Folder a portable build ships its extras in (exe folder, or .app/Contents/Resources)."""
    if not getattr(sys, "frozen", False):
        return Path(__file__).resolve().parent
    exe_dir = Path(sys.executable).parent  # Mac: Backbencher.app/Contents/MacOS
    return exe_dir.parent / "Resources" if sys.platform == "darwin" else exe_dir


def find_models(app_dir, data_dir):
    for d in (Path(app_dir) / "models", Path(data_dir) / "models"):
        if all((d / n).is_file() for n in FILES):
            return d
    return None


class Cancelled(Exception):
    pass


def _first_working(addrs, attempt):
    """attempt(addr) for each address in turn; the first that succeeds wins, else the last error is raised."""
    err = None
    for a in addrs:
        try:
            return attempt(a)
        except OSError as ex:
            err = ex
    raise err or OSError("no addresses")


class _AnyAddressHTTPS(http.client.HTTPSConnection):
    """Try every address of the host: one GitHub download node stalls the TLS handshake on some networks,
    and plain urllib only moves on when the TCP connect fails, not the handshake."""
    def connect(self):
        if self._tunnel_host:  # behind a proxy: keep the standard path
            return super().connect()
        def attempt(info):
            fam, typ, proto, _, addr = info
            s = socket.socket(fam, typ, proto)
            s.settimeout(15)
            try:
                s.connect(addr)
                tls = self._context.wrap_socket(s, server_hostname=self.host)
            except OSError:
                s.close()
                raise
            tls.settimeout(self.timeout)
            return tls
        self.sock = _first_working(socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM), attempt)


class _AnyAddressHandler(urllib.request.HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_AnyAddressHTTPS, req, context=ssl.create_default_context())


_opener = urllib.request.build_opener(_AnyAddressHandler)


def _download(url, dst, digest, status, cancel=None, backoff=2, what="speech model"):
    """Download to dst.part, resuming a partial file; verify sha256; 3 retries with backoff."""
    tmp = dst.with_suffix(".part")
    for attempt in range(4):
        try:
            have = tmp.stat().st_size if tmp.exists() else 0
            req = urllib.request.Request(url, headers={"Range": f"bytes={have}-"} if have else {})
            try:
                r = _opener.open(req, timeout=30)
            except urllib.error.HTTPError as ex:
                if ex.code == 416 and have:  # .part already complete (app closed during the checksum)
                    break
                raise
            with r:
                if have and r.status != 206:  # server ignored Range: start over
                    have = 0
                total = have + int(r.headers.get("Content-Length", 0))
                done, t0 = have, time.time()
                with open(tmp, "ab" if have else "wb") as f:
                    while b := r.read(1 << 20):
                        if cancel is not None and cancel.is_set():
                            raise Cancelled()
                        f.write(b); done += len(b)
                        speed = (done - have) / max(time.time() - t0, 1e-3) / 1e6
                        status(f"Downloading {what}: {done >> 20} / {total >> 20} MB ({speed:.1f} MB/s)")
                if done < total:  # server hung up early without an error: retry and resume
                    raise ConnectionError("short read")
            break
        except urllib.error.HTTPError as ex:
            if attempt == 3:
                raise RuntimeError(f"Couldn't download the {what} (the server answered {ex.code}). Try again later.") from ex
            time.sleep(backoff * 2 ** attempt)
        except OSError as ex:
            if getattr(ex, "errno", None) == 28:  # ENOSPC
                raise RuntimeError(f"Not enough disk space for the {what}. Free up 2 GB and try again.") from ex
            if attempt == 3:
                raise RuntimeError(f"No internet connection. Connect once to download the {what}.") from ex
            time.sleep(backoff * 2 ** attempt)
    status("Checking the download...")
    if sha256(tmp) != digest:
        tmp.unlink()
        raise RuntimeError("Download was corrupted. Try again.")
    tmp.replace(dst)


def ensure_models(status, cancel=None):
    found = find_models(app_dir(), DATA)
    if found:
        return found
    MODELS.mkdir(parents=True, exist_ok=True)
    for name, (url, digest) in FILES.items():
        if not (MODELS / name).is_file():
            _download(url, MODELS / name, digest, status, cancel)
    return MODELS


# ---------- inputs and outputs ----------
AUDIO_EXTS = {".aac", ".m4a", ".mp3", ".wav", ".ogg", ".opus", ".flac", ".wma", ".amr", ".3gp", ".mp4", ".mkv", ".webm", ".mov"}


def expand_inputs(paths):
    out = []
    for p in map(Path, paths):
        found = sorted(f for f in p.rglob("*") if f.suffix.lower() in AUDIO_EXTS) if p.is_dir() else [p]
        out += [f for f in found if f not in out]
    return out


def _ffmpeg(args, **kw):
    import imageio_ffmpeg
    return subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(), "-hide_banner", "-protocol_whitelist", "file", *args],
                          capture_output=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), **kw)


def probe_duration(path):
    """Seconds of audio, or None if ffmpeg finds no sound track (text files, silent screen recordings)."""
    err = _ffmpeg(["-i", str(path)]).stderr.decode(errors="ignore")
    m = re.search(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)", err)
    if not m or not re.search(r"Stream #\S+.*: Audio:", err):
        return None
    return int(m[1]) * 3600 + int(m[2]) * 60 + float(m[3])


def resolve_out_dir(root, cohort, term, course):
    if not Path(root).is_dir():
        raise FileNotFoundError("Transcripts folder not found. Pick it again in settings.")
    d = Path(root) / safe_name(cohort) / safe_name(term) / safe_name(course)
    d.mkdir(parents=True, exist_ok=True)
    return d


def write_outputs(segs, base, opts, prompt_text):
    """Write the ticked files next to `base` (a path without extension). Returns the notes prompt, or None."""
    base = Path(base)
    txt = build_txt(segs)
    if opts.get("srt"):
        base.with_name(base.name + ".srt").write_text(build_srt(segs), encoding="utf-8")
    if opts.get("txt"):
        base.with_name(base.name + ".txt").write_text(txt, encoding="utf-8")
    if prompt_text is None:
        return None
    full = build_prompt(prompt_text, txt)
    for key, ext in (("prompt_md", ".md"), ("prompt_txt", ".txt")):
        if opts.get(key):
            base.with_name(f"{base.name} - notes prompt{ext}").write_text(full, encoding="utf-8")
    return full


def fit_name(out_dir, name, limit=240):
    """out_dir/name, with name shortened so the longest file we write stays under Windows' 260-char limit."""
    room = limit - len(str(out_dir)) - 1 - len(" - notes prompt.md")
    return Path(out_dir) / (name[:max(20, room)].rstrip(" .") or "Untitled")


def save_outputs(segs, base, opts, prompt_text, fallback):
    """write_outputs, falling back to `fallback` (e.g. USB drive unplugged mid-queue). Returns (prompt, folder used)."""
    try:
        return write_outputs(segs, base, opts, prompt_text), Path(base).parent
    except OSError as ex:
        print(f"Saving to {Path(base).parent} failed ({ex}); saving to {fallback}", file=sys.stderr)
        Path(fallback).mkdir(parents=True, exist_ok=True)
        return write_outputs(segs, Path(fallback) / Path(base).name, opts, prompt_text), Path(fallback)


def last_transcripts(out_root, limit=15):
    files = [p for p in Path(out_root).rglob("*.txt") if not p.name.endswith(" - notes prompt.txt")]
    return sorted(files, key=lambda p: p.stat().st_mtime, reverse=True)[:limit]


def redirect_stderr(log_path):
    """Send C++ (sherpa) warnings and Python tracebacks to a log file instead of a console."""
    log_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(log_path, "a", encoding="utf-8", buffering=1)
    os.dup2(f.fileno(), 2)
    sys.stderr = f


# ---------- transcription ----------
def pick_threads(logical, perf_cores):
    return max(2, min(8, perf_cores or logical // 2))


def _perf_cores():
    if sys.platform != "darwin":
        return None
    try:  # Apple Silicon: performance cores only, efficiency cores slow the int8 matmuls down
        return int(subprocess.run(["sysctl", "-n", "hw.perflevel0.physicalcpu"], capture_output=True, text=True).stdout)
    except ValueError:
        return None


def merge_segments(segs, max_len=15 * SR, gap=1.5 * SR):
    """Split speech longer than max_len (the VAD overshoots its cap and Whisper drops audio past 30 s),
    then glue neighbours into <= max_len chunks: Whisper does better with context than with fragments."""
    pieces = []
    for s, e in segs:
        if e <= s:
            continue
        n = -(-(e - s) // max_len)  # ceil
        step = -(-(e - s) // n)
        pieces += [(p, min(p + step, e)) for p in range(s, e, step)]
    chunks = []
    for s, e in pieces:
        if chunks and e - chunks[-1][0] <= max_len and s - chunks[-1][1] < gap:
            chunks[-1][1] = e; chunks[-1][2].append((s, e))
        else:
            chunks.append([s, e, [(s, e)]])
    return chunks


def to_float(a16):
    import numpy as np
    return a16.astype(np.float32) / 32768


def load_audio(path):
    import numpy as np
    # int16 in RAM: ~115 MB per hour of audio, converted to float32 per chunk
    p = _ffmpeg(["-v", "error", "-i", str(path), "-ac", "1", "-ar", str(SR), "-f", "s16le", "-"])
    if p.returncode != 0 or not p.stdout:
        raise RuntimeError("Couldn't read this file. It may be incomplete; try re-exporting it from your recorder app.")
    return np.frombuffer(p.stdout, dtype=np.int16)


class Transcriber:
    def __init__(self, models=None):
        import sherpa_onnx as so
        self.so = so
        self.models = Path(models or ensure_models(lambda m: None))
        m = str(self.models) + os.sep
        self.rec = so.OfflineRecognizer.from_whisper(
            encoder=m + "encoder.int8.onnx", decoder=m + "decoder.int8.onnx", tokens=m + "tokens.txt",
            language="en",  # the Hinglish model writes Hindi in Latin script under the "en" token
            task="transcribe", num_threads=pick_threads(os.cpu_count() or 4, _perf_cores()))

    def speech_chunks(self, a):
        c = self.so.VadModelConfig()
        c.silero_vad.model = str(self.models / "silero_vad.onnx")
        c.silero_vad.min_silence_duration = 0.3
        c.silero_vad.max_speech_duration = 15
        c.sample_rate = SR
        vad = self.so.VoiceActivityDetector(c, buffer_size_in_seconds=60)
        segs = []
        def pull():
            while not vad.empty():
                segs.append((vad.front.start, vad.front.start + len(vad.front.samples))); vad.pop()
        for i in range(0, len(a), SR * 30):  # convert 30 s at a time, feed the VAD its 512-sample windows
            block = to_float(a[i:i + SR * 30])
            for j in range(0, len(block), 512):
                vad.accept_waveform(block[j:j + 512]); pull()
        vad.flush(); pull()
        return merge_segments(segs)

    def decode(self, a, s, e):
        st = self.rec.create_stream()
        st.accept_waveform(SR, to_float(a[max(0, s):min(len(a), e)]))
        self.rec.decode_stream(st)
        t = st.result.text.strip()
        return "" if t.lower() in ("", "nan") else dedupe_loops(t)  # the model emits "nan" for unclear audio

    def run(self, path, progress, cancel=None, on_text=None):
        a = load_audio(path)
        chunks = self.speech_chunks(a)
        out, t0 = [], time.time()
        for i, (s, e, parts) in enumerate(chunks):
            if cancel is not None and cancel.is_set():
                raise Cancelled()
            t = self.decode(a, s, e)
            if not t and len(parts) > 1:  # the "nan" answer depends on where the cut falls: retry smaller cuts
                t = " ".join(filter(None, (self.decode(a, ps, pe) for ps, pe in parts)))
            if not t:
                t = self.decode(a, s - SR, e + SR)
            out.append((s / SR, e / SR, t))
            if t and on_text:
                on_text(t)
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
