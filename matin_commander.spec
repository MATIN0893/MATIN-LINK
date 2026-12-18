# PyInstaller specification for MATIN Desktop Commander
from PyInstaller.building.build_main import Analysis, PYZ, EXE

a = Analysis(
    ["src/matin_commander/__main__.py"],
    pathex=["src"],
    binaries=[],
    datas=[],
    hiddenimports=[
        "mcp", "pydantic", "uvicorn", "psutil", "PySide6",
        "websockets.asyncio.client", "keyring.backends.Windows",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    name="MATIN Desktop Commander",
    debug=False,
    strip=False,
    upx=True,
    console=False,
)
