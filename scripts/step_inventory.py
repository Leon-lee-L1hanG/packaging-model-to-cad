"""Read a STEP attachment and its exact millimetre inventory with Open CASCADE."""
import hashlib
from pathlib import Path

from OCP.Bnd import Bnd_Box
from OCP.BRepBndLib import BRepBndLib
from OCP.BRepCheck import BRepCheck_Analyzer
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps
from OCP.IFSelect import IFSelect_RetDone
from OCP.STEPControl import STEPControl_Reader
from OCP.TColStd import TColStd_SequenceOfAsciiString
from OCP.TopAbs import TopAbs_COMPOUND, TopAbs_COMPSOLID, TopAbs_SOLID
from OCP.TopExp import TopExp
from OCP.TopoDS import TopoDS_Iterator
from OCP.TopTools import TopTools_IndexedMapOfShape


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _bounds(shape):
    bounds = Bnd_Box()
    BRepBndLib.AddOptimal_s(shape, bounds)
    return list(bounds.Get())


def read_solids(path, references=None):
    reader = STEPControl_Reader()
    if reader.ReadFile(str(path)) != IFSelect_RetDone:
        raise ValueError("STEP 无法读取。")
    length, angle, solid_angle = (TColStd_SequenceOfAsciiString() for _ in range(3))
    reader.FileUnits(length, angle, solid_angle)
    if not length.Length():
        raise ValueError("STEP 未声明长度单位；请在原 CAD 中检查单位并重新导出。")
    reader.SetSystemLengthUnit(1.0)
    count = reader.NbRootsForTransfer()
    if not count or reader.TransferRoots() != count or not reader.NbShapes():
        raise ValueError("STEP 存在不能完整转入的根节点。")
    root = reader.OneShape()

    def visit(shape):
        kind = shape.ShapeType()
        if kind in (TopAbs_COMPOUND, TopAbs_COMPSOLID):
            children = TopoDS_Iterator(shape)
            while children.More():
                visit(children.Value())
                children.Next()
        elif kind != TopAbs_SOLID:
            name = kind.name.removeprefix("TopAbs_").title()
            if references is None:
                raise ValueError(f"STEP 含独立的 {name}；请先 inspect 并核对独立参考几何。")
            references.append({"reference_index":len(references)+1, "topology":name,
                               "bbox_mm":_bounds(shape)})

    visit(root)
    # Both inspection and drawing use exactly this indexed map for solid_indices.
    bodies = TopTools_IndexedMapOfShape()
    TopExp.MapShapes_s(root, TopAbs_SOLID, bodies)
    if not bodies.Extent():
        raise ValueError("STEP 没有三维实体。")
    return list(bodies)


def inventory(step_path):
    step = Path(step_path)
    references, entries = [], []
    for i, shape in enumerate(read_solids(step, references), 1):
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, properties)
        entries.append({"solid_index":i, "bbox_mm":_bounds(shape), "volume_mm3":properties.Mass(),
                        "valid":BRepCheck_Analyzer(shape).IsValid()})
    result = {"step_sha256":digest(step), "units":"mm", "solids":entries}
    if references:
        result["reference_shapes"] = references
    return result
