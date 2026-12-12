# Backbencher

Offline Hinglish lecture transcriber, for everyone who was not taking notes.

Turns class recordings into text on your own laptop. Nothing is uploaded.
Hindi is written in Roman letters ("aaj hum pricing discuss karenge"), and English stays English.

## Start it
- **Windows:** double-click `Transcribe (Windows).bat`
- **Mac:** double-click `Transcribe (Mac).command`. If macOS blocks it, right-click it, choose Open, then Open again. If it still won't run, open Terminal and run `bash ` followed by the file dragged into the window.

The first launch installs what it needs (a few minutes). The first transcription downloads the speech model once (about 1 GB). After that, everything works offline.

## Use it
1. On first run, enter your **cohort** and pick a **Transcripts folder**. You're only asked once.
2. Pick or type the **Term** and **Course**. New ones are remembered for next time.
3. **Add audio** (aac, m4a, mp3, wav, mp4 and more), tick what you want saved, then click **Transcribe**.

Files land in `Transcripts/<Cohort>/<Term>/<Course>/<date> <recording name>`:
- `.srt`: transcript with timestamps
- `.txt`: plain transcript in paragraphs
- `- notes prompt.md`: your chosen notes prompt plus the transcript. Upload it to Claude or Gemini to get notes. It can also be copied to the clipboard.

Prompts come from the `prompts` folder. Drop in your own `.txt` prompt and it shows up in the list. If a prompt contains `[PASTE YOUR RAW CLASS TRANSCRIPT HERE]`, the transcript goes there. Otherwise it is added at the end.

## How long it takes
About 4 to 5 times faster than the recording on a normal laptop CPU. A 75-minute class takes about 15 to 20 minutes. Keep the laptop plugged in.

Parts the model can't make out, such as crosstalk or a far-away voice with no mic, show as `[inaudible]` in the `.srt` and are skipped in the `.txt`.

Settings and the model are stored in `%APPDATA%\Backbencher` (Windows) or `~/Library/Application Support/Backbencher` (Mac). Delete that folder to start over.

Model: [Oriserve Whisper-Hindi2Hinglish-Apex](https://huggingface.co/Oriserve/Whisper-Hindi2Hinglish-Apex) (Apache 2.0), run with [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx).
