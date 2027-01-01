"""Finding, starting and configuring SteamVR on Windows, so the person never edits a file."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

WIN = sys.platform == "win32"
SETTINGS = {
    "steamvr": {"requireHmd": False, "forcedDriver": "null", "activateMultipleDrivers": True,
                "enableHomeApp": False},
    # A tiny fake display, so a laptop without a gaming GPU has almost nothing to draw.
    "driver_null": {"enable": True, "windowWidth": 640, "windowHeight": 360,
                    "renderWidth": 640, "renderHeight": 360, "displayFrequency": 60.0},
}
# The name used by the first version of this app, kept so its backup still works.
BACKUP = "steamvr.before-vive-to-quest.json"


def _registry(path, name):
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except (ImportError, OSError):
        return None


def _run(*args):
    return subprocess.run(args, capture_output=True, text=True, errors="replace",
                          creationflags=0x08000000 if WIN else 0).stdout  # no console flash


def settings_file():
    """SteamVR's own settings file, or None before SteamVR has been opened once."""
    base = Path(os.environ.get("LOCALAPPDATA", "")) if WIN else Path.home() / ".config"
    try:
        reg = json.loads((base / "openvr" / "openvrpaths.vrpath").read_text("utf-8-sig"))
        return Path(reg["config"][0]) / "steamvr.vrsettings"
    except (OSError, ValueError, KeyError, IndexError, TypeError):
        return None


def running():
    """Is vrserver.exe running? Asks Windows directly: starting `tasklist` every few seconds is slow."""
    if not WIN:
        return False
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("size", wintypes.DWORD), ("usage", wintypes.DWORD), ("pid", wintypes.DWORD),
                    ("heap", ctypes.c_size_t), ("module", wintypes.DWORD), ("threads", wintypes.DWORD),
                    ("parent", wintypes.DWORD), ("priority", wintypes.LONG), ("flags", wintypes.DWORD),
                    ("name", wintypes.WCHAR * 260)]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    for f in (k.Process32FirstW, k.Process32NextW):
        f.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    snap = k.CreateToolhelp32Snapshot(2, 0)
    if snap in (None, wintypes.HANDLE(-1).value):
        return False
    try:
        e = Entry(size=ctypes.sizeof(Entry))
        more = k.Process32FirstW(snap, ctypes.byref(e))
        while more:
            if e.name.lower() == "vrserver.exe":
                return True
            more = k.Process32NextW(snap, ctypes.byref(e))
        return False
    finally:
        k.CloseHandle(snap)


DRIVER = Path(__file__).resolve().parent.parent / "driver" / "pucklink"
DLL = Path("bin") / "win64" / "driver_pucklink.dll"


def _paths_file():
    base = Path(os.environ.get("LOCALAPPDATA", "")) if WIN else Path.home() / ".config"
    return base / "openvr" / "openvrpaths.vrpath"


def _ours(path):
    return Path(path).name.lower() == "pucklink"


def driver_status():
    """Is PuckLink's own SteamVR driver installed, and is it this version's?"""
    try:
        listed = [Path(p) for p in json.loads(_paths_file().read_text("utf-8-sig")).get("external_drivers") or []
                  if _ours(p)]
        installed = bool(listed) and (listed[0] / DLL).exists()
        return {"installed": installed,
                "current": installed and (listed[0] / DLL).read_bytes() == (DRIVER / DLL).read_bytes()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {"installed": False, "current": False}


def set_driver(on, home):
    """Installs or removes the driver. SteamVR keeps a list of extra driver folders, which is all this edits."""
    if running():
        raise ValueError("Close SteamVR first.")
    paths = _paths_file()
    target = Path(home) / "driver" / "pucklink"
    try:
        data = json.loads(paths.read_text("utf-8-sig"))
        others = [p for p in data.get("external_drivers") or [] if not _ours(p)]
        if on:
            if target.exists():
                shutil.rmtree(target)
            shutil.copytree(DRIVER, target, copy_function=lambda a, b: Path(b).write_bytes(Path(a).read_bytes()))
            # SteamVR blocks a driver after a crash, and would keep this one blocked after a reinstall.
            settings = settings_file()
            saved = read(settings)
            if saved.get("driver_pucklink", {}).pop("blocked_by_safe_mode", None) is not None:
                _save(settings, saved)
        data["external_drivers"] = others + ([str(target)] if on else [])
        _save(paths, data)
        if not on and target.exists():
            shutil.rmtree(target)
    except FileNotFoundError:
        raise ValueError("Open SteamVR once and close it again, then try this.")
    except (ValueError, AttributeError, TypeError):
        raise ValueError("SteamVR's list of drivers is damaged. Open and close SteamVR, then try again.")
    except OSError as e:
        raise ValueError(f"Windows wouldn't let PuckLink do that: {e}")


def _save(path, data):
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, indent=3), "utf-8")
    os.replace(temp, path)


def read(path):
    return json.loads(path.read_text("utf-8-sig")) if path and path.exists() else {}


def configured(path):
    try:
        data = read(path)
        return all(data.get("steamvr", {}).get(k) == v
                   for k, v in SETTINGS["steamvr"].items() if k != "enableHomeApp") \
            and data.get("driver_null", {}).get("enable") is True
    except (OSError, ValueError, AttributeError):
        return False


def status():
    path = settings_file()
    return {
        "steam": bool(_registry(r"Software\Valve\Steam", "SteamPath")),
        "steamvr": bool(path) or _registry(r"Software\Valve\Steam\Apps\250820", "Installed") == 1,
        "opened": bool(path), "running": running(), "configured": configured(path),
        "can_undo": bool(path and path.with_name(BACKUP).exists()), "driver": driver_status(),
    }


def configure(undo=False, path=None):
    """Turn no-headset mode on or off. Raises ValueError with a message for the person."""
    if running():
        raise ValueError("Close SteamVR first. It overwrites its settings when it exits.")
    path = path or settings_file()
    if not path:
        raise ValueError("Open SteamVR once and close it again, so it creates its settings.")
    backup = path.with_name(BACKUP)
    try:
        data = read(path)
        if undo:
            if not backup.exists():
                raise ValueError("There is nothing to undo.")
            old = read(backup)
            for section, keys in SETTINGS.items():
                for k in keys:
                    if k in old.get(section, {}):
                        data.setdefault(section, {})[k] = old[section][k]
                    else:
                        data.get(section, {}).pop(k, None)
                if not data.get(section) and section not in old:
                    data.pop(section, None)
        else:
            if not backup.exists():
                backup.write_text(json.dumps(data, indent=3), "utf-8")
            for section, keys in SETTINGS.items():
                data.setdefault(section, {}).update(keys)
        _save(path, data)
        if undo:
            backup.unlink()
    except json.JSONDecodeError:
        raise ValueError("SteamVR's settings file is damaged. Open and close SteamVR, then try again.")
    except OSError as e:
        raise ValueError(f"Windows wouldn't let PuckLink change SteamVR's settings: {e}")


def act(name, home=None):
    links = {"get_steam": "https://store.steampowered.com/about/",
             "install": "steam://install/250820", "start": "steam://rungameid/250820"}
    if name in links:
        if not WIN:
            raise ValueError("This button only works on Windows.")
        try:
            os.startfile(links[name])
        except OSError:
            raise ValueError("Windows couldn't open Steam. Is it installed?")
    elif name == "close":
        # Without /F this asks SteamVR to close, the same as clicking its X.
        _run("taskkill", "/IM", "vrmonitor.exe")
    elif name in ("configure", "undo"):
        configure(undo=name == "undo")
    elif name in ("driver_on", "driver_off"):
        set_driver(name == "driver_on", home)
    else:
        raise ValueError("Unknown action")
