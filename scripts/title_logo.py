"""Draw the vector wordmark in the upper merged cell of the title block."""
import json
from pathlib import Path


BLOCK_NAME = "UNI_PACKING_TITLE_LOGO"
LAYER = "TITLE_LOGO"
ARTWORK = Path(__file__).resolve().parents[1] / "assets/title-logo.json"


def add_title_logo(space, x, w, h):
    doc = space.doc
    if BLOCK_NAME not in doc.blocks:
        artwork = json.loads(ARTWORK.read_text(encoding="utf-8"))
        doc.layers.new(LAYER, dxfattribs={"color": 7, "linetype": "CONTINUOUS"})
        block = doc.blocks.new(BLOCK_NAME)
        for start, end in artwork["outlines"]:
            block.add_line(start, end, dxfattribs={"color": 7})
        word = artwork["wordmark"]
        block.add_mtext(word["text"], dxfattribs={
            "color": word["aci"], "style": "SHEET_DIM_TEXT", "insert": word["anchor"],
            "char_height": word["char_height"], "width": word["width"],
            "defined_height": word["defined_height"], "attachment_point": word["attachment_point"],
            "line_spacing_factor": word["line_spacing_factor"],
        })
        for fill in artwork["fills"]:
            hatch = block.add_hatch(color=fill["aci"])
            hatch.set_solid_fill(color=fill["aci"], style=0)
            for loop in fill["loops"]:
                path = hatch.paths.add_edge_path(flags=0)
                for start, end in loop:
                    path.add_line(start, end)
    sx, sy = w/297., h/210.
    return space.add_blockref(BLOCK_NAME, (x + 236.*sx, 28.*sy),
                              dxfattribs={"layer": LAYER, "xscale": sx, "yscale": sy, "zscale": sy})


def logo_signature(doc):
    """Compare actual logo geometry and pens after native DWG serialization."""
    block = doc.blocks.get(BLOCK_NAME)
    layer = doc.layers.get(LAYER)
    if (block is None or not block.block.dxf.base_point.is_null or layer.dxf.color != 7
            or layer.is_frozen() or layer.is_off() or not layer.dxf.plot
            or layer.dxf.linetype.upper() != "CONTINUOUS" or layer.dxf.hasattr("true_color")):
        raise ValueError("题签 Logo 的块定义、基点或显示图层无效。")

    def point(v):
        return tuple(round(float(n), 7) for n in v)

    def segment(a, b):
        return tuple(sorted((point(a), point(b))))

    def boundary(path):
        if hasattr(path, "edges"):
            if any(edge.__class__.__name__ != "LineEdge" for edge in path.edges):
                raise ValueError("Logo 填充边界中出现意外的曲线。")
            edges = [segment(edge.start, edge.end) for edge in path.edges]
        else:
            vertices = list(path.vertices)
            if not path.is_closed or any(bulge for _, _, bulge in vertices):
                raise ValueError("Logo 填充轮廓必须由封闭的直边组成。")
            edges = [segment(a[:2], b[:2]) for a, b in zip(vertices, vertices[1:]+vertices[:1])]
        return tuple(sorted(edges))

    signature = []
    for entity in block:
        kind, d = entity.dxftype(), entity.dxf
        if d.layer != "0" or d.invisible or d.hasattr("true_color") or d.linetype.upper() not in ("CONTINUOUS","BYLAYER"):
            raise ValueError("题签 Logo 块图元的图层、可见性或线型异常。")
        if kind == "LINE":
            shape = segment(d.start, d.end)
        elif kind == "HATCH":
            if not d.solid_fill or d.pattern_name.upper() != "SOLID":
                raise ValueError("题签 Logo 的实心填充异常。")
            shape = (d.hatch_style, point(d.elevation), point(d.extrusion), tuple(sorted(boundary(p) for p in entity.paths)))
        elif kind == "MTEXT":
            style = doc.styles.get(d.style)
            shape = (entity.text, point(d.insert), d.attachment_point, round(d.char_height,7),
                     round(d.width,7), d.line_spacing_style, round(d.line_spacing_factor,7),
                     point(entity.get_text_direction()), style.get_extended_font_data(), round(style.dxf.width,7))
        else:
            raise ValueError(f"题签 Logo 块中出现未识别图元 {kind}。")
        signature.append((kind,d.color,shape))
    return tuple(sorted(signature))
