"""SoftRose one-file installer: install, shortcuts, firewall and uninstall."""

from __future__ import annotations

import argparse
import ctypes
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PAYLOAD = ("SoftRose.exe", "deploy.ps1", "README.md", "softrose.ico")
CREATE_NO_WINDOW = 0x08000000
MB_ICONERROR = 0x10
MB_ICONINFORMATION = 0x40
MB_SETFOREGROUND = 0x10000


def is_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def message(title: str, text: str, icon: int) -> None:
    if os.name != "nt":
        return
    try:
        ctypes.windll.user32.MessageBoxW(None, text, title, icon | MB_SETFOREGROUND)
    except Exception:
        pass


def elevate() -> bool:
    params = subprocess.list2cmdline(sys.argv[1:])
    try:
        result = ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
    except Exception:
        return False
    return int(result) > 32


def stop_running() -> None:
    """Close a running SoftRose so setup can replace its files."""
    try:
        subprocess.run(
            ["taskkill", "/IM", "SoftRose.exe", "/F"],
            capture_output=True, creationflags=CREATE_NO_WINDOW, timeout=20,
        )
    except Exception:
        pass


def payload_dir() -> Path:
    base = getattr(sys, "_MEIPASS", "")
    return Path(base) if base else Path(__file__).resolve().parent


def run_deploy(dry_run: bool, uninstall: bool, no_firewall: bool) -> tuple[int, str]:
    source = payload_dir()
    missing = [name for name in PAYLOAD if not (source / name).is_file()]
    if "SoftRose.exe" in missing or "deploy.ps1" in missing:
        return 2, "Setup payload is incomplete: " + ", ".join(missing)
    work = Path(tempfile.mkdtemp(prefix="softrose-setup-"))
    try:
        for name in PAYLOAD:
            candidate = source / name
            if candidate.is_file():
                shutil.copy2(candidate, work / name)
        args = ["-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                str(work / "deploy.ps1"), "-Source", str(work), "-NoElevate"]
        if uninstall:
            args += ["-Uninstall", "-RemoveFiles"]
        if dry_run:
            args += ["-DryRun"]
        if no_firewall:
            args += ["-NoFirewall"]
        completed = subprocess.run(
            ["powershell.exe"] + args,
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            creationflags=CREATE_NO_WINDOW, timeout=300,
        )
        output = (completed.stdout or "") + (completed.stderr or "")
        return completed.returncode, output
    except subprocess.TimeoutExpired:
        return 3, "Setup timed out."
    except OSError as exc:
        return 4, "Setup failed: %s" % exc
    finally:
        shutil.rmtree(work, ignore_errors=True)


def write_log(text: str, preferred: str) -> Path:
    if preferred:
        target = Path(preferred).expanduser()
    else:
        target = Path(tempfile.gettempdir()) / "SoftRoseSetup.log"
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    except OSError:
        target = Path(tempfile.gettempdir()) / "SoftRoseSetup.log"
        try:
            target.write_text(text, encoding="utf-8")
        except OSError:
            pass
    return target


def main() -> int:
    parser = argparse.ArgumentParser(prog="SoftRoseSetup")
    parser.add_argument("--uninstall", action="store_true", help="remove SoftRose from this computer")
    parser.add_argument("--dry-run", action="store_true", help="show what would happen")
    parser.add_argument("--no-firewall", action="store_true", help="do not change firewall rules")
    parser.add_argument("--no-elevate", action="store_true", help="do not ask for administrator rights")
    parser.add_argument("--silent", action="store_true", help="do not show a message box")
    parser.add_argument("--log", default="", help="write the setup output to this file")
    args = parser.parse_args()

    if os.name != "nt":
        return 1

    if not args.dry_run and not args.no_elevate and not is_admin():
        if elevate():
            return 0
        if not args.silent:
            message("SoftRose Setup",
                    "برای نصب، دسترسی Administrator لازم است.\n\n"
                    "روی SoftRoseSetup.exe راست‌کلیک کنید و «Run as administrator» را بزنید.",
                    MB_ICONERROR)
        return 1

    if not args.dry_run:
        stop_running()
    code, output = run_deploy(args.dry_run, args.uninstall, args.no_firewall)
    log_path = write_log(output, args.log)

    if args.silent:
        return code

    if code == 0 and args.dry_run:
        message("SoftRose Setup", "اجرای آزمایشی تمام شد؛ هیچ تغییری اعمال نشد.\n\n" + output[-1200:], MB_ICONINFORMATION)
    elif code == 0 and args.uninstall:
        message("SoftRose Setup",
                "SoftRose از این رایانه حذف شد.\n\n"
                "پیام‌ها و تنظیمات شما در %APPDATA%\\SoftRose باقی ماندند.",
                MB_ICONINFORMATION)
    elif code == 0:
        message("SoftRose Setup",
                "SoftRose با موفقیت نصب شد.\n\n"
                "میان‌بر SoftRose روی دسکتاپ همهٔ کاربران ساخته شد؛ از این به بعد همان را اجرا کنید.\n"
                "تنظیمات و پیام‌ها برای هر کاربر در %APPDATA%\\SoftRose ذخیره می‌شوند.",
                MB_ICONINFORMATION)
    else:
        tail = output.strip().splitlines()[-8:]
        message("SoftRose Setup",
                "نصب کامل نشد.\n\n" + "\n".join(tail) +
                "\n\nجزئیات: " + str(log_path),
                MB_ICONERROR)
    return code


if __name__ == "__main__":
    raise SystemExit(main())