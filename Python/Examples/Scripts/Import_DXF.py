from robodk import robolink, robomath, robodialogs

from collections import Counter, OrderedDict
import sys
from pathlib import Path

robolink.import_install('ezdxf')  # >= 1.4.1

import ezdxf
from ezdxf import colors, recover, path
from ezdxf.math import Matrix44

DEFAULT_RESOLUTION = 1.0  # mm, for arcs, circles, ellipses, polylines and splines
DEFAULT_LINE_TOLERANCE = 1.0  # mm, for MLINE and HELIX entities

DEFAULT_UNITS = 6  # Units of drawings that do not specify them, see DXF_UNITS_MM (4: millimeters, 6: meters)

# Drawing units ($INSUNITS header variable): name and size in millimeters.
# ezdxf.units.conversion_factor does not support all of them (such as US survey feet).
DXF_UNITS_MM = {
    1: ("inches", 25.4),
    2: ("feet", 304.8),
    3: ("miles", 1609344.0),
    4: ("millimeters", 1.0),
    5: ("centimeters", 10.0),
    6: ("meters", 1000.0),
    7: ("kilometers", 1e6),
    8: ("microinches", 25.4e-6),
    9: ("mils", 0.0254),
    10: ("yards", 914.4),
    11: ("angstroms", 1e-7),
    12: ("nanometers", 1e-6),
    13: ("microns", 1e-3),
    14: ("decimeters", 100.0),
    15: ("decameters", 1e4),
    16: ("hectometers", 1e5),
    17: ("gigameters", 1e12),
    18: ("astronomical units", 1.495978707e14),
    19: ("light years", 9.4607304725808e18),
    20: ("parsecs", 3.0856775814913673e19),
    21: ("US survey feet", 1200000.0 / 3937.0),
    22: ("US survey inches", 100000.0 / 3937.0),
    23: ("US survey yards", 3600000.0 / 3937.0),
    24: ("US survey miles", 5280.0 * 1200000.0 / 3937.0),
}


def get_units_mm(doc):
    """
    Get the drawing units from the $INSUNITS header variable.

    DEFAULT_UNITS is used if the variable is missing, unitless (0) or not valid.

    :param doc: The DXF document.
    :type doc: ezdxf.document.Drawing
    :return: Name of the units and scaling factor to convert to millimeters.
    :rtype: tuple[str, float]
    """
    insunits = doc.header.get('$INSUNITS', 0)
    if insunits in DXF_UNITS_MM:
        return DXF_UNITS_MM[insunits]

    name, factor_mm = DXF_UNITS_MM[DEFAULT_UNITS]
    return f"{name} (default, units not specified)", factor_mm


def _get_layer(doc, name):
    # Return the layer properties, or None if the layer is used but not defined
    return doc.layers.get(name) if name in doc.layers else None


def get_layer_color(doc, name):
    """
    Get the color of a DXF layer.

    :param doc: The DXF document.
    :type doc: ezdxf.document.Drawing
    :param name: Layer name.
    :type name: str
    :return: Color as [r, g, b, a] in the range 0-1, or None to keep the default color of RoboDK
        (undefined layers and color 7, which means black or white depending on the background).
    :rtype: list[float] or None
    """
    layer = _get_layer(doc, name)
    if layer is None:
        return None
    rgb = layer.rgb
    if rgb is None:
        if layer.color == 7 or not 1 <= layer.color <= 255:
            return None
        rgb = colors.aci2rgb(layer.color)
    return [c / 255.0 for c in rgb] + [1.0]


def traverse_entity(layout_or_block, parent_matrix=Matrix44(), factor_mm=1.0, resolution=DEFAULT_RESOLUTION, line_tolerance=DEFAULT_LINE_TOLERANCE, parent_layer=None, skipped=None):
    """
    Recursively traverse a DXF layout or block and extract the visible geometry.

    This function handles nested INSERTs (including arrays), applying cumulative transforms. Supported
    entity types include LINE, ARC, CIRCLE, ELLIPSE, LWPOLYLINE, POLYLINE, SPLINE, MLINE, HELIX and POINT.
    Invisible entities, layers that are off or frozen and the Defpoints layer are skipped.

    :param layout_or_block: DXF layout or block to traverse.
    :type layout_or_block: ezdxf.layouts.Layout or ezdxf.blocks.BlockRecord
    :param parent_matrix: Transformation matrix accumulated from parent INSERTs.
    :type parent_matrix: ezdxf.math.Matrix44
    :param factor_mm: Unit scaling factor to convert to millimeters.
    :type factor_mm: float
    :param resolution: Maximum distance between a curve and its segments, in millimeters.
    :type resolution: float
    :param line_tolerance: Same as resolution, for MLINE and HELIX entities.
    :type line_tolerance: float
    :param parent_layer: Layer of the parent INSERT, used by the entities of a block that are on layer 0.
    :type parent_layer: str or None
    :param skipped: Optional counter, updated with the number of entities skipped by reason.
    :type skipped: collections.Counter or None
    :return: List of tuples with (layer name, list of 3D points).
    :rtype: list[tuple[str, list[list[float]]]]
    """
    entities = []
    if skipped is None:
        skipped = Counter()

    for entity in layout_or_block:
        dxftype = entity.dxftype()

        # Entities on layer 0 inside a block take the layer of the INSERT
        layer = str(entity.dxf.layer)
        if layer == '0' and parent_layer is not None:
            layer = parent_layer

        # An INSERT on a layer that is off only hides its entities on layer 0, a frozen layer hides the whole block
        layer_props = _get_layer(entity.doc, layer)
        is_hidden = layer_props is not None and (layer_props.is_frozen() or (layer_props.is_off() and dxftype != 'INSERT'))
        if entity.dxf.get('invisible', 0) or is_hidden:
            skipped['hidden'] += 1
            continue

        if dxftype != 'INSERT' and layer.lower() == 'defpoints':
            skipped['Defpoints layer'] += 1
            continue

        try:
            if dxftype == 'INSERT':
                block_name = entity.dxf.name
                print(f"INSERT {block_name} at {entity.dxf.insert}, rotation {entity.dxf.rotation}")
                block = entity.doc.blocks.get(block_name)
                if block is None:
                    print(f"Skipped INSERT: block {block_name} not found")
                    skipped['missing block'] += 1
                    continue

                # A single INSERT can be an array of rows and columns
                inserts = list(entity.multi_insert()) if entity.mcount > 1 else [entity]
                for insert in inserts:
                    # Apply the block transformation first (includes the insertion and base points), then the parent
                    m = insert.matrix44() @ parent_matrix
                    entities += traverse_entity(block, m, factor_mm, resolution, line_tolerance, layer, skipped)
                continue

            if dxftype == 'POINT':
                curves = [[parent_matrix.transform(entity.dxf.location)]]

            elif dxftype in ['LINE', 'ARC', 'CIRCLE', 'ELLIPSE', 'LWPOLYLINE', 'POLYLINE', 'SPLINE', 'MLINE', 'HELIX']:
                # MLINE is a group of parallel lines and arcs
                parts = entity.virtual_entities() if dxftype == 'MLINE' else [entity]
                distance = line_tolerance if dxftype in ['MLINE', 'HELIX'] else resolution
                paths = [path.make_path(part).transform(parent_matrix) for part in parts]
                curves = [list(p.flattening(distance=distance / factor_mm, segments=4)) for p in paths]

            else:
                print(f"Skipped unsupported entity {dxftype}")
                skipped[dxftype] += 1
                continue

            for curve in curves:
                if len(curve) > 0:
                    entities.append((layer, [robomath.mult3(v.xyz, factor_mm) for v in curve]))

        except Exception as e:
            print(f"Skipped entity {dxftype}: {e}")
            skipped[dxftype] += 1

    return entities


def merge_connected_curves(curves, tol=0.001):
    """
    Merge open curves that are end-to-end connected within a distance tolerance.

    This detects continuous sequences of curves and joins them into a single curve,
    reversing point order when necessary to ensure smooth joining.
    Closed curves are preserved as-is.

    :param curves: List of curves, each defined by a list of 3D points.
    :type curves: list[list[list[float]]]
    :param tol: Distance tolerance for endpoint matching.
    :type tol: float
    :return: Curves with connected segments merged.
    :rtype: list[list[list[float]]]
    """
    closed_curves = []
    open_curves = []

    # Find closed vs. open forms in individual curves
    for curve in curves:
        if robomath.distance((curve[0])[:3], (curve[-1])[:3]) < tol:
            closed_curves.append(curve)
        else:
            open_curves.append(curve)

    # Find closed forms across multiple segments/curves (permutate)
    merged_curves = []
    while open_curves:
        base = open_curves.pop(0)
        merged = True
        while merged:
            merged = False
            for i, other in enumerate(open_curves):
                s1, e1 = base[0][:3], base[-1][:3]
                s2, e2 = other[0][:3], other[-1][:3]

                if robomath.distance(e1, e2) < tol:
                    base += other[-2::-1]  # reverse
                elif robomath.distance(s1, s2) < tol:
                    base = other[::-1] + base[1:]  # reverse
                elif robomath.distance(s1, e2) < tol:
                    base = other[:-1] + base
                elif robomath.distance(e1, s2) < tol:
                    base += other[1:]
                else:
                    continue

                del open_curves[i]
                merged = True
                break

        merged_curves.append(base)

    return closed_curves + merged_curves


def _is_closed(curve, tol=0.001):
    return robomath.distance(curve[0][:3], curve[-1][:3]) < tol


def _signed_area2d(points):
    xy = _xy_no_dup_last(points)
    a = 0.0
    n = len(xy)
    if n < 3:
        return 0.0
    for i in range(n):
        x1, y1 = xy[i]
        x2, y2 = xy[(i + 1) % n]
        a += x1 * y2 - x2 * y1
    return 0.5 * a  # >0 CCW, <0 CW


def _is_clockwise(points):
    return _signed_area2d(points) < 0.0


def _xy_no_dup_last(points):
    # Return list of (x,y) without duplicating the last point if equal to first
    if len(points) >= 2 and points[0][:2] == points[-1][:2]:
        pts = points[:-1]
    else:
        pts = points
    return [(p[0], p[1]) for p in pts]


def _crossings_x(xy, y):
    # Return the sorted X coordinates where a closed polygon crosses a horizontal line
    xs = []
    for (x1, y1), (x2, y2) in zip(xy, xy[1:] + xy[:1]):
        if (y1 > y) != (y2 > y):
            xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    return sorted(xs)


def _interior_point(points):
    # Return a point (x,y) strictly inside a closed polygon, or None if it is degenerate
    xy = _xy_no_dup_last(points)
    ys = sorted(set(p[1] for p in xy))
    if len(ys) < 2:
        return None

    # Cross the polygon between vertices, where the vertical gap is the largest
    y0, y1 = max(zip(ys, ys[1:]), key=lambda gap: gap[1] - gap[0])
    y = 0.5 * (y0 + y1)
    xs = _crossings_x(xy, y)
    if len(xs) < 2:
        return None
    x0, x1 = max(zip(xs[::2], xs[1::2]), key=lambda span: span[1] - span[0])
    return 0.5 * (x0 + x1), y


def _point_in_polygon(point, points):
    x, y = point
    return sum(1 for xc in _crossings_x(_xy_no_dup_last(points), y) if xc > x) % 2 == 1


def _orient_nested_curves(curves, tol=0.001):
    """
    For closed polygons only.
    Depth 0 (not inside any) -> clockwise.
    Depth 1 -> counterclockwise.
    Depth 2 -> clockwise. And so on.
    """
    # Separate closed from open
    closed = []
    open_curves = []
    for c in curves:
        if _is_closed(c, tol):
            closed.append(c)
        else:
            open_curves.append(c)

    if not closed:
        return curves

    # Build containment depth for each closed polygon. A polygon can only be inside a larger one,
    # so duplicated contours are not nested in each other.
    areas = [abs(_signed_area2d(c)) for c in closed]
    depths = []
    for poly, area in zip(closed, areas):
        depth = 0
        point = _interior_point(poly)
        if point is not None:
            for other, other_area in zip(closed, areas):
                if area < other_area * (1 - 1e-6) and _point_in_polygon(point, other):
                    depth += 1
        depths.append(depth)

    # Reorient based on depth parity
    reoriented_closed = []
    for poly, depth in zip(closed, depths):
        should_be_cw = (depth % 2 == 0)  # even depth
        is_cw = _is_clockwise(poly)
        if should_be_cw != is_cw:
            poly = poly[::-1]
        reoriented_closed.append(poly)

    return reoriented_closed + open_curves


def LoadDXF(file_path=None, merge_continuous_segments=True, resolution=DEFAULT_RESOLUTION, orient_closed_curves=False, create_machining_project=False, merge_layers=None, line_tolerance=DEFAULT_LINE_TOLERANCE):
    """
    Load a DXF file, extract geometry, and import it into RoboDK.

    The geometry is converted to millimeters using the drawing units ($INSUNITS). Drawings
    without units are assumed to be in meters (DEFAULT_UNITS).

    Hidden geometry is not imported and each layer keeps its color.
    This supports recursive block resolution, unit scaling, and optional merging of
    connected segments. Geometry is grouped by DXF layer and imported accordingly.

    :param file_path: Path to the DXF file. If None, prompts the user.
    :type file_path: str or None
    :param merge_continuous_segments: Whether to merge connected curves. If None, user is prompted.
    :type merge_continuous_segments: bool or None
    :param resolution: Maximum distance in millimeters between curves and the lines used to approximate them. If None, the default is used.
    :type resolution: float or None
    :param orient_closed_curves: Make outermost closed curves clockwise and alternate by nesting depth. If None, user is prompted.
    :type orient_closed_curves: bool or None
    :param create_machining_project: Create a Curve Follow Project after importation. If None, user is prompted.
    :type create_machining_project: bool or None
    :param merge_layers: Merge all layers into a single object. If None, user is prompted.
    :type merge_layers: bool or None
    :param line_tolerance: Maximum distance in millimeters between MLINE and HELIX entities and the lines used to approximate them.
    :type line_tolerance: float
    :return: The RoboDK object created from the DXF, a list of objects if there are multiple layers and they are not merged, or None on failure.
    :rtype: robolink.Item or list[robolink.Item] or None
    """
    if not file_path and len(sys.argv) >= 2:
        file_path = sys.argv[1]

    if resolution is None:
        resolution = DEFAULT_RESOLUTION

    # Use default values instead of prompting the user
    skip_input = "-SkipInput" in sys.argv[2:]
    if skip_input:
        merge_continuous_segments = bool(merge_continuous_segments)
        orient_closed_curves = bool(orient_closed_curves)
        create_machining_project = bool(create_machining_project)
        merge_layers = bool(merge_layers)

    if not skip_input and (not file_path or not Path(file_path).is_file()):
        file_path = robodialogs.getOpenFileName(defaultextension='.dxf', filetypes=[('DXF files', '.DXF .dxf')])
        if not file_path:
            return None  # cancelled by the user

    RDK = robolink.Robolink()

    if not file_path or not Path(file_path).is_file():
        print("Invalid file:")
        print(file_path)
        RDK.ShowMessage("Could not open the provided DXF file.\n"
                        "Please check the file path and try again.", not skip_input)
        return None

    RDK.ShowMessage("Loading DXF file: " + file_path, False)

    try:
        doc, auditor = recover.readfile(file_path)
    except (IOError, ezdxf.DXFError) as e:
        print(f"Invalid DXF file: {e}")
        RDK.ShowMessage(f"Could not read the DXF file. The file may be corrupt or it is not a DXF file.\n{file_path}", not skip_input)
        return None

    if auditor.has_errors:
        print(f"The DXF file has {len(auditor.errors)} errors that could not be repaired. Some geometry may be missing.")

    # RoboDK requires millimeters
    units_name, factor_mm = get_units_mm(doc)
    print(f"Drawing units: {units_name}, scale to mm: {factor_mm:g}")

    skipped = Counter()
    entities = traverse_entity(doc.modelspace(), factor_mm=factor_mm, resolution=resolution, line_tolerance=line_tolerance, skipped=skipped)
    layer_curves = OrderedDict()
    for layer, curve in entities:
        layer_curves.setdefault(layer, []).append(curve)

    skipped_info = ""
    if skipped:
        skipped_info = " - Skipped entities: " + ", ".join(f"{count} {reason}" for reason, count in skipped.items())

    if len(layer_curves) == 0:
        RDK.ShowMessage(f"No valid geometry found for: {file_path}{skipped_info}", False)
        return None

    if merge_continuous_segments is None:
        merge_continuous_segments = robodialogs.ShowMessageYesNo("Do you want to merge connected curve segments into continuous contours?\n"
                                                                 "This can help simplify geometry, but it may reverse the direction of some curves.")

    if orient_closed_curves is None:
        orient_closed_curves = robodialogs.ShowMessageYesNo("Do you want to make nested closed curves consistent? Outer clockwise, inner counterclockwise.")

    if create_machining_project is None:
        create_machining_project = robodialogs.ShowMessageYesNo("Do you want to create a Curve Follow Project after import?")

    objects = []
    base_name = Path(file_path).stem
    RDK.Render(False)
    try:
        for layer, curves in layer_curves.items():
            if merge_continuous_segments:
                curves = merge_connected_curves(curves)

            if orient_closed_curves:
                curves = _orient_nested_curves(curves)

            # Import in RoboDK
            items = []
            for curve in curves:
                if len(curve) == 1:
                    items.append(RDK.AddPoints(curve))
                else:
                    items.append(RDK.AddCurve(curve))
                items[-1].setVisible(False)
                items[-1].setVisible(True)  # Force toggle from Object to Curve Object
            dxf = RDK.MergeItems(items)
            dxf.setName(base_name + " - " + layer)
            color = get_layer_color(doc, layer)
            if color is not None:
                dxf.setColor(color)
            dxf.setVisible(False)  # Force toggle from Object to Curve Object
            dxf.setVisible(True)
            objects.append(dxf)
    finally:
        RDK.Render(True)

    if len(objects) > 1:
        if merge_layers is None:
            merge_layers = robodialogs.ShowMessageYesNo("Multiple layers or shapes were imported.\n"
                                                        "Do you want to merge them into a single object in RoboDK?")

        if merge_layers:
            RDK.Render(False)
            try:
                dxf = RDK.MergeItems(objects)
                dxf.setName(base_name)
                objects = [dxf]
            finally:
                RDK.Render(True)

    RDK.ShowMessage(f"Done loading: {file_path} - Units: {units_name}{skipped_info}", False)

    if create_machining_project:
        RDK.Render(False)
        try:
            for obj in objects:
                cfp = RDK.AddMachiningProject(obj.Name())
                cfp.setMachiningParameters(part=obj, params="ReorderAuto=0")
        finally:
            RDK.Render(True)

    return objects[0] if len(objects) == 1 else objects


if __name__ == "__main__":
    LoadDXF(merge_continuous_segments=True, orient_closed_curves=None, create_machining_project=None)
