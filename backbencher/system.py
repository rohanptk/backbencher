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


def _power_throttling(control=None):
    """Read, or with control=0/1 set, this process's EXECUTION_SPEED power throttling (Windows' efficiency mode).
    Returns (ControlMask, StateMask): (0, 0) is Windows' own choice, (1, 0) opted out."""
    import ctypes, ctypes.wintypes as w
    class PPT(ctypes.Structure):  # PROCESS_POWER_THROTTLING_STATE
        _fields_ = [("Version", w.ULONG), ("ControlMask", w.ULONG), ("StateMask", w.ULONG)]
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = w.HANDLE  # a 64-bit pseudo-handle: without this ctypes truncates it
    k.GetProcessInformation.argtypes = k.SetProcessInformation.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]
    s = PPT(1, control or 0, 0)
    if control is not None:
        k.SetProcessInformation(k.GetCurrentProcess(), 4, ctypes.byref(s), ctypes.sizeof(s))  # ProcessPowerThrottling
    s = PPT(1, 0, 0)
    k.GetProcessInformation(k.GetCurrentProcess(), 4, ctypes.byref(s), ctypes.sizeof(s))
    return s.ControlMask, s.StateMask


def _throttle_state():
    return _power_throttling()


@contextlib.contextmanager
def full_speed():
    """Opt out of efficiency mode for a job: Windows 11 moves a background window's threads onto the
    efficiency cores and a transcription runs ~6x slower. Idle again, Windows decides as usual."""
    if not WIN:
        yield
        return
    _power_throttling(1)
    try:
        yield
    finally:
        _power_throttling(0)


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


def _classify(ac, discharging):
    if ac is None:
        return None
    if not ac:
        return "battery"
    return "draining" if discharging else "ac"  # draining: a charger too weak for the load (e.g. a 65 W travel brick)


def power_state():
    """"battery", "draining" (plugged in but the battery still empties), "ac", or None (no battery / unknown)."""
    if WIN:
        import ctypes
        class SBS(ctypes.Structure):  # SYSTEM_BATTERY_STATE
            _fields_ = [("AcOnLine", ctypes.c_ubyte), ("BatteryPresent", ctypes.c_ubyte), ("Charging", ctypes.c_ubyte),
                        ("Discharging", ctypes.c_ubyte), ("Spare1", ctypes.c_ubyte * 3), ("Tag", ctypes.c_ubyte),
                        ("MaxCapacity", ctypes.c_ulong), ("RemainingCapacity", ctypes.c_ulong), ("Rate", ctypes.c_long),
                        ("EstimatedTime", ctypes.c_ulong), ("DefaultAlert1", ctypes.c_ulong), ("DefaultAlert2", ctypes.c_ulong)]
        s = SBS()
        if ctypes.windll.powrprof.CallNtPowerInformation(5, None, 0, ctypes.byref(s), ctypes.sizeof(s)) != 0 or not s.BatteryPresent:
            return None
        return _classify(bool(s.AcOnLine), bool(s.Discharging))
    if MAC:
        out = subprocess.run(["pmset", "-g", "batt"], capture_output=True, text=True).stdout
        if "InternalBattery" not in out:
            return None
        return _classify("AC Power" in out, "discharging" in out)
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
    assert _classify(ac=False, discharging=True) == "battery"
    assert _classify(ac=True, discharging=True) == "draining"
    assert _classify(ac=True, discharging=False) == "ac"
    assert _classify(ac=None, discharging=None) is None
    assert power_state() in ("battery", "draining", "ac", None)
    if WIN:  # Windows' efficiency mode made a background transcription 6x slower (6.5x vs 1.1x real time)
        assert _throttle_state() == (0, 0)  # Windows decides while idle
        with full_speed():
            assert _throttle_state() == (1, 0)  # opted out of efficiency mode during a job
        assert _throttle_state() == (0, 0)
    with keep_awake():
        pass
