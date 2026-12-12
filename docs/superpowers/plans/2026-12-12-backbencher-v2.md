# Backbencher v2 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the v1 single-file Tkinter transcriber into a polished CustomTkinter app, packaged as portable Windows and Mac folders, with the engine hardened.

**Architecture:**
- The `backbencher/` package has four modules: `engine.py` (pure pipeline, no UI), `system.py` (OS integration: keep-awake, battery, notify, open), `app.py` (CustomTkinter UI) and `__main__.py` (UI, `--selftest` or `--transcribe`).
- PyInstaller one-dir builds are the portable folders. GitHub Actions builds Mac (arm64 and Intel) and Windows.

**Tech Stack:** Python 3.12, sherpa-onnx 2.0.x (Apex int8, CPU), numpy, imageio-ffmpeg, customtkinter, tkinterdnd2, PyInstaller, uv, GitHub Actions.

**Spec:** `docs/superpowers/specs/2026-12-12-backbencher-v2-design.md`

## Global Constraints
- Model stays Apex int8 on CPU. No model picker, no GPU path. Token limit stays at sherpa's default (6/s).
- Output path: `<out_root>/<Cohort>/<Term>/<Course>/<YYYY-MM-DD> <title>.{srt,txt}`, plus ` - notes prompt.md`/`.txt`.
- Settings dir: `%APPDATA%/Backbencher`, `~/Library/Application Support/Backbencher`, or `~/.config/Backbencher`. Settings never go inside the app folder.
- Model lookup: `<app dir>/models` first, then `<settings dir>/models`. Download only if neither has all 4 files. Keep the v1 sha256 pins.
- Palette tokens: paper `#F6F8FB`/`#17202B`, ink `#1E3A8A`/`#9DB4F0`, text `#1F2430`/`#E6EAF2`, margin-red `#C8414B`/`#E0707A`, highlighter `#F4D35E`/`#E8C547`, rule `#D5DEEA`/`#2A3644` (light/dark).
- Type: native UI font (Segoe UI Variable / `.AppleSystemUIFont`). Sizes 20/14/12/11. Sentence case, no all-caps.
- Copy: an action keeps its name through the flow (Transcribe, Transcribing…, Transcribed). Errors say what happened and what to do.
- Tests live in `selftest()` (no pytest). `uv run -m backbencher --selftest` must print `selftest ok`.
- Never commit audio or transcripts (`.gitignore` already covers them).

## Review Focus
1. **Filenames with Hindi/emoji characters or very long names (Windows 260-char paths):** output must still be written. Fix: `safe_name` caps at 80 characters (test in Task 2).
2. **Wi-Fi drops mid model download:** the next attempt resumes from `.part` instead of restarting 1 GB (test in Task 2 with a local HTTP server).
3. **A folder or a non-audio file (PDF) dropped in:** folders expand to the audio files inside them, and a non-audio file shows "Couldn't read this file" at add time (test in Task 2, `probe_duration` on a text file returns None).
4. **Laptop sleeps or the lid closes mid-job:** keep-awake is held for the whole queue and released after (manual check in Task 4).
5. **Transcripts folder deleted or on an unplugged USB drive:** Transcribe shows "Transcripts folder not found. Pick it again in settings." instead of crashing (Task 4 manual check, Task 2 `resolve_out_dir` test).

---

### Task 1: Package split, pyproject, entry modes

**Files:**
- Create: `pyproject.toml`, `backbencher/__init__.py` (empty), `backbencher/engine.py`, `backbencher/__main__.py`
- Delete: `transcribe.py`, `Transcribe (Windows).bat`, `Transcribe (Mac).command`
- Move: `prompts/` to `backbencher/prompts/`, so PyInstaller bundles it with the package

**Interfaces:**
- Produces: `engine.py` with every v1 function unchanged (`srt_time`, `dedupe_loops`, `safe_name`, `build_srt`, `build_txt`, `build_prompt`, `sha256`, `ensure_models`, `load_audio`, `Transcriber`, `load_settings`, `save_settings`, `selftest`) and constants `DATA`, `SETTINGS`, `MODELS`, `FILES`, `SR`. `PROMPTS = Path(__file__).parent / "prompts"`.
- `__main__.py`: `main(argv: list[str]) -> int`:
  - `--selftest` calls `engine.selftest()`;
  - `--transcribe FILE --out DIR` runs headless and writes `.srt` + `.txt` into DIR, printing `done <x>x realtime, <n> words`;
  - otherwise it runs `app.run()`, imported lazily so headless mode works without Tk.

- [ ] **Step 1:** `pyproject.toml`, `name = "backbencher"`, `version = "2.0.0"`, `requires-python = ">=3.10,<3.14"`. Deps: `sherpa-onnx>=2.0,<2.1`, `numpy`, `imageio-ffmpeg`, `customtkinter>=5.2`, `tkinterdnd2>=0.4`. Dev group: `pyinstaller>=6`. `[project.scripts] backbencher = "backbencher.__main__:main"`.
- [ ] **Step 2:** move the code (`git mv transcribe.py backbencher/engine.py`, then cut out the GUI `main()`), move the prompts, delete the launchers.
- [ ] **Step 3:** Run `uv run -m backbencher --selftest`. Expected: `selftest ok`.
- [ ] **Step 4:** Run `uv run -m backbencher --transcribe <scratchpad>/spike/clip10-raw.wav --out <scratchpad>/t1`. Expected: about 4x realtime and 900+ words.
- [ ] **Step 5:** Commit `refactor: split into backbencher package with headless mode`.

### Task 2: Engine hardening (TDD)

**Files:** Modify `backbencher/engine.py`

**Interfaces (Produces):**
- `load_audio(path) -> np.ndarray[int16]`: ffmpeg `-f s16le`. `Transcriber` converts slices with `a[s:e].astype(np.float32) / 32768`.
- `pick_threads(logical: int, perf_cores: int | None) -> int`: `perf_cores` if given (Apple Silicon), else `logical // 2`, clamped to 2..8. `perf_cores` is read via `sysctl -n hw.perflevel0.physicalcpu` on darwin, else None.
- `find_models(app_dir: Path, data_dir: Path) -> Path | None`: the first dir among `app_dir/"models"` and `data_dir/"models"` holding all 4 `FILES`. `app_dir` is `Path(sys.executable).parent` when frozen (Mac: `.../Contents/Resources` via `sys._MEIPASS`), else the package dir.
- `ensure_models(status: Callable[[str], None], cancel: threading.Event | None = None) -> Path`: returns `find_models(...)` if found, else downloads into `MODELS`. Resume: if `.part` exists, send `Range: bytes=<size>-` and append when the reply is 206, else restart. 3 retries with 2/4/8 s backoff. Status strings: `"Downloading speech model: 412 / 1036 MB (5.2 MB/s)"`. A sha mismatch deletes `.part` and raises `RuntimeError("Download was corrupted. Try again.")`. Offline raises `RuntimeError("No internet connection. Connect once to download the speech model (1 GB).")`.
- `Transcriber.run(path, progress: Callable[[float, str], None], cancel: threading.Event | None = None, on_text: Callable[[str], None] | None = None) -> list[tuple[float, float, str]]`: checks `cancel` between chunks and raises `Cancelled` (a new exception class) if set. Calls `on_text(t)` for each non-empty chunk.
- `probe_duration(path) -> float | None`: runs `ffmpeg -i path` and parses `Duration: HH:MM:SS.xx` from stderr. Returns None if it's missing or `N/A`.
- `unclear_ratio(segs) -> float`: the share of segment duration whose text is empty.
- `eta_seconds(audio_sec: float, speed: float) -> float`: `audio_sec / speed`. Speed is `settings["speed"]`, default 4.0, updated after each job as `audio_sec / wall_sec`.
- `safe_name(s)`: v1 behaviour plus a cap at 80 characters.
- `resolve_out_dir(root: str, cohort: str, term: str, course: str) -> Path`: raises `FileNotFoundError` if `root` doesn't exist, else returns the joined path created with `mkdir(parents=True, exist_ok=True)`.
- `expand_inputs(paths: list[str]) -> list[Path]`: directories expand recursively to files with `AUDIO_EXTS`. Duplicates are dropped and order is kept.
- `redirect_stderr(log_path: Path) -> None`: opens the log in append mode and calls `os.dup2` onto fd 2, then sets `sys.stderr` to a line-buffered wrapper of the same file.
- `last_transcripts(out_root: Path, limit: int = 15) -> list[Path]`: `*.txt` excluding `* - notes prompt.txt`, newest mtime first.

- [ ] **Step 1: failing tests in `selftest()`**
```python
assert pick_threads(16, None) == 8 and pick_threads(4, None) == 2 and pick_threads(20, 6) == 6 and pick_threads(1, None) == 2
assert len(safe_name("x" * 300)) == 80
assert unclear_ratio([(0, 10, "a"), (10, 20, "")]) == 0.5
assert eta_seconds(600, 4.0) == 150
# with tempfile.TemporaryDirectory() as d:
#   find_models: None for empty dirs; returns app_dir/models when all 4 files exist there, even if data_dir also has them
#   expand_inputs([d]) finds a.mp3 and sub/b.m4a, skips c.pdf
#   probe_duration(d/"c.pdf" containing text) is None
#   resolve_out_dir(d/"missing", ...) raises FileNotFoundError
#   last_transcripts: excludes "x - notes prompt.txt", newest first
#   download resume: http.server on 127.0.0.1 serving a 3 MB file with Range support; pre-write first 1 MB to .part;
#     a private _download(url, dst, digest, status) completes and sha matches; server log shows one Range request
a16 = np.array([0, 16384, -32768], dtype=np.int16); assert np.allclose(a16.astype(np.float32) / 32768, [0, .5, -1])
```
- [ ] **Step 2:** Run `--selftest`. Expected: fails on the first new assert (NameError).
- [ ] **Step 3:** implement the interfaces above. Split `ensure_models` into `_download(url, dst, digest, status, cancel)`, which the test calls.
- [ ] **Step 4:** Run `--selftest` (expected `selftest ok`) and the Task 1 `--transcribe` command (expected speed within 10% of Task 1, word count within 1%).
- [ ] **Step 5:** Commit `feat(engine): int16 audio, thread pick, model lookup, resumable download, cancel`.

### Task 3: OS integration (`system.py`)

**Files:** Create `backbencher/system.py`

**Interfaces (Produces):**
- `keep_awake()`: a context manager. Windows: `SetThreadExecutionState(ES_CONTINUOUS|ES_SYSTEM_REQUIRED)` on enter, `ES_CONTINUOUS` on exit. Mac: `Popen(["caffeinate", "-i", "-w", str(os.getpid())])`, terminated on exit. Else no-op.
- `on_battery() -> bool | None`: Windows `GetSystemPowerStatus().ACLineStatus == 0`. Mac `"Battery Power" in pmset -g batt`. Else None.
- `free_disk_mb(path: Path) -> int`: `shutil.disk_usage`.
- `notify(title: str, body: str, root=None) -> None`: Mac `osascript -e 'display notification "<body>" with title "<title>"'` with quotes escaped. Windows `FlashWindowEx` on `root.winfo_id()`'s top-level HWND (`GetParent`) plus `root.bell()`.
- `open_path(p: Path, reveal: bool = False) -> None`: Windows `os.startfile`, or `explorer /select,` when revealing. Mac `open` / `open -R`.

- [ ] **Step 1:** add to selftest: `assert isinstance(free_disk_mb(Path.home()), int)`, `on_battery() in (True, False, None)`, and that `with keep_awake(): pass` runs without error.
- [ ] **Step 2:** implement. Run `--selftest`. Expected: `selftest ok`.
- [ ] **Step 3:** Commit `feat(system): keep-awake, battery, notify, open helpers`.

### Task 4: CustomTkinter UI (`app.py`, `theme.json`)

**Files:** Create `backbencher/app.py`, `backbencher/theme.json`

**Interfaces:**
- Consumes: everything from Tasks 2 and 3.
- Produces: `run() -> None`, which calls `redirect_stderr(DATA/"backbencher.log")` first, seeds `DATA/"prompts"` from the bundled `PROMPTS` when missing, and reads prompts from `DATA/"prompts"`.

Structure (one file, classes only where state lives):
- `App(ctk.CTk, TkinterDnD.DnDWrapper)`: `ctk.set_appearance_mode("system")` and `set_default_color_theme(theme.json)`. It holds `cfg` (settings dict), a `queue.Queue` for worker events and a 150 ms poll. It shows `Welcome` if `cohort` or `out_root` is missing, else `Main`.
- `Welcome(ctk.CTkFrame)`: the three numbered steps from the spec (cohort entry, folder picker defaulting to `~/Documents/Backbencher`, model status/download). The download runs in a thread with live status. "Start" is enabled once all three are done.
- `Main(ctk.CTkFrame)`:
  - header with a `CTkSegmentedButton` ("New", "Recent") and a gear;
  - breadcrumb (cohort label, term and course `CTkComboBox`, course list ordered by recent use);
  - queue area (`CTkScrollableFrame` with a 3 px margin-red left border frame);
  - collapsible save strip;
  - pre-flight label;
  - primary button.
- `Row(ctk.CTkFrame)`, per file: editable title `CTkEntry`, date `CTkEntry` (YYYY-MM-DD), duration, status, `CTkProgressBar` (`progress_color` highlighter), preview label (last 3 lines, newest line on a highlighter background), and a remove/cancel button. The states are `ready`, `bad`, `waiting`, `running`, `done`, `failed`, `cancelled`, each with exact copy:
  - bad: "Couldn't read this file. It may be incomplete; try re-exporting it from your recorder app."
  - waiting: "Waiting"
  - running: "{pct}%  ~{min} min left"
  - done: "{words:,} words, {unclear:.0%} unclear", plus a hint above 30%: "Lots of unclear audio. Sitting closer or asking the professor to use the mic helps." Buttons: Copy notes prompt, Open transcript, Show in folder.
  - failed: the first line of the error, plus a Details button that shows the full text.
- **Pre-flight line:** "{n} recordings, {h} h {m} min of audio, about {eta} min on this laptop." Append "On battery: plug in, this takes a while." when `on_battery()`. Append "Low disk space." when `free_disk_mb(out_root) < 500`.
- **Primary button:** "Transcribe {n} recording(s)", then "Transcribing…", then "Transcribed" for 3 s before it resets. Disabled when 0 files are ready.
- **Worker thread:** one per queue run, under `with keep_awake()`. For each row: `Transcriber.run(..., cancel=row.cancel, on_text=...)`, write the outputs (v1 logic moved into `write_outputs(segs, base: Path, opts: dict, prompt_text: str | None) -> str`, which returns the prompt text, in engine.py, test: writes the expected files to a temp dir), update `cfg["speed"]`, and `notify`. One failure moves to the next row.
- **Window title:** "{pct}% · Backbencher" while running.
- **Close while running:** `askyesno("Stop transcribing?", "Finished recordings are kept.")`.
- **Next step bar** after the first finished file: "Notes prompt copied. Paste it into Claude or Gemini." (or "Notes prompt saved…" when auto-copy is off), with Open Claude (`https://claude.ai/new`) and Open Gemini (`https://gemini.google.com/app`) via `webbrowser.open`.
- **Recent view:** `last_transcripts(out_root)`, each line showing the title, relative folder and the same 3 actions.
- **Gear (`CTkToplevel`):** cohort entry, output folder picker, model status plus Re-download, Open prompts folder, Open log, and "This laptop: ~{speed:.1f}x real time".
- **Startup crash safety:** `run()` wraps app construction and `mainloop` in try/except, logs the traceback and shows `messagebox.showerror("Backbencher couldn't start", f"Details are in {log}")`.

- [ ] **Step 1:** add a `write_outputs` test to selftest (tmp dir, `opts={"srt":1,"txt":1,"prompt_md":1,"prompt_txt":0}`). Expect 3 files and the md containing the transcript. Run it and see it fail.
- [ ] **Step 2:** move `write_outputs` into engine.py. Run `--selftest`. Expected: `selftest ok`.
- [ ] **Step 3:** build `theme.json` from the token table, then `app.py`.
- [ ] **Step 4: manual run** `uv run -m backbencher`, with `%APPDATA%\Backbencher\settings.json` renamed so first-run is tested:
  - The Welcome screen appears, and the model shows Ready because it's already in the settings dir.
  - Drop the lecture plus a `.txt` file: the txt row shows the bad state at once.
  - Transcribe the 10-min clip: the preview updates and the title shows %. Cancel a second queued file: it is marked cancelled and has no output files.
  - Outputs are in the right folder. Copy notes prompt pastes. The Recent tab lists the file.
  - Rename the out_root folder and click Transcribe: you get the "not found" message.
  - Switch Windows to dark mode: the theme follows.
  - Run `powercfg /requests` during a job: it lists python under SYSTEM.
- [ ] **Step 5:** screenshot both modes. Critique them with frontend-design (one bold element, quiet everything else) and fix what stands out.
- [ ] **Step 6:** Commit `feat(ui): CustomTkinter app with welcome, queue, live preview, recent`.

### Task 5: Packaging, portable folders, CI

**Files:** Create `backbencher.spec`, `scripts/build_windows.ps1`, `.github/workflows/release.yml`. Modify `README.md`.

**Interfaces:**
- Consumes: `backbencher/__main__.py:main` and the `--selftest` and `--transcribe` modes.
- Spec file: one-dir, `console=False`, name `Backbencher`. `collect_all("sherpa_onnx")`, `collect_data_files("customtkinter")`, `collect_all("tkinterdnd2")`, and `collect_data_files("imageio_ffmpeg", include_py_files=False)` plus its binaries. Datas: `backbencher/prompts` and `backbencher/theme.json`. Mac: a `BUNDLE(..., name="Backbencher.app", bundle_identifier="in.backbencher.app")`.
- In frozen windowed mode, `--selftest` and `--transcribe` must still print: when frozen, they write to a file given by `--log-out PATH` (CI reads it), since a windowed exe has no stdout on Windows.

- [ ] **Step 1:** `scripts/build_windows.ps1`:
  - `uv sync --group dev`, then `uv run pyinstaller backbencher.spec --noconfirm`;
  - run `dist\Backbencher\Backbencher.exe --selftest --log-out st.txt` and require `selftest ok` in st.txt;
  - zip `dist\Backbencher` to `Backbencher-Windows.zip`;
  - copy the model files from `find_models` into `dist\Backbencher\models` and zip `Backbencher-Windows-offline.zip`.
- [ ] **Step 2:** run the script locally. Expected: both zips, and a selftest pass from the frozen exe.
- [ ] **Step 3:** `release.yml`: `workflow_dispatch` plus a `v*` tag.
  - Matrix: `windows-latest`, `macos-14`, `macos-15-intel` (if that label fails, try `macos-13`).
  - Steps:
    - `astral-sh/setup-uv`, then build;
    - selftest;
    - a smoke test that downloads `https://huggingface.co/Oriserve/Whisper-Hindi2Hinglish-Apex/resolve/main/audios/common_voice_hi_41666099.mp3` and runs `--transcribe` on it, asserting the txt is non-empty;
    - zip (Mac: `ditto -c -k --keepParent dist/Backbencher.app`);
    - an offline variant with `models/` copied into the Mac app's Resources or next to the exe;
    - `actions/upload-artifact` for all zips, plus `softprops/action-gh-release` on tags.
- [ ] **Step 4:** push the branch and run the workflow with `gh workflow run release.yml --ref v2`, then `gh run watch`. Expected: 3 green jobs and 6 artifacts.
- [ ] **Step 5:** README rewrite for classmates:
  - download the zip for your laptop, unzip anywhere, double-click;
  - the SmartScreen "More info, then Run anyway" step;
  - Mac right-click Open, and `xattr -dr com.apple.quarantine Backbencher.app` if it says the app is damaged;
  - the offline zip vs the normal zip;
  - a short dev section (`uv run -m backbencher`).
- [ ] **Step 6:** Commit `build: PyInstaller portable builds and CI for Windows and Mac`.

### Task 6: Final verification

- [ ] **Step 1:** `Backbencher.exe --transcribe` on the full 78.6-min lecture from the offline zip, with `%APPDATA%\Backbencher\models` renamed and Wi-Fi off. Expected: about 4.4x or better, 8,000+ words, warnings only in the log. Rename the folder back.
- [ ] **Step 2:** run `/code-review` on the branch and fix the confirmed findings.
- [ ] **Step 3:** superpowers:verification-before-completion, then superpowers:finishing-a-development-branch (merge `v2` into `main` and push, as the user chooses).
