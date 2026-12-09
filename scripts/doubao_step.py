"""Generate a downloadable DXF from a STEP attachment or an existing reviewed job."""
import argparse
from hashlib import file_digest
from itertools import count
import json
from pathlib import Path
import sys
from time import perf_counter
from zipfile import ZipFile, ZIP_DEFLATED

from draw import build, write_json


def step_pairs(directory):
    models, flats = {}, {}
    for path in sorted(directory.iterdir()):
        if not path.is_file() or path.suffix.lower() not in (".step", ".stp"):
            continue
        stem = path.stem.casefold()
        collection = flats if stem.endswith("-flat") else models
        key = stem.removesuffix("-flat")
        if key in collection:
            raise ValueError(f"同一方案有两份同名输入，请分目录或明确版次：{collection[key].name}、{path.name}")
        collection[key] = path
    if flats.keys() - models.keys():
        raise ValueError("平展附件缺少同名成型模型：" + "、".join(flats[k].name for k in sorted(flats.keys()-models.keys())))
    if not models:
        raise ValueError("输入目录未找到 STEP/STP 成型模型。")
    return [(path, flats.get(key)) for key, path in models.items()]


def automatic(model, flat, directory):
    from auto_job import auto_draw
    return auto_draw(argparse.Namespace(source=model, output=directory/(model.stem + "_打样图.dxf"),
                                        flat=flat, acad=None, oda=None))


def file_hash(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def batch(directory, destination):
    pairs = step_pairs(directory)
    destination.mkdir(parents=True, exist_ok=True)
    for version in count(1):
        folder = destination / ("cad-results" if version == 1 else f"cad-results_v{version}")
        try:
            folder.mkdir()
            break
        except FileExistsError:
            continue
    rows, files = [], []
    for model, flat in pairs:
        started = perf_counter()
        row = {"input": model.name}
        rows.append(row)
        try:
            row["source_sha256"] = file_hash(model)
            if flat:
                row.update(flat=flat.name, flat_sha256=file_hash(flat))
            result = automatic(model, flat, folder)
            if row["source_sha256"] != result["source_sha256"] or (flat and row["flat_sha256"] != file_hash(flat)):
                raise ValueError("输入在出图期间发生变化，请核对本单版次。")
            row["status"] = result["status"]
            if result.get("production_status"):
                row.update(production_status=result["production_status"],production_parts=result["production_parts"])
            if result.get("warnings"):
                row["warnings"] = result["warnings"]
            if not result["drawing"]:
                row["reason"] = result["reason"]
                continue
            drawing, report = Path(result["drawing"]), Path(result["report"])
            info = json.loads(report.read_bytes())
            row.update(drawing=drawing.name, report=report.name, drawing_sha256=info["drawing_sha256"],
                       sheets=result["sheets"], native_dimensions=result["native_dimensions"],
                       quantity=sum(part["quantity"] for part in info["geometry"]["parts"]))
            files.extend([drawing, report])
        except Exception as error:
            # An invalid customer's model must not discard other completed drawings.
            row.update(status="error", reason=str(error) or type(error).__name__)
        finally:
            row["elapsed_seconds"] = round(perf_counter() - started, 3)
    receipt = folder / "results.json"
    write_json(receipt, rows)
    archive = folder / (folder.name + ".zip")
    temporary = archive.with_suffix(".tmp")
    try:
        with ZipFile(temporary, "x", ZIP_DEFLATED) as packed:
            for path in [receipt, *files]:
                packed.write(path, path.name)
        temporary.replace(archive)
    finally:
        temporary.unlink(missing_ok=True)
    return dict(archive=str(archive.resolve()), results=rows)


def main():
    parser = argparse.ArgumentParser(description="将本次 STEP/STP 包装模型生成为可下载的 DXF 打样图。")
    parser.add_argument("step", type=Path, help="任务内收到的 STEP/STP 附件，或本批模型所在目录")
    parser.add_argument("job_or_directory", type=Path, help="成果目录；按已有工单重画时在此给出该工单")
    parser.add_argument("destination", type=Path, nargs="?", help="按已有工单重画时指定的成果目录")
    parser.add_argument("--flat", type=Path, help="自动模式可附同版箱体的原生平展 STEP")
    args = parser.parse_args()
    from check_update import notify_update
    notify_update()
    if args.step.is_dir():
        if args.destination or args.flat:
            parser.error("目录模式只接受输入和成果两个目录；同版平展命名为 模型名-flat.step。")
        result = batch(args.step, args.job_or_directory)
    elif args.destination is None:
        result = automatic(args.step, args.flat, args.job_or_directory)
    else:
        if args.flat:
            parser.error("已有作业单的平展文件取自该单。")
        target = args.destination / (args.step.stem + "_打样图.dxf")
        result = build(argparse.Namespace(step=args.step, job=args.job_or_directory, output=target, machine_paths=None,
                                          acad=None, oda=None), versioned=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
