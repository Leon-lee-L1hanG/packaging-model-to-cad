"""Locate or prepare the per-user CAD environment, without changing the host Python."""
import argparse
from contextlib import contextmanager
import errno
from importlib import metadata, util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import sysconfig
import time

from dwg_io import installed_converters


REQUIREMENTS = Path(__file__).resolve().parents[1] / "requirements.txt"


def runtime_dir():
    override = os.environ.get("PACKAGING_CAD_RUNTIME_DIR")
    if override:
        directory = Path(override).expanduser()
        if not directory.is_absolute():
            raise ValueError("PACKAGING_CAD_RUNTIME_DIR 应为绝对路径。")
        return directory
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return base / "packaging-model-to-cad" / f"runtime-py{sys.version_info.major}{sys.version_info.minor}"


def venv_python(directory):
    return directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def current_has_packages():
    # Read metadata without importing CAD, VTK, GUI modules or contacting an index.
    try:
        for line in REQUIREMENTS.read_text(encoding="utf8").splitlines():
            name, expected = line.split("==")
            if metadata.version(name) != expected:
                return False
    except metadata.PackageNotFoundError:
        return False
    return all(util.find_spec(name) is not None for name in ("cadquery", "OCP", "ezdxf", "vtkmodules"))


def cached_python():
    directory = runtime_dir()
    candidate = venv_python(directory)
    if (candidate.is_file() and (directory/"pyvenv.cfg").is_file()
            and compatible_packages(candidate)):
        return candidate
    return None


def compatible_packages(python):
    probe = ("import sys;sys.path.insert(0,sys.argv[1]);from runtime import current_has_packages;"
             "sys.exit(not current_has_packages())")
    return subprocess.run([str(python), "-X", "utf8", "-c", probe, str(Path(__file__).parent)],
                          capture_output=True).returncode == 0


def registered_ics_reader():
    if os.name != "nt":
        return None
    import winreg
    try:
        clsid = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, r"IronCAD.Scene\CLSID")
        server = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\LocalServer32")
    except OSError:
        return None
    match = re.match(r'^\s*"?(.+?\.exe)"?(?:\s|$)', os.path.expandvars(server), re.IGNORECASE)
    if match and Path(match[1]).is_file():
        return match[1]
    return None


def status(acad=None, oda=None):
    python = Path(sys.executable) if current_has_packages() else cached_python()
    acad, oda = installed_converters(acad, oda)
    reader = registered_ics_reader()
    compiler = Path(os.environ.get("WINDIR","")) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    writer = acad or oda
    return {"platform": sysconfig.get_platform(), "python": str(python) if python else None,
            "cad_packages_detected": python is not None, "ics_reader_registered": reader,
            "ics_helper_compiler_detected": os.name == "nt" and compiler.is_file(),
            "dwg_writer_detected": writer, "user_runtime": str(runtime_dir()),
            "inputs_after_setup": ["STEP", "STP"] + (["ICS"] if reader and compiler.is_file() else []),
            "outputs_after_setup": ["DXF"] + (["DWG"] if writer else [])}


@contextmanager
def setup_lock(directory):
    # Keep a single writer per environment even for simultaneous agent tasks.
    directory.parent.mkdir(parents=True, exist_ok=True)
    with directory.with_name(directory.name + ".lock").open("a+b") as guard:
        if os.name == "nt":
            import msvcrt
            deadline = time.monotonic() + 1800
            while True:
                try:
                    guard.seek(0)
                    msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as error:
                    if error.errno not in (errno.EACCES, errno.EDEADLK) or time.monotonic() >= deadline:
                        raise
                    time.sleep(.5)
        else:
            import fcntl
            fcntl.flock(guard.fileno(), fcntl.LOCK_EX)
        yield


def check_python():
    if sys.version_info < (3, 11) or sys.maxsize <= 2**32:
        raise ValueError("请使用 64 位 Python 3.11 或更高版本，Windows 推荐 3.12。")


def ensure(wheelhouse=None):
    check_python()
    # The wizard subsequently draws in this interpreter, so its real imports are reused.
    if current_has_packages():
        try:
            import cadquery
            import ezdxf
            from OCP.STEPControl import STEPControl_Reader
        except (ImportError, OSError, RuntimeError, AttributeError):
            pass
        else:
            return Path(sys.executable)
    directory = runtime_dir()
    with setup_lock(directory):
        if directory.exists() and not (directory/"pyvenv.cfg").is_file() and any(directory.iterdir()):
            raise ValueError(f"目标目录包含其他文件，请为运行环境选择独立目录：{directory}")
        python = venv_python(directory)
        smoke = [str(python), "-c", "import cadquery,ezdxf;from OCP.STEPControl import STEPControl_Reader"]
        marker = directory / ".packaging-cad-ready"
        cached_packages = python.is_file() and compatible_packages(python)
        if cached_packages and subprocess.run(smoke, capture_output=True).returncode == 0:
            if not marker.is_file() or marker.read_bytes() != REQUIREMENTS.read_bytes():
                marker.write_bytes(REQUIREMENTS.read_bytes())
            return python
        marker.unlink(missing_ok=True)
        if wheelhouse is not None and not any(wheelhouse.glob("*.whl")):
            raise ValueError(f"请提供含 .whl 文件的已解压离线依赖目录：{wheelhouse}")
        if not python.is_file():
            subprocess.run([sys.executable, "-m", "venv", str(directory)], check=True, stdout=sys.stderr)
        source = ["--no-index", "--find-links", str(wheelhouse.resolve())] if wheelhouse else []
        repair = ["--force-reinstall"] if cached_packages else []
        subprocess.run([str(python), "-m", "pip", "--disable-pip-version-check", "install",
                        "--only-binary=:all:", *repair, *source, "-r", str(REQUIREMENTS)], check=True, stdout=sys.stderr)
        subprocess.run(smoke, check=True, stdout=sys.stderr)
        marker.write_bytes(REQUIREMENTS.read_bytes())
        return python


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="command", required=True)
    inspect = cmds.add_parser("status", help="检查当前环境，无需下载 CAD 依赖。")
    converter = inspect.add_mutually_exclusive_group()
    converter.add_argument("--acad", help="本次出图使用的 AutoCAD Core Console 路径。")
    converter.add_argument("--oda", help="本次出图使用的 ODA File Converter 路径。")
    setup = cmds.add_parser("ensure", help="复用已就绪的 Python，必要时准备用户专用运行环境。")
    setup.add_argument("--wheelhouse", type=Path, help="完全离线安装时指定同平台的 wheel 目录。")
    wheels = cmds.add_parser("wheels", help="一次下载本机平台所需的全部 wheels，供同平台同 Python 小版本复用。")
    wheels.add_argument("directory", type=Path)
    args = parser.parse_args()
    if args.command == "status":
        result = status(args.acad, args.oda)
    elif args.command == "ensure":
        result = {"python": str(ensure(args.wheelhouse))}
    else:
        check_python()
        subprocess.run([sys.executable, "-m", "pip", "--disable-pip-version-check", "download", "--only-binary=:all:",
                        "--dest", str(args.directory), "-r", str(REQUIREMENTS)], check=True, stdout=sys.stderr)
        result = {"wheelhouse": str(args.directory.resolve()), "platform": sysconfig.get_platform(),
                  "python_version": f"{sys.version_info.major}.{sys.version_info.minor}"}
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(str(error))
