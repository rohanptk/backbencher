# Backbencher

Offline Hinglish lecture transcriber, for everyone who was not taking notes.

Drop in a class recording and get the transcript as text, with timestamps, plus a notes prompt ready to paste into Claude or Gemini. It all runs on your own laptop, so nothing is uploaded. Hindi comes out in Roman letters ("aaj hum pricing discuss karenge") and English stays English.

## Get it
Download the zip for your laptop and unzip it anywhere. Nothing is installed.

| Your laptop | Zip |
|---|---|
| Windows 10 or 11 | `Backbencher-Windows.zip` |
| Mac with M1/M2/M3/M4 | `Backbencher-mac-AppleSilicon.zip` |
| Older Intel Mac | `Backbencher-mac-Intel.zip` |

Each zip also comes as an **-offline** version (about 650 MB) with the speech model inside. Use that one if your internet is slow. The normal zip downloads the model (1 GB) once, on first run.

**Windows:** right-click the zip and choose **Extract All** first. Running it from inside the zip doesn't work. Then open the folder and double-click `Backbencher.exe`. If Windows shows "Windows protected your PC", click **More info**, then **Run anyway**. This appears because the app isn't signed with a paid certificate.

**Mac:** double-click the zip to unzip it and move `Backbencher.app` to Applications, then double-click it. macOS will say it "could not verify" the app, because the app isn't signed by a paid Apple developer account. Click **Done**, open **System Settings**, go to **Privacy & Security**, scroll down and click **Open Anyway**, then **Open**. You only do this once. On macOS 14 or older, right-click the app and choose **Open** instead. If macOS ever says the app "is damaged", open Terminal and run:
```
xattr -dr com.apple.quarantine /Applications/Backbencher.app
```

## Use it
1. **First run:** enter your cohort and pick a Transcripts folder. If the model isn't included, download it.
2. **Each class:** pick or type the term and course, then drop the recording onto the window. You can also click Browse, or drop a whole folder.
3. Click **Transcribe**. Keep the laptop plugged in with the lid open. A 75-minute class takes about 15 to 20 minutes on a normal laptop, and you can watch the text appear as it goes.
4. When it's done, the notes prompt is already copied. Click **Open Claude** or **Open Gemini** and paste. The **Recent** tab keeps your last 15 transcripts a click away.

Files are saved as `Transcripts/<Cohort>/<Term>/<Course>/<date> <title>`:
- `.srt`: transcript with timestamps
- `.txt`: transcript in paragraphs
- `- notes prompt.md`: your notes prompt with the transcript inside, ready to upload
- `- notes.md`: finished notes, if **Write notes** is ticked

Parts the model can't make out, such as crosstalk or a far-away voice with no mic, show as `[inaudible]` in the `.srt` and are skipped in the `.txt`.

**Notes without leaving the app (optional):** tick **Write notes** in the Save options, or click **Make notes** on any finished or Recent transcript. The notes follow your chosen notes prompt, including the Open Items to Verify checklist and a Glossary.
Install [Ollama](https://ollama.com), then run `ollama pull qwen3:8b` once (5 GB). It needs 16 GB of RAM and takes about 15 to 25 minutes for a 90-minute class. Long classes are written in 15-minute parts, then joined, so less gets summarised away. Treat these as a first draft: where the audio is unclear, a small local model can miss or misread things. For the most careful notes, paste the notes prompt into Claude or Gemini instead.

**GPU mode (Windows, optional):** laptops and desktops with an NVIDIA, AMD Radeon or Intel Arc graphics card can transcribe on the graphics card. The app offers it once when it finds one, or switch it on in Settings, under Speed. It's a one-time download of about 575 MB. On an RTX 5070 laptop a 90-minute class took about 4 minutes instead of 20 ([benchmark](docs/benchmarks/2026-12-14-gpu-vs-cpu.html)). It's fastest on the main charger: on battery, or on a charger too weak for the load, the app says so. If the graphics card fails mid-class, the app finishes on the CPU, so the transcript is never lost. **Remove download** in Settings frees the space.

**Your own prompts:** Settings, then **Open prompts folder**, and drop in a `.txt`. If it contains `[PASTE YOUR RAW CLASS TRANSCRIPT HERE]`, the transcript goes there. Otherwise it's added at the end.

**Something went wrong?** Settings, then **Open log**. Send that file to whoever shared the app with you.

Settings, the downloaded model and the log are stored in `%APPDATA%\Backbencher` (Windows) or `~/Library/Application Support/Backbencher` (Mac).

## For developers
```
uv run -m backbencher                  # the app
uv run -m backbencher --selftest       # tests
uv run -m backbencher --transcribe lecture.m4a --out out/   # headless
uv run -m backbencher --notes lecture.txt --model qwen3:8b  # notes for a transcript
uv run -m backbencher --transcribe class.m4a --gpu         # transcribe on the graphics card (Windows)
powershell scripts/build_windows.ps1   # portable Windows zips
```
Mac builds and both zips come from `.github/workflows/release.yml`. Run it from the Actions tab, or push a `v*` tag.

Model: [Oriserve Whisper-Hindi2Hinglish-Apex](https://huggingface.co/Oriserve/Whisper-Hindi2Hinglish-Apex) (Apache 2.0), as a [sherpa-onnx int8 export](https://huggingface.co/daxpatel235/sherpa-onnx-whisper-hindi2hinglish-apex-int8), with [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx).
