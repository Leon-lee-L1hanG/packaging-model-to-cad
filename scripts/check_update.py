"""Check the public stable release with only the Python standard library."""
import argparse
from http.client import HTTPException
import json
import os
from pathlib import Path
import re
import sys
from tempfile import NamedTemporaryFile
import time
from urllib.error import HTTPError
from urllib.request import Request, urlopen


VERSION_FILE = Path(__file__).resolve().parents[1] / "VERSION"
REPOSITORY = "Leon-lee-L1hanG/packaging-model-to-cad"
LATEST = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
RELEASE_PAGE = f"https://github.com/{REPOSITORY}/releases"
TAG = re.compile(r"v?(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)"
                 r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?")


def version_order(tag):
    """The remote side is always stable, so only local prerelease vs. stable can break a tie."""
    match = TAG.fullmatch(tag) if isinstance(tag, str) else None
    if not match:
        raise ValueError("版本号应符合 SemVer。")
    return (*map(int, match.group(1, 2, 3)), match[4] is None)


def cache_path():
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData/Local")
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache")
    return base / "packaging-model-to-cad" / "cache" / "github-release.json"


def latest_tag():
    request = Request(LATEST, headers={"Accept": "application/vnd.github+json",
                                      "User-Agent": "packaging-model-to-cad-update"})
    try:
        with urlopen(request, timeout=2) as response:
            release = json.loads(response.read(1_000_000))
    except HTTPError as error:
        if error.code not in (403, 429):
            raise
        # Shared cloud computers can exhaust the public API's anonymous quota.
        request = Request(f"{RELEASE_PAGE}/latest", method="HEAD")
        with urlopen(request, timeout=2) as response:
            url = response.geturl()
        tag = url.removeprefix(f"{RELEASE_PAGE}/tag/")
        if tag == url or not version_order(tag)[-1]:
            raise ValueError("发行页没有指向本仓库的正式版标签。")
        return tag
    tag = release["tag_name"]
    if release["draft"] is not False or release["prerelease"] is not False or not version_order(tag)[-1]:
        raise ValueError("最新发布记录没有正式版标签。")
    return tag


def cached_tag(path):
    entry = json.loads(path.read_bytes())
    tag = entry["tag"]
    if tag is not None and not version_order(tag)[-1]:
        raise ValueError("缓存中的标签不是正式版。")
    age = time.time() - entry["checked_at"]
    if not 0 <= age < (600 if tag else 120):
        raise ValueError("版本缓存已过期。")
    return tag


def save_cache(path, tag):
    path.parent.mkdir(parents=True, exist_ok=True)
    stream = NamedTemporaryFile(dir=path.parent, delete=False)
    temp = Path(stream.name)
    try:
        with stream:
            stream.write(json.dumps({"checked_at": time.time(), "tag": tag}).encode("ascii"))
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def release_tag(refresh):
    path = cache_path()
    if not refresh:
        try:
            return cached_tag(path)
        except (OSError, KeyError, ValueError, TypeError):
            pass
    try:
        tag = latest_tag()
    except (OSError, ValueError, KeyError, TypeError, HTTPException, RuntimeError):
        tag = None
    try:
        save_cache(path, tag)
    except OSError:
        pass
    return tag


def check_update(*, refresh=False):
    try:
        installed = VERSION_FILE.read_text(encoding="ascii").strip()
        current = version_order(installed)
    except (OSError, ValueError):
        return {"status": "unavailable"}
    result = {"installed": installed, "status": "unavailable"}
    tag = release_tag(refresh)
    if tag is not None:
        result.update(status="no_update", latest=tag)
        if version_order(tag) > current:
            url = f"{RELEASE_PAGE}/tag/{tag}"
            result.update(status="update_available", url=url,
                          notice=f"包装 CAD 技能可更新至 {tag}，当前安装 {installed}。更新包见 {url}")
    return result


def notify_update():
    result = check_update()
    if "notice" in result:
        print(result["notice"], file=sys.stderr)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="检查包装 CAD 技能的最新正式版。")
    parser.add_argument("--refresh", action="store_true", help="立即查询 GitHub，跳过本机短时缓存。")
    print(json.dumps(check_update(refresh=parser.parse_args().refresh), ensure_ascii=False))
