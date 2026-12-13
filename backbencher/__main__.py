import argparse, os, sys, time
from pathlib import Path


def main(argv=None):
    ap = argparse.ArgumentParser(prog="backbencher")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--transcribe", metavar="FILE")
    ap.add_argument("--out", metavar="DIR")
    ap.add_argument("--gpu", action="store_true", help="with --transcribe: use GPU mode (downloads it first if needed)")
    ap.add_argument("--notes", metavar="TRANSCRIPT.txt", help="write detailed notes next to a transcript")
    ap.add_argument("--model", help="Ollama notes model (default: qwen3:8b)")
    ap.add_argument("--prompt", metavar="FILE", help="notes prompt (default: the bundled Claude.txt)")
    ap.add_argument("--log-out", metavar="PATH", help="write output here (a windowed build has no console)")
    ap.add_argument("--ui-smoke", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.log_out:
        sys.stdout = sys.stderr = open(args.log_out, "w", encoding="utf-8", buffering=1)
    elif sys.stdout is None:  # windowed build started without --log-out
        sys.stdout = sys.stderr = open(os.devnull, "w")
    if args.selftest:
        from . import engine, gpu, notes, system
        system.selftest()
        engine.selftest()
        notes.selftest()
        gpu.selftest()
        return 0
    if args.notes:
        from . import engine, notes
        src = Path(args.notes)
        mine = engine.DATA / "prompts" / "Claude.txt"  # the user's edited copy beats the bundled one
        prompt = Path(args.prompt or (mine if mine.exists() else engine.PROMPTS / "Claude.txt")).read_text(encoding="utf-8")
        t = time.time()
        text = notes.make_notes(src.read_text(encoding="utf-8"), prompt, args.model, status=lambda m, f: print(f"{f:4.0%}  {m}", flush=True))
        out = notes.save_notes(src.with_suffix(""), text)
        print(f"done in {(time.time() - t) / 60:.1f} min, {len(text.split())} words: {out}")
        return 0
    if args.transcribe:
        from . import engine
        out = Path(args.out or ".")
        out.mkdir(parents=True, exist_ok=True)
        models = engine.ensure_models(lambda m: None)
        if args.gpu:
            from . import gpu
            pack = (gpu.pick_pack(gpu.detect_gpus()) or ("vulkan", None))[0]
            if not gpu.installed(pack):
                gpu.install(pack, lambda m: print(m, end="\r", flush=True))
            tr = gpu.GpuTranscriber(models, pack)
        else:
            tr = engine.Transcriber(models)
        from . import system
        t = time.time()
        try:
            with system.full_speed():
                segs = tr.run(args.transcribe, lambda f, m: None)
        finally:
            if args.gpu:
                tr.close()
        dt = time.time() - t
        base = out / Path(args.transcribe).stem
        base.with_suffix(".srt").write_text(engine.build_srt(segs), encoding="utf-8")
        txt = engine.build_txt(segs)
        base.with_suffix(".txt").write_text(txt, encoding="utf-8")
        audio = segs[-1][1] if segs else 0
        print(f"done {audio / max(dt, 1e-6):.1f}x realtime, {len(txt.split())} words")
        return 0
    from . import app  # lazy: headless modes must work without Tk
    if args.ui_smoke:
        app.smoke()
        print("ui ok")
        return 0
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
