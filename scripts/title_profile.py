"""Local, per-user defaults for the drawing title grid."""
from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import sys
import tempfile
import time


FIELDS = {
    "customer": ("客户名称",),
    "product_model": ("产品型号",),
    "drawing_title": ("图纸名称",),
    "drawing_number": ("图纸编码", "图号"),
    "drawn_by": ("制图人", "制图签名"),
    "checked_by": ("审核人", "审核签名"),
    "sales_by": ("业务员", "业务签名"),
    "unit": ("单位",),
    "scale": ("比例",),
    "revision": ("版本",),
    "change_1": ("变更1",),
    "change_2": ("变更2",),
    "change_3": ("变更3",),
    "pagination": ("页码", "自动页码"),
}
KEYS = {label: key for key, labels in FIELDS.items() for label in (key, *labels)}


def profile_path():
    custom = os.environ.get("PACKAGING_CAD_CONFIG_DIR")
    if custom:
        directory = Path(custom).expanduser()
        if not directory.is_absolute():
            raise ValueError("PACKAGING_CAD_CONFIG_DIR 应指定本机配置目录的绝对路径。")
    elif os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        directory = (Path(local) if local else Path.home()/"AppData"/"Local") / "packaging-model-to-cad"
    elif sys.platform == "darwin":
        directory = Path.home() / "Library/Application Support/packaging-model-to-cad"
    else:
        config = Path(os.environ.get("XDG_CONFIG_HOME", ""))
        directory = (config if config.is_absolute() else Path.home()/".config") / "packaging-model-to-cad"
    return directory / "title-profile.json"


def _validated_fields(pairs):
    values = {}
    for label, value in pairs:
        if label not in KEYS:
            raise ValueError(f"未知图幅字段 {label!r}。可用字段：" + "、".join(names[0] for names in FIELDS.values()))
        key = KEYS[label]
        if key in values:
            raise ValueError(f"同一图幅字段重复指定：{label}")
        if not isinstance(value, str) or any(ord(c)<32 or c in "\x7f\x85\u2028\u2029" for c in value):
            raise ValueError(f"图幅字段 {label} 应填写单行文字。")
        value = value.strip()
        if key == "pagination" and value:
            modes = {"auto": "auto", "自动": "auto", "off": "off", "关闭": "off"}
            if value not in modes:
                raise ValueError("页码可设为 自动（auto）或 关闭（off）。")
            value = modes[value]
        values[key] = value
    return values


def field_values(raw):
    if not isinstance(raw, dict):
        raise ValueError("title_values 必须是图幅字段与文字组成的 JSON 对象。")
    return _validated_fields(raw.items())


@contextmanager
def _locked_profile(path):
    # Lock a stable sidecar inode: the JSON itself is replaced atomically.
    with path.with_suffix(".lock").open("a+b") as guard:
        guard.seek(0)
        if os.name == "nt":
            import msvcrt
            # LK_LOCK retries only once per second and can starve simultaneous
            # short CLI updates. Retry the nonblocking lock at a shorter interval.
            deadline = time.monotonic() + 10
            while True:
                try:
                    msvcrt.locking(guard.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EDEADLK) or time.monotonic() >= deadline:
                        raise
                    time.sleep(.025)
        else:
            import fcntl
            fcntl.flock(guard, fcntl.LOCK_EX)
        yield


def _read(path):
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
        return {k:v for k,v in field_values(raw).items() if v}
    except (UnicodeError, ValueError) as exc:
        raise ValueError(f"本机图幅配置无法读取 {path}：{exc}") from exc


def load_profile(path):
    if not path.exists():
        return {}
    with _locked_profile(path):
        return _read(path)


def update_profile(path, assignments, removals):
    """Merge just the requested fields, preserving a concurrent Agent's edits."""
    changes = _validated_fields([*assignments, *((label, "") for label in removals)])
    path.parent.mkdir(parents=True, exist_ok=True)
    with _locked_profile(path):
        current = _read(path)
        current.update(changes)
        current = {k:v for k,v in current.items() if v}
        filename = None
        try:
            with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as temp:
                filename = Path(temp.name)
                json.dump(current, temp, ensure_ascii=False, indent=2)
                temp.write("\n")
                temp.flush()
                os.fsync(temp.fileno())
            os.replace(filename, path)
        finally:
            if filename is not None:
                filename.unlink(missing_ok=True)
        return current


def effective_title_values(job):
    values = {"pagination": "auto"}
    values.update(load_profile(profile_path()))
    values.update(field_values(job.get("title_values", {})))
    return {k:v for k,v in values.items() if v}
