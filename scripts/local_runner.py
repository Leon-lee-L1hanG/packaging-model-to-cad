"""File-picker workflow for a chat assistant and a local CAD installation."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from draw import build, export_ics, publish, require_new, step_input


ROOT = Path(__file__).resolve().parents[1]


def ready(python):
    probe = ("import sys,cadquery,ezdxf;from importlib.metadata import version;"
             "from pathlib import Path;"
             "req=Path(sys.argv[1]).read_text(encoding='utf8').splitlines();"
             "sys.exit(any(version(k)!=v for k,v in (r.split('==') for r in req if r.strip())))")
    return python.is_file() and subprocess.run(
        [str(python), "-c", probe, str(ROOT / "requirements.txt")],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def runtime():
    current = Path(sys.executable)
    if ready(current):
        return current
    user_dir = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share")
    environment = user_dir / "packaging-model-to-cad" / f"runtime-py{sys.version_info.major}{sys.version_info.minor}"
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if ready(python):
        return python
    print(f"首次运行需要安装 requirements.txt 中的 CAD 库至\n{environment}")
    if input("允许联网安装到此用户目录？[y/N] ").strip().lower() != "y":
        return None
    if not python.is_file():
        subprocess.run([str(current), "-m", "venv", str(environment)], check=True)
    subprocess.run([str(python), "-m", "pip", "install", "-r", str(ROOT/"requirements.txt")], check=True)
    if not ready(python):
        raise RuntimeError("依赖安装后仍无法载入 CAD 库。请核对上方安装日志与 Python 位数。")
    return python


def prepare(source, target):
    """Publish the chat brief and, for a CAXA scene, its reusable STEP together."""
    from step_inventory import inventory

    source, target = Path(source).resolve(), Path(target).resolve()
    require_new(target)
    if target.suffix.lower() != ".txt":
        raise ValueError("清单输出扩展名应为 .txt。")
    target.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=target.parent) as tmp:
        staged = Path(tmp)
        files = []
        if source.suffix.lower() == ".ics":
            step = target.with_suffix(".step")
            require_new(step)
            export_ics(source, staged / "scene.step")
            evidence = inventory(staged / "scene.step")
            files.append((staged / "scene.step", step))
        else:
            step = step_input(source)
            evidence = inventory(step)
        brief = (
            "请帮我根据这份本地实测实体清单整理包装 CAD 作业单。模型留在本机，稍后由本地出图程序读取。\n"
            "请按我确认的零件顺序排列 parts，使用实际 step_sha256 和一基 solid_indices。"
            "外接范围和体积不能单独判定哪个实体是包装件。请先核对我提供的件号、名称、材料、数量、"
            "成型/展开形式、孔槽或剖视需求及有依据的加工参数；会改变出图的歧义请询问。"
            "不要猜测制造上要用的补偿或将未核实的工艺写成已确认。\n"
            "信息足够后，返回一份纯 JSON 的作业单，顶层是 step_sha256 和 parts。每件须有 id、"
            "role（packaging）、solid_indices、name 和 method。请保留 JSON，供我复制或保存为 job.json。\n\n"
            f"本地出图应选择的 STEP 文件名：{step.name}\n\n"
            + json.dumps(evidence, ensure_ascii=False, indent=2)
            + "\n\n" + (ROOT/"references/job.md").read_text(encoding="utf8")
        )
        (staged / "brief.txt").write_text(brief, encoding="utf-8-sig")
        publish([*files, (staged / "brief.txt", target)])
    return step


def read_job(text):
    text = text.strip().lstrip("\ufeff").strip()
    match = re.fullmatch(r"```(?:json)?\s*\n(.*?)\n\s*```", text, re.I | re.S)
    try:
        job = json.loads(match.group(1) if match else text)
    except json.JSONDecodeError as exc:
        raise ValueError(f"请选择或复制豆包返回的完整 JSON 对象（第 {exc.lineno} 行，第 {exc.colno} 列）。") from exc
    if not isinstance(job, dict) or not job.get("step_sha256") or not isinstance(job.get("parts"), list):
        raise ValueError("请使用含 step_sha256 和 parts 的作业单。")
    return job


def generate(step, job_text, target, paths=None, acad=None, oda=None):
    job = read_job(job_text)
    with TemporaryDirectory() as tmp:
        jobfile = Path(tmp)/"job.json"
        jobfile.write_text(json.dumps(job, ensure_ascii=False), encoding="utf8")
        return build(SimpleNamespace(step=Path(step), job=jobfile, output=Path(target),
                                     machine_paths=paths, acad=acad, oda=oda))


def wizard():
    from tkinter import Tk, TclError, filedialog

    root = Tk()
    root.withdraw()
    def choose(**kwargs):
        path = filedialog.askopenfilename(parent=root, **kwargs)
        if not path:
            raise InterruptedError
        return Path(path)

    def save(**kwargs):
        path = filedialog.asksaveasfilename(parent=root, **kwargs)
        if not path:
            raise InterruptedError
        return Path(path)

    try:
        while True:
            print("\n1  选择自己的模型，生成发给豆包的材料清单\n2  使用豆包给出的作业单出图\n3  用内置样例试出图\n0  退出")
            action = input("选择：").strip()
            try:
                if action == "0":
                    return
                if action == "1":
                    source = choose(title="选择模型", filetypes=[("STEP 或 CAXA", "*.step *.stp *.ics")])
                    brief = save(title="保存发给豆包的清单（新文件）", defaultextension=".txt",
                                 initialfile=source.stem+"_给豆包.txt", filetypes=[("文本", "*.txt")])
                    step = prepare(source, brief)
                    print(f"给豆包发送：{brief}\n第二步出图时选择：{step}")
                    continue
                if action == "3":
                    step = ROOT/"examples/fixture.step"
                    job_text = (ROOT/"examples/job.json").read_text(encoding="utf8")
                elif action == "2":
                    step = choose(title="选择生成清单时对应的 STEP", filetypes=[("STEP", "*.step *.stp")])
                    if input("已将完整 JSON 复制到剪贴板请输入 1，按 Enter 选择本地作业单文件：").strip() == "1":
                        job_text = root.clipboard_get()
                    else:
                        jobfile = choose(title="选择豆包的作业单", filetypes=[("作业单", "*.json *.txt")])
                        job_text = jobfile.read_text(encoding="utf-8-sig")
                else:
                    continue
                target = save(title="保存工程图（新文件）", defaultextension=".dxf", initialfile=step.stem+"_打样",
                              filetypes=[("DXF", "*.dxf"), ("DWG", "*.dwg")])
                acad = oda = None
                if target.suffix.lower() == ".dwg" and not (
                        os.getenv("ACCORECONSOLE") or os.getenv("ODA_FILE_CONVERTER")
                        or shutil.which("accoreconsole") or shutil.which("ODAFileConverter")):
                    engine = choose(title="选择已安装的 AutoCAD 或 ODA 转换程序", filetypes=[
                        ("DWG 转换程序", "accoreconsole.exe ODAFileConverter.exe")])
                    if engine.name.lower() == "accoreconsole.exe":
                        acad = engine
                    elif engine.name.lower() == "odafileconverter.exe":
                        oda = engine
                    else:
                        raise ValueError("请选择 accoreconsole.exe 或 ODAFileConverter.exe。")
                machine = input("还要生成单件打样机 DXF？[y/N] ").strip().lower() == "y"
                paths = target.parent / (target.stem+"_机用路径") if machine else None
                result = generate(step, job_text, target, paths, acad, oda)
                print(f"工程图：{result['drawing']}\n校验报告：{result['report']}")
                if paths:
                    print(f"机用路径：{paths}")
            except InterruptedError:
                continue
            except (OSError, ValueError, RuntimeError, TclError, subprocess.SubprocessError) as exc:
                print(f"本次未完成：{exc}")
    finally:
        root.destroy()


if __name__ == "__main__":
    try:
        engine = runtime()
        if engine == Path(sys.executable):
            wizard()
        elif engine:
            sys.exit(subprocess.run([str(engine), "-X", "utf8", str(Path(__file__).resolve())]).returncode)
    except (KeyboardInterrupt, EOFError):
        pass
    except (OSError, RuntimeError, ImportError, subprocess.SubprocessError) as exc:
        sys.exit(str(exc))
