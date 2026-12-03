# PyInstaller spec (onefile). Build from the repo root:
#   pyinstaller packaging/{{dist_name}}.spec --noconfirm
# SPECPATH is the directory of this spec file (packaging/).
#
# sme-sim-common ships a PyInstaller hook (pyinstaller40 entry point) that collects its own static
# files (shell / vendor / common i18n) and the uvicorn / multipart / yaml / websockets hidden imports.
# Do NOT list those here. Only add what belongs to this product.
import os
import subprocess
import sys

from PyInstaller.utils.hooks import collect_submodules, collect_data_files  # noqa: F401

root = os.path.abspath(os.path.join(SPECPATH, ".."))

# Full license texts of everything the exe bundles: this product and its requirement closure in the build
# environment, the PyInstaller bootloader and CPython (incl. OpenSSL / libffi ... of the Windows build).
# Regenerated on every build so it never lags behind the dependencies (see CHECKLIST.md section 4).
# Vendored data with its own license: add  "--include", "TITLE=path/to/LICENSE".
# Optional extras bundled in the exe: "--dist", "{{dist_name}}[extra,...]" or add "--all-extras".
third_party_licenses = os.path.join(root, "build", "third-party", "THIRD-PARTY-LICENSES.txt")
subprocess.run(
    [sys.executable, "-m", "sme_sim_common.third_party_licenses",
     "--dist", "{{dist_name}}", "--extra-dist", "pyinstaller", "-o", third_party_licenses],
    check=True,
)

datas = [
    # Product static files (index.html, app.js, style.css, i18n/, favicon) are still collected here.
    (os.path.join(root, "{{import_name}}", "static"), "{{import_name}}/static"),
    # Optional demo config, if __main__ resolves configs/ relative to the package's parent directory:
    # (os.path.join(root, "configs", "demo.yaml"), "configs"),
    # MIT license, third-party notices (hand-written summary) and full license texts (generated above),
    # at the root of the bundle (see CHECKLIST.md section 4)
    (os.path.join(root, "LICENSE"), "."),
    (os.path.join(root, "THIRD-PARTY-NOTICES"), "."),
    (third_party_licenses, "."),
]
# Protocol library data files, if any, e.g.:
# datas += collect_data_files("bacpypes3")

hiddenimports = [
    # Protocol library submodules imported dynamically, if any, e.g.:
    # *collect_submodules("bacpypes3"),
]

a = Analysis(
    [os.path.join(root, "packaging", "entry.py")],
    pathex=[root],
    datas=datas,
    hiddenimports=hiddenimports,
    excludes=["tkinter"],
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="{{dist_name}}",
    console=True,
    upx=False,
)
