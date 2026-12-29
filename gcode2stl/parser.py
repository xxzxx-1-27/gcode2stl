"""G-code streaming parser supporting Creality Print, OrcaSlicer, Bambu Studio,
PrusaSlicer, Cura, and generic/uncommented G-code.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional


@dataclass
class Stroke:
    """A continuous extruding polyline within a single layer."""

    points: list[tuple[float, float]]
    widths: list[float]  # length == len(points) - 1
    feature_type: Optional[str] = None


@dataclass
class LayerData:
    """All extruding toolpaths belonging to a single Z layer."""

    index: int
    z: float
    height: float
    strokes: list[Stroke] = field(default_factory=list)


@dataclass
class ParsedGCode:
    """Result of parsing a G-code file."""

    layers: list[LayerData]
    has_type_comments: bool
    filament_diameter: float
    default_layer_height: float
    default_width: float
    metadata: dict[str, Any] = field(default_factory=dict)


_OUTER_WALL_TYPES = {
    "outer wall",
    "overhang wall",
    "external perimeter",
    "overhang perimeter",
    "wall-outer",
    "outer perimeter",
}

_SOLID_BODY_TYPES = {
    "inner wall",
    "internal perimeter",
    "wall-inner",
    "top surface",
    "bottom surface",
    "solid infill",
    "internal solid infill",
    "top solid infill",
    "skin",
    "bridge",
    "internal bridge",
    "bridge infill",
    "gap infill",
    "ironing",
}

_SPARSE_INFILL_TYPES = {
    "sparse infill",
    "internal infill",
    "infill",
    "lightning infill",
    "fill",
}

_EXCLUDED_TYPES = {
    "skirt",
    "brim",
    "support",
    "support interface",
    "support transition",
    "support material",
    "support material interface",
    "prime tower",
    "wipe tower",
    "custom",
    "prime-tower",
}


def normalize_feature_type(raw: str) -> str:
    """Normalize slicer ;TYPE: strings into canonical categories."""
    key = raw.strip().lower()
    if key in _OUTER_WALL_TYPES:
        return "outer_wall"
    if key in _SOLID_BODY_TYPES:
        return "solid_body"
    if key in _SPARSE_INFILL_TYPES:
        return "sparse_infill"
    if key in _EXCLUDED_TYPES or key.startswith(
        ("support", "skirt", "brim", "wipe tower", "prime")
    ):
        return "excluded"
    return "solid_body"


def _discretize_arc(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    i_off: float,
    j_off: float,
    r_val: Optional[float],
    clockwise: bool,
    arc_tol: float,
) -> list[tuple[float, float]]:
    """Discretize a G2/G3 arc into XY points (excluding start, including end)."""
    if r_val is not None and i_off == 0.0 and j_off == 0.0:
        dx = x1 - x0
        dy = y1 - y0
        d = math.hypot(dx, dy)
        if d < 1e-6:
            return [(x1, y1)]
        r = abs(r_val)
        if d > 2.0 * r:
            r = d * 0.5
        h = math.sqrt(max(0.0, r * r - (d * 0.5) ** 2))
        mx, my = (x0 + x1) * 0.5, (y0 + y1) * 0.5
        ux, uy = -dy / d, dx / d
        # Choose center side based on CW/CCW and sign of R
        sign = -1.0 if clockwise else 1.0
        if r_val < 0.0:
            sign = -sign
        cx = mx + sign * h * ux
        cy = my + sign * h * uy
    else:
        cx = x0 + i_off
        cy = y0 + j_off

    rx0 = x0 - cx
    ry0 = y0 - cy
    rx1 = x1 - cx
    ry1 = y1 - cy
    r = math.hypot(rx0, ry0)
    if r < 1e-6:
        return [(x1, y1)]

    a0 = math.atan2(ry0, rx0)
    a1 = math.atan2(ry1, rx1)

    is_full_circle = math.hypot(x1 - x0, y1 - y0) < 1e-5
    if is_full_circle:
        sweep = -2.0 * math.pi if clockwise else 2.0 * math.pi
    else:
        if clockwise:
            sweep = a1 - a0
            if sweep >= 0.0:
                sweep -= 2.0 * math.pi
        else:
            sweep = a1 - a0
            if sweep <= 0.0:
                sweep += 2.0 * math.pi

    if arc_tol <= 0.0 or r <= arc_tol:
        n_segs = 2
    else:
        cos_val = max(-1.0, min(1.0, 1.0 - arc_tol / r))
        dtheta = 2.0 * math.acos(cos_val)
        n_segs = max(2, min(512, math.ceil(abs(sweep) / max(dtheta, 1e-4))))

    pts: list[tuple[float, float]] = []
    for k in range(1, n_segs):
        ang = a0 + sweep * (k / n_segs)
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    pts.append((x1, y1))
    return pts


def parse_gcode(
    path: str | Path,
    arc_tol: float = 0.015,
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> ParsedGCode:
    """Parse a G-code file into per-layer extruding strokes."""
    file_path = Path(path)
    file_size = max(1, file_path.stat().st_size)

    metadata: dict[str, Any] = {}
    filament_diameter = 1.75
    default_layer_height = 0.2
    first_layer_height = 0.2
    default_width = 0.42

    # State machine
    abs_xyz = True
    rel_e = False
    unit_scale = 1.0
    x = 0.0
    y = 0.0
    z = 0.0
    e = 0.0
    max_e = 0.0
    retract_deficit = 0.0
    in_wipe = False
    cur_type: Optional[str] = None
    cur_width: Optional[float] = None  # Persists across ;TYPE: transitions!
    has_type_comments = False
    has_semantic_layers = False
    in_layer = False

    # Semantic layer storage
    layers: list[LayerData] = []
    cur_layer: Optional[LayerData] = None
    pending_z: Optional[float] = None
    pending_height: Optional[float] = None

    # Fallback Z-bucket storage (used only if no semantic layer markers found)
    fallback_buckets: dict[float, list[Stroke]] = {}

    # Active stroke accumulator
    active_pts: list[tuple[float, float]] = []
    active_widths: list[float] = []
    active_type: Optional[str] = None
    active_z: Optional[float] = None

    def flush_stroke() -> None:
        nonlocal active_pts, active_widths, active_type, active_z
        if len(active_pts) < 2:
            active_pts = []
            active_widths = []
            active_type = None
            active_z = None
            return
        stroke = Stroke(
            points=active_pts,
            widths=active_widths,
            feature_type=active_type,
        )
        if has_semantic_layers:
            if cur_layer is not None:
                if cur_layer.z is None and active_z is not None:
                    cur_layer.z = active_z
                cur_layer.strokes.append(stroke)
        else:
            bz = round(active_z if active_z is not None else z, 3)
            fallback_buckets.setdefault(bz, []).append(stroke)
        active_pts = []
        active_widths = []
        active_type = None
        active_z = None

    def start_semantic_layer(layer_z: Optional[float], layer_h: Optional[float]) -> None:
        nonlocal cur_layer, in_layer, has_semantic_layers
        flush_stroke()
        has_semantic_layers = True
        in_layer = True
        idx = len(layers)
        if layer_h is None:
            layer_h = first_layer_height if idx == 0 else default_layer_height
        cur_layer = LayerData(
            index=idx,
            z=layer_z,  # type: ignore[arg-type]
            height=layer_h,
            strokes=[],
        )
        layers.append(cur_layer)

    def _parse_float_after_eq(text: str) -> Optional[float]:
        eq = text.find("=")
        if eq == -1:
            return None
        try:
            return float(text[eq + 1 :].strip().split()[0])
        except (ValueError, IndexError):
            return None

    bytes_read = 0
    last_report_pct = -1

    with file_path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            bytes_read += len(raw_line)
            if progress_cb is not None:
                pct = int((bytes_read * 100) / file_size)
                if pct >= last_report_pct + 5:
                    last_report_pct = pct
                    progress_cb(min(1.0, bytes_read / file_size), f"解析 G-code ({pct}%)")

            line = raw_line.strip()
            if not line:
                continue

            semi = line.find(";")
            if semi != -1:
                comment = line[semi + 1 :].strip()
                code = line[:semi].strip()
            else:
                comment = ""
                code = line

            # Handle comments
            if comment:
                if comment.startswith("TYPE:"):
                    flush_stroke()
                    has_type_comments = True
                    cur_type = normalize_feature_type(comment[5:])
                elif comment.startswith("WIDTH:"):
                    try:
                        w_val = float(comment[6:].strip())
                        if w_val > 0.01:
                            cur_width = w_val
                    except ValueError:
                        pass
                elif comment.startswith("WIPE_START"):
                    flush_stroke()
                    in_wipe = True
                elif comment.startswith("WIPE_END"):
                    in_wipe = False
                elif comment == "LAYER_CHANGE":
                    pending_z = None
                    pending_height = None
                    start_semantic_layer(None, None)
                elif comment.startswith("Z:"):
                    try:
                        z_val = float(comment[2:].strip())
                        pending_z = z_val
                        if cur_layer is not None and cur_layer.z is None:
                            cur_layer.z = z_val
                    except ValueError:
                        pass
                elif comment.startswith("HEIGHT:"):
                    try:
                        h_val = float(comment[7:].strip())
                        pending_height = h_val
                        if cur_layer is not None:
                            cur_layer.height = h_val
                    except ValueError:
                        pass
                elif comment.startswith("LAYER:"):
                    try:
                        layer_num = int(comment[6:].strip())
                        if layer_num >= 0:
                            start_semantic_layer(None, None)
                        else:
                            flush_stroke()
                            in_layer = False
                    except ValueError:
                        pass
                elif comment.startswith("filament_diameter"):
                    v = _parse_float_after_eq(comment)
                    if v and v > 0:
                        filament_diameter = v
                        metadata["filament_diameter"] = v
                elif comment.startswith("layer_height"):
                    v = _parse_float_after_eq(comment)
                    if v and v > 0:
                        default_layer_height = v
                        metadata["layer_height"] = v
                elif comment.startswith("first_layer_height"):
                    v = _parse_float_after_eq(comment)
                    if v and v > 0:
                        first_layer_height = v
                        metadata["first_layer_height"] = v
                elif comment.startswith("outer_wall_line_width"):
                    v = _parse_float_after_eq(comment)
                    if v and v > 0:
                        default_width = v
                        metadata["outer_wall_line_width"] = v
                elif comment.startswith(("MINX", "MAXX", "MINY", "MAXY", "MINZ", "MAXZ")):
                    parts = comment.split("=", 1)
                    if len(parts) == 2:
                        k = parts[0].strip()
                        try:
                            metadata[k] = float(parts[1].strip())
                        except ValueError:
                            pass

            if not code:
                continue

            tokens = code.split()
            cmd = tokens[0].upper()

            if cmd == "G90":
                abs_xyz = True
                continue
            if cmd == "G91":
                abs_xyz = False
                continue
            if cmd == "M82":
                rel_e = False
                continue
            if cmd == "M83":
                rel_e = True
                continue
            if cmd == "G20":
                unit_scale = 25.4
                continue
            if cmd == "G21":
                unit_scale = 1.0
                continue
            if cmd == "G92":
                for tok in tokens[1:]:
                    if not tok:
                        continue
                    axis = tok[0].upper()
                    try:
                        val = float(tok[1:])
                    except ValueError:
                        continue
                    if axis == "X":
                        x = val * unit_scale
                    elif axis == "Y":
                        y = val * unit_scale
                    elif axis == "Z":
                        z = val * unit_scale
                    elif axis == "E":
                        e = val
                        max_e = val
                        retract_deficit = 0.0
                continue

            if cmd not in ("G0", "G1", "G2", "G3"):
                continue

            nx = x
            ny = y
            nz = z
            ne = 0.0 if rel_e else e
            i_off = 0.0
            j_off = 0.0
            r_val: Optional[float] = None
            has_e = False
            has_xy = False

            for tok in tokens[1:]:
                if len(tok) < 2:
                    continue
                axis = tok[0].upper()
                try:
                    val = float(tok[1:])
                except ValueError:
                    continue
                if axis == "X":
                    nx = val * unit_scale if abs_xyz else x + val * unit_scale
                    has_xy = True
                elif axis == "Y":
                    ny = val * unit_scale if abs_xyz else y + val * unit_scale
                    has_xy = True
                elif axis == "Z":
                    nz = val * unit_scale if abs_xyz else z + val * unit_scale
                elif axis == "E":
                    ne = val if rel_e else (val if abs_xyz else e + val)
                    has_e = True
                elif axis == "I":
                    i_off = val * unit_scale
                elif axis == "J":
                    j_off = val * unit_scale
                elif axis == "R":
                    r_val = val * unit_scale

            # Compute effective extrusion
            effective_de = 0.0
            if has_e:
                if rel_e:
                    de = ne
                    if de < 0.0:
                        retract_deficit += -de
                    elif de > 0.0:
                        if retract_deficit > 0.0:
                            if de <= retract_deficit:
                                retract_deficit -= de
                            else:
                                effective_de = de - retract_deficit
                                retract_deficit = 0.0
                        else:
                            effective_de = de
                    e += de
                else:
                    if ne > max_e:
                        effective_de = ne - max_e
                        max_e = ne
                    e = ne

            # If semantic layers are active, ignore pre-layer-0 purge lines
            can_record = (not has_semantic_layers) or in_layer

            if cmd in ("G2", "G3"):
                is_cw = cmd == "G2"
                arc_pts = _discretize_arc(
                    x, y, nx, ny, i_off, j_off, r_val, is_cw, arc_tol
                )
                total_len = 0.0
                px, py = x, y
                for ax, ay in arc_pts:
                    total_len += math.hypot(ax - px, ay - py)
                    px, py = ax, ay

                if (
                    can_record
                    and effective_de > 1e-6
                    and total_len > 1e-6
                    and not in_wipe
                ):
                    if cur_width is not None:
                        w = cur_width
                    else:
                        lh = (
                            cur_layer.height
                            if cur_layer is not None
                            else default_layer_height
                        )
                        vol = effective_de * math.pi * (filament_diameter * 0.5) ** 2
                        w = max(0.15, min(2.0, vol / (total_len * max(0.05, lh))))

                    if (
                        not active_pts
                        or active_type != cur_type
                        or math.hypot(active_pts[-1][0] - x, active_pts[-1][1] - y) > 1e-4
                    ):
                        flush_stroke()
                        active_pts = [(x, y)]
                        active_widths = []
                        active_type = cur_type
                        active_z = nz

                    for ax, ay in arc_pts:
                        active_pts.append((ax, ay))
                        active_widths.append(w)
                else:
                    flush_stroke()
            else:
                seg_len = math.hypot(nx - x, ny - y) if has_xy else 0.0
                if (
                    can_record
                    and effective_de > 1e-6
                    and seg_len > 1e-6
                    and not in_wipe
                ):
                    if cur_width is not None:
                        w = cur_width
                    else:
                        lh = (
                            cur_layer.height
                            if cur_layer is not None
                            else default_layer_height
                        )
                        vol = effective_de * math.pi * (filament_diameter * 0.5) ** 2
                        w = max(0.15, min(2.0, vol / (seg_len * max(0.05, lh))))

                    if (
                        not active_pts
                        or active_type != cur_type
                        or math.hypot(active_pts[-1][0] - x, active_pts[-1][1] - y) > 1e-4
                    ):
                        flush_stroke()
                        active_pts = [(x, y)]
                        active_widths = []
                        active_type = cur_type
                        active_z = nz

                    active_pts.append((nx, ny))
                    active_widths.append(w)
                else:
                    # Travel move or pure Z move or pure retract/unretract
                    if seg_len > 1e-5 or not has_e:
                        flush_stroke()

            x, y, z = nx, ny, nz

    flush_stroke()

    if has_semantic_layers:
        # Filter out empty layers or layers without Z, infer missing Z/heights
        valid_layers: list[LayerData] = []
        for lyr in layers:
            if not lyr.strokes:
                continue
            if lyr.z is None:
                continue
            valid_layers.append(lyr)

        # Infer heights for Cura-style layers where HEIGHT wasn't explicitly set
        for idx, lyr in enumerate(valid_layers):
            lyr.index = idx
            if idx > 0 and lyr.height == default_layer_height:
                dz = lyr.z - valid_layers[idx - 1].z
                if 0.02 <= dz <= 1.5:
                    lyr.height = round(dz, 4)
        final_layers = valid_layers
    else:
        sorted_zs = sorted(fallback_buckets.keys())
        final_layers = []
        for idx, bz in enumerate(sorted_zs):
            strokes = fallback_buckets[bz]
            if not strokes:
                continue
            if idx == 0:
                h = bz if 0.05 <= bz <= 1.0 else default_layer_height
            else:
                dz = bz - sorted_zs[idx - 1]
                h = round(dz, 4) if 0.02 <= dz <= 1.5 else default_layer_height
            final_layers.append(
                LayerData(index=len(final_layers), z=bz, height=h, strokes=strokes)
            )

    return ParsedGCode(
        layers=final_layers,
        has_type_comments=has_type_comments,
        filament_diameter=filament_diameter,
        default_layer_height=default_layer_height,
        default_width=default_width,
        metadata=metadata,
    )
