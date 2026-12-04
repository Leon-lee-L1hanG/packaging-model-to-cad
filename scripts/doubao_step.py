"""Generate a downloadable DXF from a STEP attachment or an existing reviewed job."""
import argparse
import json
from pathlib import Path
import sys

from draw import build


def main():
    parser = argparse.ArgumentParser(description="将本次 STEP/STP 包装模型生成为可下载的 DXF 打样图。")
    parser.add_argument("step", type=Path, help="任务内收到的 .step 或 .stp 附件路径")
    parser.add_argument("job_or_directory", type=Path, help="成果目录；按已有工单重画时在此给出该工单")
    parser.add_argument("destination", type=Path, nargs="?", help="按已有工单重画时指定的成果目录")
    parser.add_argument("--flat", type=Path, help="自动模式可附同版箱体的原生平展 STEP")
    args = parser.parse_args()
    target = (args.destination or args.job_or_directory) / (args.step.stem + "_打样图.dxf")
    if args.destination is None:
        from auto_job import auto_draw
        result = auto_draw(argparse.Namespace(source=args.step, output=target, flat=args.flat, acad=None, oda=None))
    else:
        if args.flat:
            parser.error("已有作业单的平展文件取自该单。")
        result = build(argparse.Namespace(step=args.step, job=args.job_or_directory, output=target, machine_paths=None,
                                          acad=None, oda=None), versioned=True)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
