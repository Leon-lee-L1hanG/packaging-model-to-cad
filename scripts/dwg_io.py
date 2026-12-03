"""Write a DWG with an installed native converter and audit a fresh readback."""
from collections import Counter
from pathlib import Path
import os
import shutil
import subprocess
import tempfile

import ezdxf


def _run(args, working):
    run = subprocess.run(list(map(str, args)), cwd=working, capture_output=True, timeout=300)
    raw = run.stdout + run.stderr
    encoding = "utf-16-le" if raw[:500].count(b"\0") > 12 else "utf-8"
    if run.returncode:
        raise RuntimeError(f"{Path(args[0]).name} ({run.returncode}): " + raw.decode(encoding, "replace")[-700:])


def _convert(source, suffix, stage, acad, oda):
    stage.mkdir()
    if acad:
        src = stage / ("input" + source.suffix)
        shutil.copyfile(source, src)
        target = stage / ("out" + suffix)
        action = '(command "_.SAVEAS" "_2018" "out.dwg")' if suffix == ".dwg" else '(command "_.DXFOUT" "out.dxf" "16")'
        script = stage / "convert.scr"
        script.write_text('(setvar "FILEDIA" 0)\n(setvar "CMDECHO" 0)\n' + action +
                          '\n(command "_.QUIT")\n', encoding="ascii")
        _run([acad, "/i", src, "/s", script], stage)
    elif oda:
        inputs, outputs = stage / "input", stage / "output"
        inputs.mkdir(); outputs.mkdir()
        shutil.copyfile(source, inputs / ("drawing" + source.suffix))
        _run([oda, inputs, outputs, "ACAD2018", suffix[1:].upper(), "0", "1", "*"+source.suffix], stage)
        target = outputs / ("drawing" + suffix)
    else:
        raise ValueError("DWG 需要可用的 AutoCAD Core Console 或 ODA File Converter；也可指定 .dxf 作为交付格式。")
    if not target.is_file() or target.stat().st_size < 128:
        raise ValueError("转换器未生成 " + suffix)
    return target


def displayed_dimension(doc, dimension):
    """Read the actual anonymous block, including the filled arrow inserts."""
    leaves = []

    def walk(items, parent_layer, parent_color, stack):
        for item in items:
            kind = item.dxftype()
            if kind == "POINT":
                continue
            layer = item.dxf.layer if item.dxf.layer != "0" else parent_layer
            table = doc.layers.get(layer)
            color = item.dxf.color
            if item.dxf.hasattr("true_color") or (color == 256 and table.dxf.hasattr("true_color")):
                raise ValueError("尺寸图块检测到固定 RGB 色，请核对红色笔与 ACI 7 文字。")
            if color == 0:
                color = parent_color
            elif color == 256:
                color = abs(table.dxf.color)
            if kind == "INSERT":
                name = item.dxf.name
                if name in stack:
                    raise ValueError("尺寸箭头块存在循环参照。")
                walk(doc.blocks[name], layer, color, stack | {name})
            else:
                is_text = kind in ("TEXT", "MTEXT")
                if color != (7 if is_text else 1):
                    raise ValueError(f"尺寸块内 {kind} 的实际笔色 ACI {color} 不正确。")
                content = ""
                position = ()
                if is_text:
                    content = item.plain_text()
                    anchor = item.get_placement()[1] if kind == "TEXT" else item.dxf.insert
                    position = tuple(round(float(v), 5) for v in anchor)
                leaves.append((kind, color, content, position))

    block = dimension.get_geometry_block()
    if block is None:
        raise ValueError("尺寸缺少可显示的图块。")
    walk(block, dimension.dxf.layer, dimension.dxf.color, set())
    if not any(kind in ("TEXT", "MTEXT") and label for kind, _, label, _ in leaves):
        raise ValueError("尺寸图块内没有可见的数值。")
    return tuple(sorted(leaves))


def _signature(path):
    doc = ezdxf.readfile(path)
    if doc.units != 4 or doc.audit().errors:
        raise ValueError("回读需要毫米单位和有效的 DXF 结构。")
    def vec(point):
        return tuple(round(float(v), 5) for v in point)
    data = Counter()
    for ent in doc.modelspace():
        kind, d = ent.dxftype(), ent.dxf
        layer = doc.layers.get(d.layer)
        color = d.get("color", 256)
        line_type = d.get("linetype","BYLAYER")
        if line_type.upper() == "BYLAYER":
            line_type = layer.dxf.linetype
        base = (kind, d.layer, color if color != 256 else abs(layer.dxf.color), line_type.upper())
        if kind == "LINE":
            spec = (vec(d.start), vec(d.end))
        elif kind in ("ARC", "CIRCLE"):
            spec = (vec(d.center), round(d.radius,5), vec(d.extrusion))
            if kind == "ARC": spec += (round(d.start_angle % 360,5), round(d.end_angle % 360,5))
        elif kind == "ELLIPSE":
            spec = (vec(d.center),vec(d.major_axis),vec(d.extrusion),round(d.ratio,7),round(d.start_param,6),round(d.end_param,6))
        elif kind == "DIMENSION":
            raw = ent.get_measurement()
            style = ent.override()
            spec = (d.dimtype & 7, round(float(raw),5), (d.get("text","") or "<>"), displayed_dimension(doc, ent),
                    tuple(style.get(k) for k in ("dimclrd","dimclre","dimclrt")),
                    tuple((k, vec(d.get(k))) for k in ("defpoint","defpoint2","defpoint3","defpoint4","text_midpoint") if d.get(k) is not None))
        elif kind in ("TEXT","ATTDEF"):
            # Group 10 is a calculated left insertion position on justified TEXT.
            # CAD font metrics may change it when reopening. Compare its controlling
            # justification point (group 11), both points on FIT/ALIGNED text.
            alignment, point, end = ent.get_placement()
            spec = (alignment.name, vec(point), vec(end) if end is not None else (), ent.plain_text(),
                    round(d.height,5), round(d.rotation % 360,5), d.get("tag","") if kind=="ATTDEF" else "")
        elif kind == "MTEXT":
            spec = (vec(d.insert),ent.plain_text(),round(d.char_height,5),d.attachment_point)
        elif kind == "SPLINE":
            spec = (d.degree,tuple(vec(p) for p in ent.control_points),tuple(vec(p) for p in ent.fit_points),
                    tuple(round(float(k),8) for k in ent.knots),tuple(round(float(w),8) for w in ent.weights))
        elif kind == "INSERT":
            spec = (d.name,vec(d.insert),tuple((a.dxf.tag,a.dxf.text) for a in ent.attribs))
        else:
            raise ValueError(f"新增图元 {kind} 需要扩展 DWG 回读校验。")
        data[base + (spec,)] += 1
    return data


def write_dwg(dxf, dwg, acad=None, oda=None):
    if acad and oda:
        raise ValueError("请选择一个 DWG 转换器。")
    if not (acad or oda):
        acad = os.getenv("ACCORECONSOLE") or shutil.which("accoreconsole")
        oda = os.getenv("ODA_FILE_CONVERTER") or shutil.which("ODAFileConverter")
    if acad and Path(acad).is_file():
        acad = str(Path(acad).resolve())
    if oda and Path(oda).is_file():
        oda = str(Path(oda).resolve())
    dwg = Path(dwg)
    if dwg.exists(): raise FileExistsError(dwg)
    with tempfile.TemporaryDirectory() as temp:
        folder=Path(temp)
        native = _convert(Path(dxf), ".dwg", folder/"write", acad, oda)
        if not native.read_bytes()[:6].startswith(b"AC10"): raise ValueError("DWG 文件头无效。")
        readback = _convert(native, ".dxf", folder/"read", acad, oda)
        before, after = _signature(dxf), _signature(readback)
        if before != after:
            raise ValueError("DWG 回读图元不符：" + str(list((before-after).items())[:2]) + " / " + str(list((after-before).items())[:2]))
        with native.open("rb") as src, dwg.open("xb") as dest:
            shutil.copyfileobj(src,dest)
    return {"checked_entities": sum(after.values()), "unit":"mm", "roundtrip":"DWG→DXF"}
