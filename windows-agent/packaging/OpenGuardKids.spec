# Build on Windows x64. No credentials/runtime state are included.
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files

root = Path(SPECPATH).parent
icon = str(root / "packaging" / "openguard.ico")
a = Analysis(
    [str(root / "packaging" / "entry.py")],
    pathex=[str(root)],
    binaries=[],
    datas=[(str(root / "ogk_agent" / "public_suffix_list.dat"), "ogk_agent")] + collect_data_files("tzdata"),
    hiddenimports=["win32timezone", "pythoncom", "pywintypes", "servicemanager", "win32service", "win32serviceutil", "win32gui", "win32api", "win32pipe", "win32file", "win32security", "win32net", "win32com.client", "tkinter"],
    hookspath=[], hooksconfig={}, runtime_hooks=[],
    excludes=["pytest", "unittest", "pip", "setuptools", "numpy", "pandas", "matplotlib"],
    noarchive=False, optimize=1,
)
pyz = PYZ(a.pure)
gui = EXE(pyz, a.scripts, [], exclude_binaries=True, name="OpenGuardKids", debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=False, disable_windowed_traceback=True, icon=icon, version=str(root / "packaging" / "version.txt"))
admin = EXE(pyz, a.scripts, [], exclude_binaries=True, name="OpenGuardKidsAdmin", debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=True, icon=icon, version=str(root / "packaging" / "version.txt"))
service = EXE(pyz, a.scripts, [], exclude_binaries=True, name="OpenGuardKidsService", debug=False, bootloader_ignore_signals=False, strip=False, upx=False, console=True, icon=icon, version=str(root / "packaging" / "version.txt"))
coll = COLLECT(gui, admin, service, a.binaries, a.datas, strip=False, upx=False, name="OpenGuardKids")
