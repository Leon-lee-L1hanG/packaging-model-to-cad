"""Build local general and Doubao skill ZIPs from the distributable runtime files."""
import argparse
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile, ZipInfo, ZIP_DEFLATED


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from check_update import VERSION_FILE, version_order

NAME = "packaging-model-to-cad"
SHARED = (
    "VERSION", "requirements.txt", "assets/title-logo.json",
    "examples/fixture.step", "examples/job.json", "examples/fixture.dxf", "examples/fixture.dwg",
    "references/doubao.md", "references/drawing-conventions.md", "references/job.md",
    "references/production-sizes.md", "scripts/ExportScene.cs", "scripts/export-flat-state.ps1",
    "scripts/repair-sheet-fonts.scr",
)


def entries(doubao):
    names = [*SHARED, *sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "scripts").glob("*.py"))]
    if "scripts/check_update.py" not in names:
        raise ValueError("缺少版本检查脚本。")
    if doubao:
        names.remove("scripts/local_runner.py")
    else:
        names.extend(("README.md", "start-windows.cmd", "platforms/doubao/SKILL.md", ".gitattributes", ".gitignore"))
    files = {}
    for name in ["SKILL.md", *names]:
        path = ROOT / ("platforms/doubao/SKILL.md" if doubao and name == "SKILL.md" else name)
        if not path.is_file() or path.resolve() != path:
            raise ValueError(f"预期的可分发文件不存在或指向其他位置：{name}")
        data = path.read_bytes()
        if doubao and name == "SKILL.md":
            data = data.replace(b"](../../references/", b"](references/")
        files[name if doubao else f"{NAME}/{name}"] = data
    return files


def build(directory, release_tag=None):
    version = VERSION_FILE.read_text(encoding="ascii").strip()
    order = version_order(version)
    if release_tag and (not order[-1] or release_tag.removeprefix("v") != version):
        raise ValueError("计划发布的正式标签须与 VERSION 中的正式版本号一致。")
    directory = directory.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=directory) as temp:
        packages = []
        for doubao in (False, True):
            name = NAME + ("-doubao.zip" if doubao else ".zip")
            path = Path(temp) / name
            files = entries(doubao)
            with ZipFile(path, "x") as archive:
                for entry, data in sorted(files.items()):
                    archive.writestr(ZipInfo(entry), data, compress_type=ZIP_DEFLATED)
            with ZipFile(path) as archive:
                if archive.testzip() is not None or set(archive.namelist()) != set(files):
                    raise ValueError(f"安装包校验失败：{name}")
            packages.append(path)
        for path in packages:
            path.replace(directory / path.name)
    return [str(directory / path.name) for path in packages]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="保存通用包和豆包包的本地目录")
    parser.add_argument("--release-tag", help="准备正式包时核对计划发布的 GitHub 标签，如 v1.2.0")
    args = parser.parse_args()
    print(json.dumps(build(args.output, args.release_tag), ensure_ascii=False))
