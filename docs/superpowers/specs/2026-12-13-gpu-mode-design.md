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

