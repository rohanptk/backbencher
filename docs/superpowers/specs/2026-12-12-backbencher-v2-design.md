# Backbencher v2: polished UI, real Windows/Mac apps, hardening

## Context
Backbencher v1 (repo `rohanptk/backbencher`, private) works. A 78.6-min lecture took 17.9 min on CPU with sherpa-onnx + Oriserve Apex int8. Problems:
- The UI is bare Tkinter.
- Classmates need uv launchers and a terminal.
- The console shows scary sherpa warnings ("decode stopped at the token limit").
- Nothing has been checked on a Mac.

The user wants efficient, debugged Windows and Mac versions with a richer, intuitive UI.

Decided:
- **CustomTkinter** UI, not a web view or Tauri.
- **Real app downloads** built by GitHub Actions: Windows .exe and Mac .app for Apple Silicon and Intel.

Unchanged from v1:
- Model: Apex int8, CPU only. GPU gave no gain with int8 and swift was garbled, so no model picker.
- Folder layout: `<root>/<Cohort>/<Term>/<Course>/<date> <name>`.
- Notes prompt files.
- Settings in `%APPDATA%/Backbencher` or `~/Library/Application Support/Backbencher`.

## Code layout (split the single file now that the UI grows)
- `backbencher/engine.py`: everything non-UI from `transcribe.py`, moved as-is: `srt_time`, `dedupe_loops`, `safe_name`, `build_srt`, `build_txt`, `build_prompt`, `ensure_models`, `load_audio`, `Transcriber`, settings load/save, `selftest`.
- `backbencher/app.py`: the CustomTkinter UI.
- `backbencher/__main__.py`: entry point with three modes: no args opens the UI, `--selftest`, and `--transcribe FILE --out DIR` (headless, for CI smoke tests and debugging).
- `pyproject.toml`: replaces the inline script deps. Deps: sherpa-onnx, numpy, imageio-ffmpeg, customtkinter, tkinterdnd2.
- Delete `transcribe.py` and the `.bat`/`.command` launchers. The README gets a dev section using `uv run -m backbencher`.

## Look and feel (frontend-design pass)
**Subject:** a notebook for the student who wasn't writing. **Audience:** MBA students, half of them on basic laptops, using it once or twice a day after class. **Main job:** recording in, notes-ready text out, with no thinking required.

Tokens (CustomTkinter theme JSON, `backbencher/theme.json`). The palette comes from exam-sheet paper and ballpoint ink, not a generic dark dashboard:

| Token | Light | Dark | Use |
|---|---|---|---|
| paper | `#F6F8FB` (ruled-sheet white, faint blue) | `#17202B` (night desk) | window background |
| ink | `#1E3A8A` (ballpoint blue) | `#9DB4F0` | primary buttons, links, active breadcrumb |
| text | `#1F2430` | `#E6EAF2` | body |
| margin-red | `#C8414B` (the red margin line of a ruled page) | `#E0707A` | the one vertical rule on the left of the queue, errors |
| highlighter | `#F4D35E` | `#E8C547` | only progress fills and the live-preview highlight |
| rule | `#D5DEEA` | `#2A3644` | ruled lines between queue rows |

- **Type:** the native UI font, Segoe UI Variable on Windows and SF Pro (`.AppleSystemUIFont`) on Mac. Bundling fonts into Tk across both OSes is unreliable, and a native face reads as a real app. Scale: 20 for the screen title, 14 for row titles, 12 for body, 11 for meta. Sentence case everywhere, no all-caps labels.
- **Layout:** left-aligned single column, the way a page reads top to bottom. Queue rows sit on ruled lines with a red margin rule, like lines in a notebook. Rounded corners only on buttons and the drop zone, square rows.
- **One bold element: live ink preview.** While a file transcribes, the latest 3 lines of text appear under its row as they're decoded, with the newest line highlighter-marked. It reassures that something is happening during a 20-min job, and shows early whether the audio is usable. Nothing else animates.
- **Copy:** plain verbs, and each action keeps its name. "Transcribe 2 recordings" becomes "Transcribing…" then "Transcribed". "Copy notes prompt" gives the toast "Notes prompt copied". Errors say what happened and what to do, e.g. "Couldn't read this file. It may be incomplete; try re-exporting it from your recorder app."
- **Review against defaults:** checked against the generic-AI looks (cream/terracotta, near-black + neon, SaaS card grid, all-caps eyebrows). The paper/ink/margin-red/highlighter system comes from the subject, so it stays.

## User flow

**Before transcription**
1. **First launch:** a welcome screen in the main window, with three steps on one page since it really is a sequence:
   - (1) cohort name;
   - (2) Transcripts folder, defaulting to `Documents/Backbencher`;
   - (3) speech model: shows "Ready (included)" if the portable folder bundles it, otherwise a "Download (1 GB)" button with MB/s and a resume after drops. Steps 1–2 can be filled in while it downloads.
2. **Every launch:**
   - The breadcrumb `PGP-2026 > Term 4 > Scaling New Ventures` is prefilled with the last used values. Editable comboboxes remember new entries, and the course list is sorted by most recently used.
3. **Add recordings:**
   - The empty queue is a large drop zone reading "Drop class recordings here", with a Browse button.
   - Each file is checked right away with ffprobe from the imageio-ffmpeg binary, showing its duration. A file that can't be read is flagged now, not 20 minutes later.
   - Each row shows an editable title (from the filename, e.g. "marketing lecture on pricing") and the date (file date, editable), which together form the output name.
4. **Pre-flight line above the button:** "2 recordings, 2 h 21 min of audio, about 32 min on this laptop".
   - The speed comes from this laptop's last job and is stored in settings, with 4x as the default.
   - Warnings appear inline when relevant: "On battery: plug in, this takes a while" (Windows `GetSystemPowerStatus`, Mac `pmset -g batt`), and "Low disk space" if under 500 MB free.
5. **Options** in a collapsible "Save" strip, collapsed after the first run so the main screen stays simple: SRT, TXT, Notes prompt .md/.txt, Copy notes prompt when done, prompt choice.

**During transcription**
- The active row shows a highlighter-yellow progress fill, "~7 min left" and the live ink preview. Queued rows show "Waiting".
- The window title shows overall progress ("38% · Backbencher"), so it's visible when minimised.
- The laptop is kept awake. Closing the window asks "Stop transcribing? Finished recordings are kept."
- Cancel on a row stops after the current chunk and writes nothing partial.

**After transcription**
- A system notification says "Transcribed: Scaling New Ventures, Dec 2".
- The row becomes a result line:
  - "8,705 words, 16% unclear".
  - If more than 30% is unclear, it adds: "Lots of unclear audio. Sitting closer or asking the professor to use the mic helps."
  - Actions: **Copy notes prompt**, **Open transcript**, **Show in folder**.
- A "Next step" bar appears once: "Notes prompt copied. Paste it into Claude or Gemini", with **Open Claude** and **Open Gemini** buttons that open the sites in the browser.
- A **Recent** tab lists the last 15 transcripts, found by scanning the Transcripts folder (no database). Each has the same three actions, so last week's lecture is two clicks away.

## Skills used during the build
- **superpowers:writing-plans:** turn this approved plan into the task-by-task implementation plan (the brainstorming gate requires it).
- **superpowers:test-driven-development:** for the engine changes with logic: int16 slicing, thread clamp, model lookup order, download resume, unclear-ratio, ETA estimate. Tests go in `--selftest` (no pytest dependency).
- **superpowers:subagent-driven-development:** the CI/PyInstaller packaging and the UI are independent once `engine.py` is split out, so they can run as separate tasks.
- **frontend-design:** already applied above. It's used again to critique screenshots of the real window on Windows.
- **superpowers:verification-before-completion** before claiming done, and **/code-review** on the branch, then **superpowers:finishing-a-development-branch**. Work happens on a `v2` branch, not `main`.
- Not used: unslop (aimed at React/HTML/CSS, not Tk), git worktrees (a single branch is enough), dataviz.

## Main window (CustomTkinter, follows system light/dark)
```
+-- Backbencher -------------------------- [ New | Recent ]  [gear] -+
| PGP-2026  >  [Term 4        v]  >  [Scaling New Ventures      v]  |
|  |                                                                 |
|  | marketing lecture on pricing   Dec 2   78 min      [x] |
|  | [##########-------] 62%   ~7 min left                           |
|  |   ...so winter mein you will expect different fruits, apple...  |
|  |   >> Ab yah fruit card winter aa gaya.                          |   <- live ink preview
|  |-----------------------------------------------------------------|
|  | recording 52                            Dec 1   65 min  Waiting |
|  |-----------------------------------------------------------------|
|  | recording 51            Couldn't read this file. Re-export it.  |
|  |                                                                 |
|  |   Drop more recordings here, or [ Browse ]                      |
|  ^ red margin rule                                                 |
| > Save options (SRT, TXT, notes prompt .md, copy when done)        |
| 2 recordings, 2 h 23 min of audio, about 32 min.  On battery: plug in. |
|                                      [ Transcribe 2 recordings ]  |
+-------------------------------------------------------------------+
```
- **Drag and drop:** via `tkinterdnd2` (CTk window mixed with `TkinterDnD.DnDWrapper`), plus a Browse button.
- **Queue:** one failure doesn't stop the queue. A failed row's Details button shows the error.
- **Gear dialog:**
  - change cohort or output folder;
  - model status and re-download;
  - Open prompts folder, so students can add their own;
  - Open log;
  - an "About / speed" line, e.g. "this laptop: ~4x real time".
- **Prompts folder:** prompts are seeded on first run into `<settings dir>/prompts` from the bundled copies, so students can edit them without touching the app.
- **On finish:**
  - **Mac:** `osascript -e 'display notification ...'`.
  - **Windows:** the taskbar button flashes (`FlashWindowEx` via ctypes) and the bell sounds. A real toast would need an extra dependency, so it's left out.

## Efficiency and robustness fixes
1. **Warnings out of the console:** at startup, redirect fd 2 to `<settings dir>/backbencher.log` (`os.dup2`). sherpa's C++ warnings and Python tracebacks go there, and Gear > Open log shows it.
2. **Token limit: keep sherpa's default of 6 tokens/s.** Tested on the 10-min clip, 6 and 10 tokens/s gave 965 vs 966 words, so nothing real is truncated. The warnings are just noise, and fix 1 hides them.
3. **Memory:** decode with ffmpeg to `s16le` int16 (115 MB/h instead of 230 MB/h) and convert slices to float32 on demand. That keeps 3-hour recordings within an 8 GB laptop.
4. **Threads:** use physical cores, not logical. On x86 that's `cpu_count//2` clamped to 2–8. On Apple Silicon it's the `sysctl hw.perflevel0.physicalcpu` performance cores, so it avoids the slow efficiency cores. The v1 test showed 4 to 14 threads gave only +15%.
5. **Keep awake while transcribing:** Windows `SetThreadExecutionState` via ctypes, Mac `caffeinate -i -w <pid>`. Without this a 20-min job dies when the laptop sleeps.
6. **Model download:** retry and resume with an HTTP Range on `.part`, keep the sha256 check, and show a clear offline error.
7. **Startup crash safety:** catch any exception in the UI, show a dialog with the log path, and write it to the log.
8. **Cancel:** a flag checked between chunks. A cancelled file writes nothing partial.

## Packaging (GitHub Actions, `.github/workflows/release.yml`)
- Triggers on a pushed tag `v*`, plus manual dispatch.
- Matrix: `windows-latest`, `macos-14` (arm64), `macos-15-intel` (x86_64; confirm the runner label at build time).
- Each job:
  - `uv sync`, then PyInstaller one-dir windowed build from `backbencher.spec`, collecting sherpa_onnx dynamic libs, customtkinter and tkinterdnd2 data, the imageio-ffmpeg binary and `prompts/`;
  - then `--selftest` and a headless `--transcribe` smoke test on an Oriserve sample clip from its HF repo, which asserts non-empty Hinglish text;
  - zip and attach to a GitHub Release.
- Outputs: `Backbencher-Windows.zip` (folder with `Backbencher.exe`; one-dir starts faster and trips antivirus less than one-file), `Backbencher-mac-AppleSilicon.zip` and `Backbencher-mac-Intel.zip` (`Backbencher.app`).
- The model is not bundled in the release zips: it downloads on first run, which keeps the download about 80 MB.

## Portable folders (zip it up and send it to a classmate)
The PyInstaller one-dir output already works as a portable folder: unzip and double-click, with no install.
- **Model lookup order:** `models/` next to the executable first (inside `Backbencher.app/Contents/Resources/models` on Mac), then the user settings dir. If neither exists, download.
  - That makes the same build work both as a "lite" zip (downloads on first run) and an "offline" zip (model included, nothing needed from the internet).
  - A `--portable` flag or a `portable.txt` marker isn't needed: the folder's contents decide.
- **Settings stay per user** in `%APPDATA%` or `~/Library/Application Support`, even in portable mode. Writing inside a `.app` breaks its signature check, and a classmate's cohort shouldn't travel inside your zip.
- **Per OS:**
  - **Windows:** `scripts/build_windows.ps1` builds locally on your machine (`uv run pyinstaller backbencher.spec`). It produces `dist/Backbencher/`, then two zips: `Backbencher-Windows.zip` (lite) and `Backbencher-Windows-offline.zip` (copies the 4 model files from your settings dir into `dist/Backbencher/models/`, about 1.1 GB).
  - **Mac:** it can't be built on Windows. A zip made on Windows also strips the Mac executable bits. The CI matrix produces `Backbencher-mac-AppleSilicon.zip` and `Backbencher-mac-Intel.zip` with `ditto -c -k --keepParent` on macOS, plus `-offline` variants, as downloadable workflow artifacts. That means a private repo works: you download the artifacts from the Actions tab and send them on.
- The README covers "unzip anywhere, then double-click", the Windows SmartScreen step and the Mac right-click Open step. On Mac, if it says the app is damaged, run `xattr -dr com.apple.quarantine Backbencher.app`.
- Unsigned: the README explains the Windows SmartScreen "More info, then Run anyway" step and the Mac "right-click, then Open" step.
- **Needs the user's go-ahead:** classmates can only download from public Releases if the repo (or a separate public releases repo) is public. I'll ask before changing visibility. Until then, the portable zips from workflow artifacts cover sharing.

## Skipped on purpose
GPU path, model picker, live or phone transcription, speaker labels, LLM API notes, code signing (paid certs), auto-update.

## Verification
1. `uv run -m backbencher --selftest` passes. It adds asserts for int16 slicing, thread-count clamping and settings round-trip.
2. Headless `--transcribe` on the full 78.6-min lecture: speed is at least as good as v1's 4.4x, with no console warnings and the log file filled.
3. Manual UI pass on Windows:
   - fresh settings show the welcome screen, and the model download can be interrupted and resumes;
   - drop 2 files and cancel one;
   - a corrupt file fails alone;
   - outputs land in the right folder, Copy prompt pastes into Claude, and dark/light follow the system;
   - the laptop doesn't sleep during a job.
4. CI: all 3 matrix jobs pass selftest and the smoke transcription. Download the Windows zip and run it on this machine.
5. Portable: unzip `Backbencher-Windows-offline.zip` into a new folder, rename `%APPDATA%\Backbencher\models` temporarily, and turn off Wi-Fi. A transcription must work using the bundled `models/`. Rename it back afterwards.
6. Mac: the CI smoke test proves the frozen app transcribes on both architectures. A real click-through needs a classmate's Mac, so I'll ask the user to have one person try the release.
