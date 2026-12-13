"""GPU mode (Windows): whisper.cpp's whisper-server with Vulkan, downloaded only when the user turns it on.
The CPU VAD cuts the recording at silences into ~2-min requests; the server's own VAD and context do the rest."""
import http.client, io, json, os, re, shutil, socket, subprocess, sys, time, urllib.error, urllib.request, uuid, wave, zipfile

from . import engine as E

ROOT = E.DATA / "gpu"
# Built by .github/workflows/gpu-pack.yml from whisper.cpp v1.9.6; CUDA was no faster on an RTX 5070 (Phase 1).
PACKS = {"vulkan": {"url": "https://github.com/rohanptk/backbencher/releases/download/gpu-pack-1/whisper-vulkan-win-x64.zip",
                    "sha256": "dff501f89846c62b6f4f1922d7c57d38e06aef39d88148e09d2d10eb824cc05c", "mb": 26,
                    "exe": "whisper-server.exe"}}
MODEL_NAME = "ggml-hinglish-turbo-q5_0.bin"
MODEL = {"url": "https://huggingface.co/alexthe4566/indic-whisper-ggml/resolve/main/" + MODEL_NAME,
         "sha256": "9d877151b15cec1feb9110cfbc0a3162cf377bcc0ab1935174226f461cf60f13", "mb": 548}
VAD_NAME = "ggml-silero-v5.1.2.bin"  # whisper.cpp's own VAD, so the model sees whole sentences with context
VAD = {"url": "https://huggingface.co/ggml-org/whisper-vad/resolve/main/" + VAD_NAME,
       "sha256": "29940d98d42b91fbd05ce489f3ecf7c72f0a42f027e4875919a28fb4c04ea2cf", "mb": 1}
SPAN = 120  # seconds of audio per request: 4-5x CPU speed here, progress and cancel every few seconds
SPEEDUP = {"vulkan": 3.0}  # GPU speed / CPU speed until this laptop measures its own (RTX 5070: 11.9x vs 3.8x real time)
# Dedicated cards only: Ryzen "Radeon 780M Graphics" and Core Ultra "Arc(TM) Graphics" / "Arc 140V" are integrated.
DEDICATED = [re.compile(p, re.I) for p in (r"nvidia", r"radeon\s*(\(tm\))?\s*(rx|pro)\b", r"arc\s*(\(tm\))?\s*[ab]\d")]
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_local = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # our own server: never through a system proxy


class GpuFailed(RuntimeError):
    pass


def detect_gpus():
    """Graphics card names, e.g. ["Intel(R) UHD Graphics", "NVIDIA GeForce RTX 5070 Laptop GPU"].
    None when Windows didn't answer (slow just after boot), which is not the same as "no card"."""
    if sys.platform != "win32":
        return []
    try:
        p = subprocess.run(["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_VideoController).Name"],
                           capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return [l.strip() for l in p.stdout.splitlines() if l.strip()] if p.returncode == 0 else None


def pick_pack(names):
    """(pack, card) for a dedicated GPU, NVIDIA first; None when there is only integrated graphics (too little gain)."""
    found = [n for n in names or [] if any(d.search(n) for d in DEDICATED)]
    found.sort(key=lambda n: "nvidia" not in n.lower())
    return ("vulkan", found[0]) if found else None


def _die_with_us(proc):
    """Tie proc to a Windows job that is killed when this process ends, however it ends (crash, Task Manager)."""
    import ctypes, ctypes.wintypes as w
    class LIMITS(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", w.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", w.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", w.DWORD), ("SchedulingClass", w.DWORD),
                    ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]
    k = ctypes.windll.kernel32
    k.CreateJobObjectW.restype = w.HANDLE
    job = k.CreateJobObjectW(None, None)
    info = LIMITS(LimitFlags=0x2000)  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k.SetInformationJobObject(w.HANDLE(job), 9, ctypes.byref(info), ctypes.sizeof(info))
    k.AssignProcessToJobObject(w.HANDLE(job), w.HANDLE(int(proc._handle)))
    return job  # kept open on purpose: Windows closes it, and kills the server, when the app exits


def installed(pack):
    return (ROOT / pack / "ok").is_file() and (ROOT / MODEL_NAME).is_file() and (ROOT / VAD_NAME).is_file()


def download_mb(pack):
    return ((0 if (ROOT / pack / "ok").is_file() else PACKS[pack]["mb"]) + (0 if (ROOT / MODEL_NAME).is_file() else MODEL["mb"])
            + (0 if (ROOT / VAD_NAME).is_file() else VAD["mb"]))


def install(pack, status, cancel=None):
    """Download and unpack; a half-done install is never used: unpack to <pack>.tmp, rename, write the marker last."""
    ROOT.mkdir(parents=True, exist_ok=True)
    for name, f in ((MODEL_NAME, MODEL), (VAD_NAME, VAD)):
        if not (ROOT / name).is_file():
            E._download(f["url"], ROOT / name, f["sha256"], status, cancel, what="GPU mode files")
    if (ROOT / pack / "ok").is_file():
        return
    p, z, tmp = PACKS[pack], ROOT / f"{pack}.zip", ROOT / f"{pack}.tmp"
    E._download(p["url"], z, p["sha256"], status, cancel, what="GPU mode files")
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        with zipfile.ZipFile(z) as f:
            f.extractall(tmp)
    except zipfile.BadZipFile:
        shutil.rmtree(tmp, ignore_errors=True)
        raise RuntimeError("The GPU mode download was damaged. Try again.") from None
    finally:
        z.unlink(missing_ok=True)
    shutil.rmtree(ROOT / pack, ignore_errors=True)
    tmp.rename(ROOT / pack)
    (ROOT / pack / "ok").write_text("ok")


def remove(pack):
    shutil.rmtree(ROOT / pack, ignore_errors=True)
    if not any((ROOT / p / "ok").is_file() for p in PACKS):
        (ROOT / MODEL_NAME).unlink(missing_ok=True)
        (ROOT / VAD_NAME).unlink(missing_ok=True)


def group_spans(chunks, span=SPAN):
    """Join the CPU VAD's speech chunks into requests of about `span` s, cut only at silences."""
    out = []
    for s, e, _ in chunks:
        if out and out[-1][1] - out[-1][0] < span * E.SR:
            out[-1] = (out[-1][0], e)
        else:
            out.append((s, e))
    return out


def _wav(a16):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(E.SR); w.writeframes(a16.tobytes())
    return b.getvalue()


def _multipart(fields, wav):
    k = uuid.uuid4().hex
    parts = [f'--{k}\r\nContent-Disposition: form-data; name="{n}"\r\n\r\n{v}\r\n'.encode() for n, v in fields.items()]
    parts.append(f'--{k}\r\nContent-Disposition: form-data; name="file"; filename="chunk.wav"\r\n'
                 f'Content-Type: audio/wav\r\n\r\n'.encode() + wav + f"\r\n--{k}--\r\n".encode())
    return b"".join(parts), f"multipart/form-data; boundary={k}"


class GpuTranscriber(E.Transcriber):
    def __init__(self, models, pack, url=None):
        import sherpa_onnx as so  # VAD only; skip Transcriber.__init__, which loads the 1 GB CPU recognizer
        self.so, self.models, self.proc = so, E.Path(models), None
        self.url = url or self._start(pack)

    def _start(self, pack):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]
        d = ROOT / pack
        self.proc = subprocess.Popen(
            [str(d / PACKS[pack]["exe"]), "-m", str(ROOT / MODEL_NAME), "-l", "en", "-nf", "--host", "127.0.0.1",
             "--port", str(port), "-t", str(E.pick_threads(os.cpu_count() or 4, E._perf_cores())),
             "--vad", "-vm", str(ROOT / VAD_NAME)],
            cwd=d, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
        if sys.platform == "win32":
            self.job = _die_with_us(self.proc)
        url = f"http://127.0.0.1:{port}"
        for _ in range(240):  # the server listens once the model is on the GPU; ~2 s here, allow 60 s
            if self.proc.poll() is not None:
                raise GpuFailed(f"GPU engine stopped while starting (exit {self.proc.returncode})")
            try:
                _local.open(url, timeout=2).close()
                return url
            except OSError:
                time.sleep(0.25)
        self.close()
        raise GpuFailed("GPU engine didn't start within 60 s")

    def span(self, a, s, e):
        """Transcribe samples s..e; returns [(start_sec, end_sec, text)] in the recording's time."""
        body, ctype = _multipart({"temperature": "0.0", "response_format": "verbose_json"}, _wav(a[max(0, s):min(len(a), e)]))
        req = urllib.request.Request(self.url + "/inference", data=body, headers={"Content-Type": ctype})
        try:
            with _local.open(req, timeout=120) as r:  # a 2-min span takes ~10 s: a hang falls back to CPU in 2 min
                found = json.loads(r.read()).get("segments", [])
            out = []
            for g in found:
                t = g.get("text", "").strip()
                if t.lower() not in ("", "nan", "nan."):
                    out.append((round(s / E.SR + g["start"], 3), round(s / E.SR + g["end"], 3), E.dedupe_loops(t)))
            return out
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as ex:  # dead, hung, crashed mid-answer, odd JSON
            raise GpuFailed(f"GPU engine stopped answering: {ex}") from ex

    def run(self, path, progress, cancel=None, on_text=None):
        a = E.load_audio(path)
        out, t0 = [], time.time()
        for s, e in group_spans(self.speech_chunks(a)):
            if cancel is not None and cancel.is_set():
                raise E.Cancelled()
            segs = self.span(a, s, e)
            out += segs
            if on_text:
                for seg in segs:
                    on_text(seg[2])
            frac = e / len(a)
            el = time.time() - t0
            progress(frac, f"{E.Path(path).name}: {frac:.0%}, about {el / max(frac, 1e-3) * (1 - frac) / 60:.0f} min left")
        return out

    def close(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()


def selftest():
    import hashlib, http.server, tempfile, threading, numpy as np
    global ROOT
    assert pick_pack(["Intel(R) UHD Graphics"]) is None
    assert pick_pack(["AMD Radeon(TM) Graphics"]) is None
    assert pick_pack(["Intel(R) UHD Graphics", "NVIDIA GeForce RTX 5070 Laptop GPU"]) == ("vulkan", "NVIDIA GeForce RTX 5070 Laptop GPU")
    assert pick_pack(["AMD Radeon RX 7600S"])[0] == "vulkan" and pick_pack(["Intel(R) Arc(TM) A770"])[0] == "vulkan"
    assert pick_pack([]) is None
    for igpu in ("AMD Radeon 780M Graphics", "AMD Radeon(TM) 890M Graphics", "AMD Radeon 610M",
                 "Intel(R) Arc(TM) Graphics", "Intel(R) Arc(TM) 140V GPU"):  # integrated in Ryzen / Core Ultra chips
        assert pick_pack([igpu]) is None, igpu
    assert pick_pack(["Intel(R) Arc(TM) Graphics", "NVIDIA GeForce RTX 4060 Laptop GPU"])[1] == "NVIDIA GeForce RTX 4060 Laptop GPU"
    assert pick_pack(["AMD Radeon Pro W7600"])[0] == "vulkan" and pick_pack(["Intel(R) Arc(TM) B580 Graphics"])[0] == "vulkan"

    replies = {}
    class H(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a): pass
        def do_GET(self):
            body = replies.get(self.path, b"")
            self.send_response(200 if body else 404); self.end_headers(); self.wfile.write(body)
        def do_POST(self):
            n = int(self.headers["Content-Length"]); data = self.rfile.read(n)
            replies["last_post"] = data
            code, body = replies["/inference"]
            if body == "cut":  # promise 100 bytes, send 5, hang up
                self.send_response(200); self.send_header("Content-Length", "100"); self.end_headers()
                self.wfile.write(b'{"seg'); self.close_connection = True
                return
            self.send_response(code); self.end_headers(); self.wfile.write(body)
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"

    saved = ROOT, dict(PACKS["vulkan"]), dict(MODEL), dict(VAD)
    with tempfile.TemporaryDirectory() as d:
        ROOT = E.Path(d) / "gpu"
        zb = io.BytesIO()
        with zipfile.ZipFile(zb, "w") as z:
            z.writestr("whisper-server.exe", "x"); z.writestr("LICENSE", "MIT")
        replies["/pack.zip"], replies["/model.bin"], replies["/bad.zip"] = zb.getvalue(), b"model", b"not a zip"
        h = lambda b: hashlib.sha256(b).hexdigest()
        PACKS["vulkan"].update(url=base + "/pack.zip", sha256=h(zb.getvalue()))
        MODEL.update(url=base + "/model.bin", sha256=h(b"model"))
        VAD.update(url=base + "/vad.bin", sha256=h(b"vad")); replies["/vad.bin"] = b"vad"
        try:
            assert not installed("vulkan") and download_mb("vulkan") == 26 + 548 + 1
            PACKS["vulkan"].update(url=base + "/bad.zip", sha256=h(b"not a zip"))
            try:
                install("vulkan", lambda m: None); raise AssertionError("bad zip installed")
            except RuntimeError as ex:
                assert "damaged" in str(ex)
            assert not installed("vulkan") and not (ROOT / "vulkan.tmp").exists() and not (ROOT / "vulkan.zip").exists()
            assert download_mb("vulkan") == 26  # the model already came down; only the pack is left
            PACKS["vulkan"].update(url=base + "/pack.zip", sha256=h(zb.getvalue()))
            install("vulkan", lambda m: None)
            assert installed("vulkan") and (ROOT / "vulkan" / "whisper-server.exe").is_file() and download_mb("vulkan") == 0
            remove("vulkan")
            assert not installed("vulkan") and not (ROOT / MODEL_NAME).exists() and not (ROOT / VAD_NAME).exists()
        finally:
            ROOT = saved[0]; PACKS["vulkan"].update(saved[1]); MODEL.update(saved[2]); VAD.update(saved[3])

    a = np.zeros(E.SR * 300, dtype=np.int16)
    tr = GpuTranscriber(E.MODELS, "vulkan", url=base)
    replies["/inference"] = (200, json.dumps({"segments": [{"start": 0.5, "end": 2.0, "text": " aaj hum pricing "},
                                                           {"start": 2.0, "end": 3.0, "text": "nan"},
                                                           {"start": 3.0, "end": 4.0, "text": "ras, ras, ras, ras, ras"}]}).encode())
    assert tr.span(a, 10 * E.SR, 20 * E.SR) == [(10.5, 12.0, "aaj hum pricing"), (13.0, 14.0, "ras")]
    assert b'name="response_format"' in replies["last_post"] and b"verbose_json" in replies["last_post"] and b"RIFF" in replies["last_post"]
    assert group_spans([(0, 50 * E.SR, []), (60 * E.SR, 130 * E.SR, []), (140 * E.SR, 150 * E.SR, [])]) == \
        [(0, 130 * E.SR), (140 * E.SR, 150 * E.SR)]  # spans close at the first silence past 2 min
    assert group_spans([]) == []
    real_env, real_opener = os.environ.get("HTTP_PROXY"), urllib.request._opener
    os.environ["HTTP_PROXY"] = "http://127.0.0.1:1"  # a system proxy must not catch calls to our own server
    urllib.request._opener = None
    try:
        assert tr.span(a, 0, E.SR) == [(0.5, 2.0, "aaj hum pricing"), (3.0, 4.0, "ras")]
    finally:
        os.environ.pop("HTTP_PROXY") if real_env is None else os.environ.__setitem__("HTTP_PROXY", real_env)
        urllib.request._opener = real_opener
    replies["/inference"] = (200, b'{"segments": [{"text": "no times"}]}')
    for answer in ((200, b'{"segments": [{"text": "no times"}]}'), (200, "cut")):  # odd JSON, a crash mid-answer
        replies["/inference"] = answer
        try:
            tr.span(a, 0, E.SR); raise AssertionError(f"no GpuFailed for {answer}")
        except GpuFailed:
            pass
    replies["/inference"] = (500, b"boom")
    for bad in (tr, GpuTranscriber(E.MODELS, "vulkan", url=base.rsplit(":", 1)[0] + ":1")):  # 500, then nothing listening
        try:
            bad.span(a, 0, E.SR); raise AssertionError("no GpuFailed")
        except GpuFailed:
            pass
    srv.shutdown(); srv.server_close()

    tr.proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=NO_WINDOW)
    tr.close()
    assert tr.proc.poll() is not None  # no orphan server after close
    if sys.platform == "win32":  # the app crashing or being ended in Task Manager must take the server with it
        import ctypes
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], creationflags=NO_WINDOW)
        job = _die_with_us(p)
        ctypes.windll.kernel32.CloseHandle(job)  # what Windows does when our process ends
        p.wait(10)
        assert p.returncode is not None
    print("gpu selftest ok")
