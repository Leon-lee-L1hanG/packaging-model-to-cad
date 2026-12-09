"""Run a packaging model through the skill, publishing a drawing only after readback."""
import argparse
from contextlib import ExitStack
import hashlib
from itertools import count
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from title_profile import FIELDS, load_profile, profile_path, update_profile


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def require_new(path):
    if path.exists() or path.is_symlink():
        raise FileExistsError(f"输出已存在，请使用新文件名：{path}")


def publish(files, complete_dir=None):
    # All staged files live under the destination directory. Link without replacing
    # an existing file, then let TemporaryDirectory discard the staging names.
    created = []
    try:
        for staged, final in files:
            try:
                os.link(staged, final)
            except FileExistsError:
                raise
            except OSError:
                with final.open("xb") as dest:
                    created.append(final)
                    with staged.open("rb") as src:
                        shutil.copyfileobj(src, dest)
                continue
            created.append(final)
        if complete_dir:
            staged_dir, final_dir = complete_dir
            require_new(final_dir)
            os.rename(staged_dir, final_dir)
    except Exception:
        for path in reversed(created):
            path.unlink(missing_ok=True)
        raise


def step_input(path):
    if not path.is_file():
        raise ValueError(f"找不到模型文件：{path}")
    suffix = path.suffix.lower()
    if suffix == ".ics":
        if os.name == "nt":
            raise ValueError("收到 .ics 附件。在已授权且可运行 CAXA 3D 的 Windows 本机，请用 draw.py prepare-attachment 读取原件，再用 build 生成 DWG。使用 STEP 流程时，请在 CAXA 3D 中打开并导出 STEP，再上传生成的 .step 或 .stp 文件。")
        raise ValueError("收到 .ics 附件，此入口需要 STEP/STP。若是 CAXA 3D 包装模型，请在 CAXA 3D 中打开并导出 STEP，将生成的 .step 或 .stp 文件上传到当前对话。")
    if suffix not in (".stp", ".step"):
        raise ValueError("请选择 .step 或 .stp 模型文件。")
    with path.open("rb") as stream:
        if stream.read(8) == bytes.fromhex("D0CF11E0A1B11AE1"):
            raise ValueError("这个文件使用 OLE 复合文档格式。请用原建模软件打开并导出 STEP，再提供导出的 .step 或 .stp 文件。")
    return path.resolve()


def run_caxa_export(source, output, helper, carton=None):
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    if not compiler.is_file():
        raise ValueError("未找到 64 位 .NET Framework 编译器。也可在 CAXA 中另存为 STEP。")
    subprocess.run([str(compiler), "/nologo", "/target:exe", "/platform:x64", "/codepage:65001",
                    "/out:" + str(helper), str(Path(__file__).resolve().with_name("ExportScene.cs"))],
                   check=True, timeout=60)
    command = [str(helper), str(source.resolve()), str(output)]
    if carton is not None:
        command.append(carton)
    subprocess.run(command, check=True, timeout=300)


def _export_ics_inventory(source, target):
    if os.name != "nt" or source.suffix.lower() != ".ics" or not source.is_file():
        raise ValueError("export-ics 需要 Windows、已注册的 CAXA 3D 和现有 .ics 场景。")
    with source.open("rb") as file:
        if b"BEGIN:VCALENDAR" in file.read(128).replace(b"\0", b"").upper():
            raise ValueError("收到的是日历 .ics，请提供 CAXA 3D 实体设计保存的模型。")
    if target.suffix.lower() not in (".step", ".stp"):
        raise ValueError("输出扩展名应为 .step 或 .stp。")
    require_new(target)
    from step_inventory import digest, inventory

    original = digest(source)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp).resolve()
        helper = stage / "ExportScene.exe"
        generated = stage / "scene.stp"
        run_caxa_export(source, generated, helper)
        counts = inventory(generated)
        if digest(source) != original:
            raise ValueError("导出途中 ICS 版本变化，请重新核对。")
        publish([(generated, target)])
    return original, counts


def export_ics(source, target):
    _, counts = _export_ics_inventory(source, target)
    result = {"step": str(target), "step_sha256": counts["step_sha256"], "solids": len(counts["solids"])}
    if counts.get("reference_shapes"):
        result["reference_shapes"] = counts["reference_shapes"]
    return result


def prepare_attachment(source, work_dir):
    """Keep one stable STEP and its measured inventory across chat turns."""
    source = source.resolve(strict=True)
    suffix = source.suffix.lower()
    if not source.is_file() or suffix not in (".ics", ".step", ".stp"):
        raise ValueError("聊天附件需要是 CAXA 3D 的 .ics 或 STEP/STP 实体模型。")
    if suffix != ".ics":
        step_input(source)
    work_dir = work_dir.resolve()
    step, receipt = work_dir / "scene.step", work_dir / "inventory.json"
    require_new(step)
    require_new(receipt)
    work_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=work_dir) as tmp:
        stage = Path(tmp)
        snapshot = stage / "scene.step"
        if suffix == ".ics":
            source_sha, counts = _export_ics_inventory(source, snapshot)
        else:
            from step_inventory import digest, inventory

            shutil.copyfile(source, snapshot)
            counts = inventory(snapshot)
            source_sha = digest(source)
            if counts["step_sha256"] != source_sha:
                raise ValueError("读取途中 STEP 附件版本变化，请重新读取。")
        result = {"step": str(step), "inventory": str(receipt), "source_sha256": source_sha, **counts}
        write_json(stage / "inventory.json", result)
        publish([(snapshot, step), (stage / "inventory.json", receipt)])
    return result


def build(args, *, versioned=False):
    source = step_input(args.step)

    from draft_sheets import draft_sheets_with_readback
    from dwg_io import check_process_styles, write_dwg
    from model_geometry import digest, prepare_geometry_with_readback

    target = args.output.parent.resolve() / args.output.name
    if target.suffix.lower() not in (".dxf", ".dwg"):
        raise ValueError("请选择 .dwg 或 .dxf 输出。")
    report = target.with_suffix(target.suffix + ".json")
    if not versioned:
        for path in (target, report):
            require_new(path)
    machine_dir = args.machine_paths.absolute() if args.machine_paths else None
    if machine_dir is not None:
        require_new(machine_dir)
        machine_dir = machine_dir.resolve()
        if any(path == machine_dir or path in machine_dir.parents or machine_dir in path.parents
               for path in (target,report)):
            raise ValueError("请将加工路径目录与工程图、报告放在独立位置。")
    job_bytes = args.job.read_bytes()
    job = json.loads(job_bytes.decode("utf-8-sig"))
    if not isinstance(job, dict) or type(job.get("title_labels", True)) is not bool:
        raise ValueError("作业单应为 JSON 对象；可选 title_labels 只接受 true 或 false。")
    if not job.get("step_sha256"):
        raise ValueError("请将 inspect 返回的 step_sha256 加入作业单，绑定本次选件的模型版本。")
    target.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as cleanup:
        stage = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=target.parent)))
        geometry = stage / "geometry.dxf"
        dxf = stage / "sheet.dxf"
        geom_info, geometry_document = prepare_geometry_with_readback(source, job, geometry, job_dir=args.job.resolve().parent)
        sheet_info, drawing_document = draft_sheets_with_readback(geometry_document, geom_info, job, dxf)
        path_counts = check_process_styles(drawing_document)
        complete_dir = None
        path_report = None
        if machine_dir is not None:
            from machine_paths import export_machine_paths
            machine_dir.parent.mkdir(parents=True, exist_ok=True)
            staging_parent = Path(cleanup.enter_context(tempfile.TemporaryDirectory(dir=machine_dir.parent)))
            staged_dir = staging_parent / "paths"
            path_report = export_machine_paths(drawing_document, geom_info, sheet_info, staged_dir, geometry_document)
            complete_dir = (staged_dir, machine_dir)
        final = dxf
        native = None
        if target.suffix.lower() == ".dwg":
            final = stage / "sheet.dwg"
            native = write_dwg(dxf, final, args.acad, args.oda)
        manifest = {"drawing_sha256": digest(final), "job_sha256": hashlib.sha256(job_bytes).hexdigest(),
                    "geometry": geom_info, "drawing": sheet_info,
                    "process_entity_counts":path_counts, "dwg_readback": native}
        if path_report is not None:
            manifest["machine_paths"] = path_report
        staged_report = stage / "report.json"
        write_json(staged_report, manifest)
        requested = target
        for version in count(1):
            if version > 1:
                target = requested.with_stem(f"{requested.stem}_v{version}")
                report = target.with_suffix(target.suffix + ".json")
            try:
                require_new(target)
                require_new(report)
                publish([(staged_report, report), (final, target)], complete_dir)
                break
            except FileExistsError:
                if not versioned or not any(path.exists() or path.is_symlink() for path in (target, report)):
                    raise
    result = {"drawing": str(target), "report": str(report), "sheets": len(sheet_info["sheets"]),
              "native_dimensions": sheet_info["native_dimensions"]}
    cartons = [{k:part[k] for k in ("id","name","production_status","production_reason","flap_basis",
                                    "slot_source","slot_mm","slot_widths_mm","slot_count","trial_only","trial_basis","machine_hold_reasons") if part.get(k)}
               for part in geom_info["parts"] if part.get("production_status")]
    if cartons:
        pending = sum(p["production_status"]=="review" or p.get("flap_basis")=="reference" for p in cartons)
        result.update(production_status="review" if pending==len(cartons) else "partial" if pending else "ready_dimensions",
                      production_parts=cartons)
    unresolved = [row for row in geom_info.get("excluded_parts", [])
                  if row["reason"] in ("unknown", "selection_unverified")]
    if unresolved:
        result["unresolved_parts"] = unresolved
    if machine_dir is not None:
        result["machine_paths"] = str(machine_dir)
    return result


def verify_delivery(step, job, drawing):
    """Verify an earlier engineering drawing before attaching it again."""
    source = step_input(step)
    target = drawing.resolve(strict=True)
    if target.suffix.lower() not in (".dwg", ".dxf"):
        raise ValueError("请选择要重新交付的 DWG 或 DXF。")
    report = target.with_suffix(target.suffix + ".json")
    info = json.loads(report.read_text(encoding="utf8"))
    if not isinstance(info, dict) or not isinstance(info.get("geometry"), dict):
        raise ValueError("绘图报告格式不完整，请选择生成时随图保存的报告。")
    if not info.get("job_sha256"):
        raise ValueError("这份报告没有作业单哈希，无法核对本次作业版本。")
    if (target.suffix.lower() == ".dwg") != (info.get("dwg_readback") is not None):
        raise ValueError("成品 CAD 扩展名与绘图报告记录的交付格式不符。")
    def check_file(path, expected, label):
        with path.open("rb") as file:
            actual = hashlib.file_digest(file, "sha256").hexdigest()
        if actual != expected:
            raise ValueError(f"{label}与绘图报告的 SHA-256 不一致，请核对版本：{path}")
    check_file(source,info["geometry"].get("step_sha256"),"STEP 模型")
    check_file(target,info.get("drawing_sha256"),"成品 CAD")
    job_bytes=job.read_bytes()
    if hashlib.sha256(job_bytes).hexdigest()!=info["job_sha256"]:
        raise ValueError(f"作业单与绘图报告的 SHA-256 不一致，请核对版本：{job}")
    native=[p for p in info["geometry"].get("parts",[]) if p.get("method")=="native_carton"]
    if native:
        specs={spec.get("id",f"P{n}"):spec for n,spec in enumerate(json.loads(job_bytes)["parts"],1)}
        for part in native:
            process=specs.get(part.get("source_job_id",part["id"]),{}).get("process") or {}
            keys=["flat_step","dieline_dxf"] if part.get("dieline_dxf_sha256") or part.get("template_confirmed") else ["flat_step"]
            for key in keys:
                expected=part.get(key+"_sha256")
                filename=process.get(key)
                if not expected or not isinstance(filename,str) or str(process.get(key+"_sha256")).lower()!=expected:
                    raise ValueError(f"{part['id']} 的 {key} 缺少与报告一致的来源记录。")
                check_file(job.resolve().parent/filename,expected,f"{part['id']} 的 {key}")
    return {"drawing": str(target), "report": str(report), "verified": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest="command", required=True)
    inspect = cmds.add_parser("inspect", help="List the model solids and revision digest.")
    inspect.add_argument("step", type=Path)
    inspect.add_argument("--output", type=Path, help="Save inventory to a new JSON file.")
    attachment = cmds.add_parser("prepare-attachment", help="Read a chat model attachment and return its STEP and measured solids.")
    attachment.add_argument("source", type=Path, help="Readable local path of the received ICS, STEP or STP file.")
    attachment.add_argument("work_dir", type=Path, help="Separate working directory for this attachment.")
    auto = cmds.add_parser("auto", help="直接按本次 ICS 或 STEP 的装配和几何自动生成包装核对图。")
    auto.add_argument("source", type=Path)
    auto.add_argument("output", type=Path)
    auto.add_argument("--flat", type=Path, help="可选，同一箱体的原生平展 STEP。")
    auto.add_argument("--acad", help="已安装 AutoCAD Core Console 的路径。")
    auto.add_argument("--oda", help="已安装 ODA File Converter 的路径。")
    draw = cmds.add_parser("build", help="Build one drawing and an adjacent verification report.")
    draw.add_argument("step", type=Path)
    draw.add_argument("job", type=Path)
    draw.add_argument("output", type=Path)
    draw.add_argument("--acad", help="Path to accoreconsole.exe (or set ACCORECONSOLE).")
    draw.add_argument("--oda", help="Path to ODAFileConverter (or set ODA_FILE_CONVERTER).")
    draw.add_argument("--machine-paths", type=Path, metavar="NEW_DIRECTORY",
                      help="Also write local-origin CUT/FOLD-only DXFs for the flat components.")
    verify = cmds.add_parser("verify-delivery", help="重新发送既有成果前核对 STEP、作业单和 CAD 的内容。")
    verify.add_argument("step", type=Path)
    verify.add_argument("job", type=Path)
    verify.add_argument("drawing", type=Path)
    native = cmds.add_parser("export-ics", help="Use CAXA 3D on Windows to export STEP.")
    native.add_argument("source", type=Path)
    native.add_argument("output", type=Path)
    sizes = cmds.add_parser("production-sizes",help="用本机材料表计算本单纸箱生产尺寸与每片下料尺寸。")
    sizes.add_argument("kind",choices=("half_box","full_box","sleeve","top_cap","bottom_cap"))
    sizes.add_argument("material")
    sizes.add_argument("dimensions",nargs=3,type=float,metavar=("L","W","H"))
    sizes.add_argument("--datum",choices=("inner","outer","production","body_inner"),default="inner")
    sizes.add_argument("--body-thickness",type=float)
    profile = cmds.add_parser("title-profile", help="查看或更新后续出图使用的本机图幅信息。",
                              epilog="可用字段：" + "、".join(names[0] for names in FIELDS.values()))
    profile.add_argument("--set", dest="assignments", metavar=("字段","值"), nargs=2, action="append",
                         default=[], help="保存一个字段；可重复使用。")
    profile.add_argument("--clear", dest="removals", metavar="字段", action="append",
                         default=[], help="清空一个已保存的字段；可重复使用。")
    args = parser.parse_args()
    from check_update import notify_update
    notify_update()
    if args.command == "production-sizes":
        from production_sizes import calculate_production, load_production_profile
        computed = calculate_production(load_production_profile(),args.kind,args.material,args.dimensions,
                                        datum=args.datum,body_thickness_mm=args.body_thickness)
        result = {k:computed[k] for k in ("status","reason","production_mm","pieces","stock_warning",
                                          "flap_basis","machine_hold_reasons") if k in computed}
    elif args.command == "auto":
        from auto_job import auto_draw
        result = auto_draw(args)
    elif args.command == "build":
        result = build(args)
    elif args.command == "verify-delivery":
        result = verify_delivery(args.step, args.job, args.drawing)
    elif args.command == "export-ics":
        result = export_ics(args.source, args.output)
    elif args.command == "prepare-attachment":
        result = prepare_attachment(args.source, args.work_dir)
    elif args.command == "title-profile":
        path = profile_path()
        if args.assignments or args.removals:
            values = update_profile(path, args.assignments, args.removals)
        else:
            values = load_profile(path)
        result = {"profile": str(path), "title_values": values}
    else:
        source = step_input(args.step)
        from step_inventory import inventory

        result = inventory(source)
        if args.output:
            if args.output.suffix.lower() != ".json":
                raise ValueError("选件清单应保存为 .json。")
            args.output.parent.mkdir(parents=True, exist_ok=True)
            with args.output.open("x", encoding="utf-8") as file:
                json.dump(result, file, ensure_ascii=False, indent=2)
            result = {"inventory": str(args.output), "solids": len(result["solids"])}
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
