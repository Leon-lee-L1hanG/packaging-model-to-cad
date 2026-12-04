"""Generate the downloadable DXF from a Doubao STEP attachment and its reviewed job."""
import argparse
import json
from pathlib import Path
import sys

from draw import build


def main():
    parser = argparse.ArgumentParser(description="将本次 STEP/STP 包装模型生成为可下载的 DXF 打样图。")
    parser.add_argument("step", type=Path, help="任务内收到的 .step 或 .stp 附件路径")
    parser.add_argument("job", type=Path, help="Agent 根据模型与对话生成的内部作业单")
    parser.add_argument("destination", type=Path, help="本次任务的成果目录")
    args = parser.parse_args()
    if args.step.suffix.lower() not in (".step", ".stp"):
        parser.error("请在豆包任务中附上 .step 或 .stp 包装模型。")
    target = args.destination / (args.step.stem + "_打样图.dxf")
    result = build(argparse.Namespace(step=args.step, job=args.job, output=target, machine_paths=None,
                                      acad=None, oda=None))
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, ValueError) as error:
        sys.exit(str(error))
