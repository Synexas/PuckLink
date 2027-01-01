"""Builds PuckLink.exe. Run with the same Python version that is bundled (3.12). Usage: build.py <windows python dir> <dir of windows wheels> <out.exe>"""
import importlib._bootstrap_external as be, io, os, shutil, subprocess, sys, zipfile
from pathlib import Path
if sys.version_info[:2] != (3, 12): sys.exit("Run this with Python 3.12, the version that gets bundled.")
py, wheels, out = map(Path, sys.argv[1:4]); here = Path(__file__).parent.resolve()
STDLIB_SKIP = {"test", "tests", "idlelib", "tkinter", "turtledemo", "lib2to3", "ensurepip", "site-packages", "pydoc_data", "__pycache__", "venv", "turtle.py"}
DLL_SKIP = ("_test", "_tkinter", "tcl", "tk", "_ctypes_test", "xxlimited", "sqlite3", "_sqlite3", "py.ico", "pyc.ico", "pyd.ico")
NP_SKIP = ("/tests/", ".pyi", ".lib", ".a", ".h", "/f2py/", "numpy/random/_examples", "openvr/libopenvr_api_32.dll", "/samples/", "bin/", ".data/scripts")
z = zipfile.ZipFile(here / "launcher/payload.zip", "w", zipfile.ZIP_DEFLATED, compresslevel=9)
lib = io.BytesIO()
with zipfile.ZipFile(lib, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as l:
    for f in sorted((py / "Lib").rglob("*.py")):
        rel = f.relative_to(py / "Lib")
        if not STDLIB_SKIP & set(rel.parts):
            code = compile(f.read_bytes(), rel.as_posix(), "exec", dont_inherit=True, optimize=0)
            l.writestr(rel.as_posix() + "c", be._code_to_hash_pyc(code, b"\0" * 8, False))
z.writestr("python312.zip", lib.getvalue())
for f in ("pythonw.exe", "python.exe", "python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"): z.write(py / f, f)
for f in sorted((py / "DLLs").iterdir()):
    if f.is_file() and not f.name.startswith(DLL_SKIP): z.write(f, "DLLs/" + f.name)
for w in sorted(wheels.glob("*.whl")):
    with zipfile.ZipFile(w) as s:
        for n in s.namelist():
            if not n.endswith("/") and not any(n.endswith(k) if k[0] == "." and "/" not in k else k in n for k in NP_SKIP): z.writestr("lib/" + n, s.read(n))
for f in ("pucklink.py", "link.py", "steam.py", "vec.py", "drift.py", "align.py", "headset.py", "ik.py", "pcvr.py", "ui.html"): z.write(here / "app" / f, "app/" + f)
dll = here / "driver/pucklink/bin/win64/driver_pucklink.dll"
if not dll.exists(): sys.exit("Build the SteamVR driver first: driver/build.sh")
for f in sorted((here / "driver/pucklink").rglob("*")):
    if f.is_file(): z.write(f, "driver/pucklink/" + f.relative_to(here / "driver/pucklink").as_posix())
z.write(here / "driver/OPENVR_LICENSE.txt", "driver/OPENVR_LICENSE.txt")
z.writestr("python312._pth", "python312.zip\nDLLs\nlib\napp\n"); z.close()
# The compiled icon and version info are checked in. Rebuild them only where the tool exists.
if shutil.which("x86_64-w64-mingw32-windres") and shutil.which("gcc"):
    subprocess.run(["x86_64-w64-mingw32-windres", "--preprocessor=gcc", "--preprocessor-arg=-E", "--preprocessor-arg=-xc", "-O", "coff", "app.rc", "app_windows_amd64.syso"], cwd=here / "launcher", check=True)
env = {**os.environ, "GOOS": "windows", "GOARCH": "amd64", "CGO_ENABLED": "0", "GOFLAGS": "-mod=mod"}
subprocess.run(["go", "build", "-trimpath", "-ldflags", "-H=windowsgui -s -w", "-o", str(out.resolve()), "."], cwd=here / "launcher", env=env, check=True)
print(out, round(out.stat().st_size / 1e6, 1), "MB,", len(zipfile.ZipFile(here / "launcher/payload.zip").namelist()), "files")
