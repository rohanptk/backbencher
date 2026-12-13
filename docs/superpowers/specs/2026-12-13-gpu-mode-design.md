# GPU mode design

Agreed with the user on 2026-12-13. Plan: docs/superpowers/plans/2026-12-13-gpu-mode.md

## Design (agreed)

**Why:** the user's laptop has an RTX 5070 Laptop GPU; classmates have gaming laptops. CPU transcription runs ~1x
real time here. The current Apex model is already the newest Hinglish model, so the gain is speed, not a new model.

- CPU stays the default. GPU files are downloaded only after the user agrees.
- **First-launch popup** (once; only when a supported discrete GPU is found), no jargon:
  ```
  Faster transcription is available
  Your laptop has an NVIDIA GeForce RTX 5070 Laptop GPU. GPU mode transcribes a
  90-minute class in about X min instead of Y min.
  It's a one-time 1.3 GB download. Best when plugged into your main charger.
              [ Turn on GPU mode ]     [ Not now ]
  ```
- **Settings, one row:** `Speed:  GPU mode [switch]  ·  uses 1.3 GB  ·  [Remove download]`. Switching on downloads if
  needed (progress in the row). Remove deletes the pack and its model and switches back to CPU.
- **Auto-pick:** NVIDIA card → CUDA pack (if Task 1.2 keeps it), other discrete GPU (AMD Radeon, Intel Arc) → Vulkan pack.
  Integrated-only (Intel UHD/Iris, AMD Radeon "Graphics" iGPU) → no offer, no row (little gain).
- **Power line** (only when GPU mode is on, Windows): on battery → "On battery: GPU mode drains it fast. Plug in the main
  charger."; plugged in but draining → "This charger can't keep up with GPU mode. Expect slower runs or a draining
  battery."; charging/full on AC → nothing. (User's laptop: battery, 280 W main charger, 65-100 W travel charger.)
- **Fallback:** any GPU start or decode failure → log it, finish the batch on CPU, show "GPU mode didn't work this time,
  used CPU." in the pre-run line. GPU mode stays on (next run retries).
- **Stats:** download/disk sizes from the pack table; speed measured per engine (`cfg["speed"]` CPU,
  `cfg["gpu_speed"]` GPU), seeded for the popup with Task 1.2's measured speedup.
- Non-goals: Mac GPU (Mac CPU path is already fast; needs its own build), Linux, user-visible Vulkan/CUDA choice,
  deleting the CPU model (required; "Download again" already exists), managing Ollama models.
- Anti-goals: anything a non-technical user has to configure; GPU mode ever losing a transcript (fallback, not failure).


## Phase 1 results (2026-12-14, RTX 5070 Laptop, 280 W charger, 10-min clip of the Dec 2 lecture)

| Engine | Time for 10 min | Speed | Words (after `dedupe_loops`) |
|---|---|---|---|
| CPU (current app, sherpa-onnx int8 Apex) | ~158 s | 3.8x real time | 933 |
| Vulkan pack (whisper-cli, turbo q5_0, fallback on) | 53-67 s | ~10x | 1,436 (fallback off) |
| CUDA 12.4 (ggml-org b5907), fallback on | 64-105 s (first run slower) | ~7x | - |
| Vulkan, temperature fallback off (`-nf`) | 12.2 s | ~49x | 1,436 |
| CUDA, fallback off | 12.1 s | ~50x | 1,061 |

- Both ran on the RTX 5070: Vulkan picked it as device 0 on its own (Intel UHD was device 1), so no device override is needed.
  CUDA 12.4 runs on the RTX 50 series (compute capability 12.0).
- 80% of the GPU time with fallback on is whisper's temperature-fallback resampling (71 fallbacks); GPU compute was ~4 s.
  The app sends temperature 0 and no fallback; loops are cut by `dedupe_loops` instead.
- The CPU path keeps less of the lecture: the GPU transcripts recover whole sentences the CPU run dropped. Some loops survive
  `dedupe_loops` in whisper-cli's 30 s windows; Phase 2 measures this again through the app's VAD chunks.
- **Decision: drop the CUDA pack.** It is no faster than Vulkan (rule: keep only if ≥1.3x), is 701 MB vs 26 MB, and
  needs NVIDIA. Every supported GPU, NVIDIA included, gets the Vulkan pack: 26 MB + 548 MB model ≈ 600 MB.
- Vulkan pack: `https://github.com/rohanptk/backbencher/releases/download/gpu-pack-1/whisper-vulkan-win-x64.zip`,
  27,649,286 bytes, sha256 `dff501f89846c62b6f4f1922d7c57d38e06aef39d88148e09d2d10eb824cc05c`.
- Provisional `SPEEDUP["vulkan"] = 10` (conservative; whisper-cli measured ~13x with fallback off); Phase 2 re-measures
  through the app path and replaces it.

## Power checks (2026-12-14, RTX 5070 Laptop, GPU run of the 10-min clip, battery held at 80% by the charge limit)

| Power source | Idle reading | Under GPU load | GPU speed |
|---|---|---|---|
| 280 W main charger | `ac` | `ac` | 19.8x real time |
| 65-100 W travel charger | `ac` | `draining` after ~26 s (79% to 78%) | 14.6x |
| Battery | `battery` | `battery`, ~80 W draw (78% to 77% in 45 s) | 13.8x |

- At idle the travel charger looks exactly like the main one, so the pre-run line can't catch it. During a GPU run the app
  re-reads the power state every 10 s and shows the travel-charger line once the battery starts draining.
- Windows reported Charging=1 and Discharging=1 together on the travel charger, with a positive Rate; the Discharging flag
  matched the real drop in charge, so `power_state()` keys on it alone.
