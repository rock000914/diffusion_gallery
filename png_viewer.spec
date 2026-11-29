# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path

import llvmlite
import PySide6
import soundfile
from PyInstaller.utils.hooks import collect_dynamic_libs

audio_binaries = collect_dynamic_libs("soundfile") + collect_dynamic_libs("llvmlite")
for package_root, subdir in (
    (Path(soundfile.__file__).parent, "_soundfile_data"),
    (Path(llvmlite.__file__).parent, "binding"),
    (Path(llvmlite.__file__).parent, "llvmlite.libs"),
):
    for dll in sorted((package_root / subdir).glob("*.dll")):
        audio_binaries.append((str(dll), subdir))

# soxr/numba の PE import はルートの VC runtime を参照するため、PySide6 同梱の同一版を明示収録する。
pyside6_dir = Path(PySide6.__file__).parent
vc_runtime_binaries = [
    (str(pyside6_dir / dll_name), ".")
    for dll_name in (
        "msvcp140.dll",
        "msvcp140_1.dll",
        "msvcp140_2.dll",
        "vcruntime140.dll",
        "vcruntime140_1.dll",
    )
]

a = Analysis(
    ["png_viewer.py"],
    pathex=[],
    binaries=audio_binaries + vc_runtime_binaries,
    datas=[],
    hiddenimports=[],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # CArchive の 4 GiB 上限を超える任意の ML 依存は収録しない。
    excludes=["torch", "torchvision", "torchaudio", "transformers", "tensorflow", "onnxruntime", "bitsandbytes"],
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="png_viewer",
    icon=["app_icon.ico"],
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
