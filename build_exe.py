import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
APP_NAME = "Qingzhou"
APP_DISPLAY_NAME = "轻舟"
APP_SLUG = "Qingzhou"


def read_app_version() -> str:
    app_py = BASE_DIR / "app.py"
    if app_py.exists():
        text = app_py.read_text(encoding="utf-8", errors="ignore")
        m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', text) or re.search(r'"version"\s*:\s*"([^"]+)"', text)
        if m:
            raw = m.group(1).strip()
            return raw.removeprefix("qingzhou-").removeprefix("v")
    return "1.4.0"


def write_version_info(ver: str) -> Path:
    parts = [int(p) if p.isdigit() else 0 for p in ver.split("-")[0].split(".")]
    while len(parts) < 4:
        parts.append(0)
    vt = tuple(parts[:4])
    content = f"""VSVersionInfo(
  ffi=FixedFileInfo(
    filevers={vt},
    prodvers={vt},
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0)
  ),
  kids=[
    StringFileInfo([
      StringTable(
        '080404B0',
        [
          StringStruct('CompanyName', '{APP_SLUG}'),
          StringStruct('FileDescription', '轻舟代理客户端'),
          StringStruct('FileVersion', '{ver}'),
          StringStruct('InternalName', '{APP_SLUG}'),
          StringStruct('OriginalFilename', '{APP_NAME}.exe'),
          StringStruct('ProductName', '{APP_DISPLAY_NAME}'),
          StringStruct('ProductVersion', '{ver}')
        ]
      )
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])])
  ]
)
"""
    version_file = BASE_DIR / "version_info.txt"
    version_file.write_text(content, encoding="utf-8")
    return version_file


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def build_zip(src_dir: Path, out_zip: Path) -> None:
    if out_zip.exists():
        out_zip.unlink()
    with zipfile.ZipFile(out_zip, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for item in src_dir.rglob("*"):
            if item.is_file():
                zf.write(item, item.relative_to(src_dir))


def main():
    ver = os.environ.get("RELEASE_VER") or read_app_version()
    print(f"[1/4] 检查并安装 PyInstaller（目标版本：{ver}）...")
    r = subprocess.run([sys.executable, "-m", "pip", "install", "-U", "pyinstaller"], cwd=BASE_DIR)
    if r.returncode != 0:
        print("\nPyInstaller 安装失败，请检查 Python 和网络。")
        return r.returncode

    core_exe = BASE_DIR / "core" / "mihomo.exe"
    if not core_exe.exists():
        print(f"\n未找到内核文件：{core_exe}")
        return 1

    icon_file = BASE_DIR / "ui" / "qingzhou.ico"
    version_file = write_version_info(ver)

    print("\n[2/4] 开始打包目录版 轻舟（--onedir, 关闭 UPX, 注入版本信息, 不包含个人订阅）...")
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--onedir",
        "--noconfirm",
        "--clean",
        "--noconsole",
        "--noupx",
        "--uac-admin",
        "--name",
        APP_NAME,
        "--icon",
        str(icon_file),
        "--version-file",
        str(version_file),
        "--add-data",
        f"{BASE_DIR / 'ui'};ui",
        "--add-data",
        f"{core_exe};core",
        str(BASE_DIR / "app.py"),
    ]
    r = subprocess.run(cmd, cwd=BASE_DIR)
    if r.returncode != 0:
        print("\n打包失败，请查看上方报错信息。")
        return r.returncode

    out_dir = BASE_DIR / "dist" / APP_NAME
    bundled_config = out_dir / "config"
    if bundled_config.exists():
        shutil.rmtree(bundled_config)
        print("已移除输出目录中的 config/。")

    print("\n[3/4] 生成便携压缩包...")
    asset_name = f"{APP_SLUG}-Windows-x64-v{ver}.zip"
    out_zip = BASE_DIR / "dist" / asset_name
    build_zip(out_dir, out_zip)
    size_bytes = out_zip.stat().st_size
    size_mb = size_bytes / (1024 * 1024)
    digest = sha256_file(out_zip)

    print("\n[4/4] 生成 SHA256SUMS.txt 与 latest.json...")
    (BASE_DIR / "dist" / "SHA256SUMS.txt").write_text(f"{digest}  {asset_name}\n", encoding="utf-8")
    latest = {
        "schema_version": 1,
        "app": "qingzhou",
        "display_name": APP_NAME,
        "version": ver,
        "tag": f"v{ver}",
        "channel": "beta" if "-" in ver else "stable",
        "pub_date": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "min_supported_version": "1.0.0",
        "force_update": False,
        "notes": f"轻舟 v{ver} 本地构建包。",
        "release_url": os.environ.get("RELEASE_URL", ""),
        "platforms": {
            "windows-x86_64": {
                "format": "zip",
                "filename": asset_name,
                "url": os.environ.get("DOWNLOAD_URL", ""),
                "size_bytes": size_bytes,
                "sha256": digest,
                "signature": "",
            }
        },
    }
    (BASE_DIR / "dist" / "latest.json").write_text(
        json.dumps(latest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    print(f"\n打包完成！")
    print(f"目录版：{out_dir}")
    print(f"压缩包：{out_zip}（{size_mb:.1f} MB）")
    print(f"SHA256：{digest}")
    return 0


if __name__ == "__main__":
    code = main()
    if sys.stdin.isatty():
        input("\n按回车键关闭窗口...")
    sys.exit(code)
