import argparse, os, sys, time
from pathlib import Path


def main(argv=None):
    ap = argparse.ArgumentParser(prog="backbencher")
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--transcribe", metavar="FILE")
    ap.add_argument("--out", metavar="DIR")
    ap.add_argument("--log-out", metavar="PATH", help="write output here (a windowed build has no console)")
    ap.add_argument("--ui-smoke", action="store_true", help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if args.log_out:
        sys.stdout = sys.stderr = open(args.log_out, "w", encoding="utf-8", buffering=1)
    elif sys.stdout is None:  # windowed build started without --log-out
        sys.stdout = sys.stderr = open(os.devnull, "w")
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
    if args.ui_smoke:
        app.smoke()
        print("ui ok")
        return 0
    app.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
