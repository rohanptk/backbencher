# PyInstaller: one-dir windowed build = the portable folder.  uv run pyinstaller backbencher.spec --noconfirm
import sys
from PyInstaller.utils.hooks import collect_all, collect_data_files

datas, binaries, hidden = [], [], []
for pkg in ("sherpa_onnx", "tkinterdnd2", "imageio_ffmpeg"):
    d, b, h = collect_all(pkg)
    datas += d; binaries += b; hidden += h
datas += collect_data_files("customtkinter")
datas += [("backbencher/prompts", "backbencher/prompts"), ("backbencher/theme.json", "backbencher"),
          ("THIRD-PARTY-NOTICES.txt", "."), ("LICENSE", ".")]

a = Analysis(["scripts/launch.py"], pathex=["."], datas=datas, binaries=binaries,
             hiddenimports=hidden + ["backbencher.app", "backbencher.engine", "backbencher.system", "backbencher.gpu", "backbencher.notes"])
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="Backbencher", console=False, upx=False)
coll = COLLECT(exe, a.binaries, a.datas, name="Backbencher", upx=False)
if sys.platform == "darwin":
    app = BUNDLE(coll, name="Backbencher.app", bundle_identifier="in.backbencher.app",
                 info_plist={"NSHighResolutionCapable": True, "CFBundleShortVersionString": "1.3.0"})
