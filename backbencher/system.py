"""OS integration: keep-awake, battery, disk space, notifications, opening files."""
import contextlib, os, shutil, subprocess, sys
from pathlib import Path

WIN, MAC = sys.platform == "win32", sys.platform == "darwin"


@contextlib.contextmanager
def keep_awake():
    """Stop the laptop sleeping mid-job (a 20-min transcription dies otherwise)."""
    if WIN:
        import ctypes
        ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001
        ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED)
        try:
            yield
        finally:
            ctypes.windll.kernel32.SetThreadExecutionState(ES_CONTINUOUS)
    elif MAC:
        p = subprocess.Popen(["caffeinate", "-i", "-w", str(os.getpid())])
        try:
            yield
        finally:
            p.terminate()
    else:
        yield


def on_battery():
    if WIN:
        import ctypes
        class SPS(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_byte), ("BatteryFlag", ctypes.c_byte),
                        ("BatteryLifePercent", ctypes.c_byte), ("SystemStatusFlag", ctypes.c_byte),
                        ("BatteryLifeTime", ctypes.c_ulong), ("BatteryFullLifeTime", ctypes.c_ulong)]
        s = SPS()
        if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
            return None
        return s.ACLineStatus == 0
    if MAC:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout
        return "Battery Power" in out
    return None


def free_disk_mb(path):
    return int(shutil.disk_usage(path).free // (1 << 20))


def notify(title, body, root=None):
    if MAC:
        q = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
        subprocess.run(["osascript", "-e", f'display notification "{q(body)}" with title "{q(title)}"'])
    elif WIN and root is not None:
        import ctypes
        class FLASHWINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("hwnd", ctypes.c_void_p), ("dwFlags", ctypes.c_uint),
                        ("uCount", ctypes.c_uint), ("dwTimeout", ctypes.c_uint)]
        hwnd = ctypes.windll.user32.GetParent(root.winfo_id())
        FLASHW_ALL, FLASHW_TIMERNOFG = 0x3, 0xC  # flash until the window is brought to the front
        fi = FLASHWINFO(ctypes.sizeof(FLASHWINFO), hwnd, FLASHW_ALL | FLASHW_TIMERNOFG, 0, 0)
        ctypes.windll.user32.FlashWindowEx(ctypes.byref(fi))
    if root is not None:
        root.bell()


def open_path(p, reveal=False):
    p = Path(p)
    if WIN:
        if reveal:
            subprocess.run(["explorer", f"/select,{p}"])
        else:
            os.startfile(p)
    elif MAC:
        subprocess.run(["open", "-R", str(p)] if reveal else ["open", str(p)])
    else:
        subprocess.run(["xdg-open", str(p.parent if reveal else p)])


def selftest():
    assert isinstance(free_disk_mb(Path.home()), int)
    assert on_battery() in (True, False, None)
    with keep_awake():
        pass
