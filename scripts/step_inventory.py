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


def _label_text(attr):
    value = attr.Get().ToExtString().strip()
    # Some STEP exporters store Chinese UTF-8 bytes as Latin-1 code points.
    # Decode only reversible sequences that actually recover CJK characters.
    try:
        decoded = value.encode("latin1").decode("utf8")
    except UnicodeError:
        return value
    return decoded if any("\u3400" <= c <= "\u9fff" for c in decoded) else value


def _assembly_paths(tool, bodies, definitions):
    """Match each leaf occurrence to its world placement and its actual assembly ancestors."""
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDF import TDF_Label, TDF_LabelSequence
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_ShapeTool

    identity = TopLoc_Location()

    def placement_key(shape, parent_location):
        local_shape = definitions.FindIndex(shape.Located(identity))
        transform = parent_location.Multiplied(shape.Location()).Transformation()
        matrix = tuple(round(transform.Value(i,j), 8) for i in range(1,4) for j in range(1,5))
        return local_shape, matrix

    occurrences = {}
    for index, body in enumerate(bodies, 1):
        occurrences.setdefault(placement_key(body, identity), []).append(index)
    roots = TDF_LabelSequence()
    tool.GetFreeShapes(roots)
    pending = [(roots.Value(i), identity, (), ()) for i in range(1, roots.Length()+1)]
    paths = {}
    while pending:
        label, location, path, ancestors = pending.pop()
        if any(label.IsEqual(a) for a in ancestors):
            continue
        if XCAFDoc_ShapeTool.IsReference_s(label):
            target = TDF_Label()
            if XCAFDoc_ShapeTool.GetReferredShape_s(label, target):
                placement = location.Multiplied(XCAFDoc_ShapeTool.GetLocation_s(label))
                pending.append((target, placement, path, ancestors + (label,)))
        elif XCAFDoc_ShapeTool.IsAssembly_s(label):
            attr = TDataStd_Name()
            name = _label_text(attr) if label.FindAttribute(TDataStd_Name.GetID_s(), attr) else ""
            branch = path + (name,) if name else path
            components = TDF_LabelSequence()
            XCAFDoc_ShapeTool.GetComponents_s(label, components)
            for i in range(1, components.Length()+1):
                pending.append((components.Value(i), location, branch, ancestors + (label,)))
        else:
            members = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(XCAFDoc_ShapeTool.GetShape_s(label), TopAbs_SOLID, members)
            # A purchased component may be one named STEP product with several solids.
            # Its label identifies their shared parent, not the individual bodies.
            if members.Extent() > 1:
                attr = TDataStd_Name()
                if label.FindAttribute(TDataStd_Name.GetID_s(), attr):
                    parent = _label_text(attr)
                    if parent:
                        path = path + (parent,)
            if not path:
                continue
            for member in members:
                for index in occurrences.get(placement_key(member, location), ()):
                    paths.setdefault(index, set()).add(path)
    return {index: [list(path) for path in sorted(branches)] for index, branches in paths.items()}


def _product_names(assembly_reader, bodies, assembly_paths):
    """Resolve leaf labels against transferred topology, including repeated placements."""
    from OCP.Standard import Standard_Failure
    from OCP.TCollection import TCollection_ExtendedString
    from OCP.TDataStd import TDataStd_Name
    from OCP.TDF import TDF_LabelSequence
    from OCP.TDocStd import TDocStd_Document
    from OCP.TopLoc import TopLoc_Location
    from OCP.XCAFDoc import XCAFDoc_DocumentTool, XCAFDoc_ShapeTool

    identity = TopLoc_Location()
    definitions = TopTools_IndexedMapOfShape()
    by_definition = {}
    for body in bodies:
        definitions.Add(body.Located(identity))
    document = TDocStd_Document(TCollection_ExtendedString("MDTV-XCAF"))
    try:
        if not assembly_reader.Transfer(document):
            return {}
        labels = TDF_LabelSequence()
        tool = XCAFDoc_DocumentTool.ShapeTool_s(document.Main())
        tool.GetShapes(labels)
        for i in range(1, labels.Length() + 1):
            label = labels.Value(i)
            if not XCAFDoc_ShapeTool.IsSimpleShape_s(label):
                continue
            members = TopTools_IndexedMapOfShape()
            TopExp.MapShapes_s(XCAFDoc_ShapeTool.GetShape_s(label), TopAbs_SOLID, members)
            attr = TDataStd_Name()
            name = ""
            if members.Extent() == 1 and label.FindAttribute(TDataStd_Name.GetID_s(), attr):
                name = _label_text(attr)
            for member in members:
                idx = definitions.FindIndex(member.Located(identity))
                if idx:
                    by_definition.setdefault(idx, set()).add(name)
        if assembly_paths is not None:
            assembly_paths.update(_assembly_paths(tool, bodies, definitions))
    except (Standard_Failure, RuntimeError, UnicodeError):
        # Some STEP files transfer usable geometry but lack readable label data.
        return {}
    result = {}
    for index, body in enumerate(bodies, 1):
        names = by_definition.get(definitions.FindIndex(body.Located(identity)), set())
        if len(names) == 1 and "" not in names:
            result[index] = next(iter(names))
    return result


def read_solids(path, references=None, product_names=None, assembly_paths=None):
    with_metadata = product_names is not None or assembly_paths is not None
    if not with_metadata:
        reader = STEPControl_Reader()
    else:
        from OCP.STEPCAFControl import STEPCAFControl_Reader
        assembly_reader = STEPCAFControl_Reader()
        assembly_reader.SetNameMode(True)
        assembly_reader.SetColorMode(False)
        assembly_reader.SetLayerMode(False)
        assembly_reader.SetMatMode(False)
        assembly_reader.SetPropsMode(False)
        reader = assembly_reader.ChangeReader()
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
    if with_metadata:
        names = _product_names(assembly_reader, bodies, assembly_paths)
        if product_names is not None:
            product_names.update(names)
    return list(bodies)


def inventory(step_path):
    step = Path(step_path)
    references, entries, product_names, assembly_paths = [], [], {}, {}
    for i, shape in enumerate(read_solids(step, references, product_names, assembly_paths), 1):
        properties = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, properties)
        entries.append({"solid_index":i, "bbox_mm":_bounds(shape), "volume_mm3":properties.Mass(),
                        "valid":BRepCheck_Analyzer(shape).IsValid()})
        if i in product_names:
            entries[-1]["source_product_name"] = product_names[i]
        if i in assembly_paths:
            entries[-1]["source_assembly_paths"] = assembly_paths[i]
    result = {"step_sha256":digest(step), "units":"mm", "solids":entries}
    if references:
        result["reference_shapes"] = references
    return result
