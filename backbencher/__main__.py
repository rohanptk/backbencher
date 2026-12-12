import argparse, sys, time
from pathlib import Path


def main(argv=None):
    ap = argparse.ArgumentParser(prog="backbencher")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--transcribe", metavar="FILE")
    ap.add_argument("--out", metavar="DIR")
    args = ap.parse_args(argv)
    if args.selftest:
        from . import engine, system
        system.selftest()
        engine.selftest()
        return 0
    if args.transcribe:
        from . import engine
        out = Path(args.out or ".")
        out.mkdir(parents=True, exist_ok=True)
        engine.ensure_models(lambda m: None)
        t = time.time()
        segs = engine.Transcriber().run(args.transcribe, lambda f, m: None)
        dt = time.time() - t
        base = out / Path(args.transcribe).stem
        base.with_suffix(".srt").write_text(engine.build_srt(segs), encoding="utf-8")
        txt = engine.build_txt(segs)
        base.with_suffix(".txt").write_text(txt, encoding="utf-8")
        audio = segs[-1][1] if segs else 0
        print(f"done {audio / max(dt, 1e-6):.1f}x realtime, {len(txt.split())} words")
        return 0
    from . import app  # lazy: headless modes must work without Tk
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
