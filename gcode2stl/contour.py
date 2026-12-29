"""2D per-layer solid contour reconstruction and half-width compensation."""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import shapely
from shapely.geometry import LineString, LinearRing, MultiPolygon, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient
from shapely.ops import unary_union
from shapely.validation import make_valid

from .parser import LayerData, Stroke

if TYPE_CHECKING:
    from .converter import ConvertOptions

PRECISION_GRID = 1e-4


def _dist(p0: tuple[float, float], p1: tuple[float, float]) -> float:
    return math.hypot(p1[0] - p0[0], p1[1] - p0[1])


def _polyline_length(pts: list[tuple[float, float]]) -> float:
    total = 0.0
    for i in range(len(pts) - 1):
        total += _dist(pts[i], pts[i + 1])
    return total


def clean_polygons(geom: BaseGeometry, min_area: float = 1e-4) -> BaseGeometry:
    """Extract valid oriented Polygon / MultiPolygon components above min_area."""
    if geom is None or geom.is_empty:
        return MultiPolygon()
    if not geom.is_valid:
        geom = make_valid(geom)
    polys: list[Polygon] = []

    def _collect(g: BaseGeometry) -> None:
        if g.is_empty:
            return
        if isinstance(g, Polygon):
            if g.area > min_area:
                polys.append(orient(g, 1.0))
        elif hasattr(g, "geoms"):
            for sub in g.geoms:
                _collect(sub)

    _collect(geom)
    if not polys:
        return MultiPolygon()
    if len(polys) == 1:
        return polys[0]
    return MultiPolygon(polys)


def _stitch_and_classify_strokes(
    strokes: list[Stroke], default_width: float
) -> tuple[list[tuple[list[tuple[float, float]], list[float]]], list[tuple[list[tuple[float, float]], list[float]]]]:
    """Stitch nearby open strokes and classify into closed loops vs open thin walls."""
    if not strokes:
        return [], []

    all_w = [w for s in strokes for w in s.widths if w > 0.01]
    avg_w = sum(all_w) / len(all_w) if all_w else default_width
    seam_tol = max(0.5, 1.5 * avg_w)
    stitch_tol = max(0.25, 1.0 * avg_w)

    closed_loops: list[tuple[list[tuple[float, float]], list[float]]] = []
    open_chains: list[tuple[list[tuple[float, float]], list[float]]] = []

    for s in strokes:
        pts = list(s.points)
        ws = list(s.widths)
        if len(pts) < 2:
            continue
        if (
            len(pts) >= 4
            and _dist(pts[0], pts[-1]) <= seam_tol
            and _polyline_length(pts) > 2.5 * seam_tol
        ):
            closed_loops.append((pts, ws))
        else:
            open_chains.append((pts, ws))

    # Greedily stitch remaining open chains whose endpoints are within stitch_tol
    merged = True
    while merged and len(open_chains) > 1:
        merged = False
        best_i = -1
        best_j = -1
        best_mode = -1
        best_d = stitch_tol

        n = len(open_chains)
        for i in range(n):
            p_i = open_chains[i][0]
            i_s, i_e = p_i[0], p_i[-1]
            for j in range(i + 1, n):
                p_j = open_chains[j][0]
                j_s, j_e = p_j[0], p_j[-1]
                d0 = _dist(i_e, j_s)
                if d0 <= best_d:
                    best_d, best_i, best_j, best_mode = d0, i, j, 0
                d1 = _dist(i_e, j_e)
                if d1 <= best_d:
                    best_d, best_i, best_j, best_mode = d1, i, j, 1
                d2 = _dist(i_s, j_s)
                if d2 <= best_d:
                    best_d, best_i, best_j, best_mode = d2, i, j, 2
                d3 = _dist(i_s, j_e)
                if d3 <= best_d:
                    best_d, best_j, best_i, best_mode = d3, j, i, 0  # j_e -> i_s

        if best_i != -1:
            pts_a, ws_a = open_chains[best_i]
            pts_b, ws_b = open_chains[best_j]
            if best_mode == 1:
                pts_b = list(reversed(pts_b))
                ws_b = list(reversed(ws_b))
            elif best_mode == 2:
                pts_a = list(reversed(pts_a))
                ws_a = list(reversed(ws_a))

            bridge_w = (ws_a[-1] + ws_b[0]) * 0.5
            if _dist(pts_a[-1], pts_b[0]) < 1e-4:
                new_pts = pts_a + pts_b[1:]
                new_ws = ws_a + ws_b
            else:
                new_pts = pts_a + pts_b
                new_ws = ws_a + [bridge_w] + ws_b

            hi, lo = max(best_i, best_j), min(best_i, best_j)
            open_chains.pop(hi)
            open_chains.pop(lo)
            open_chains.append((new_pts, new_ws))
            merged = True

    remaining_open: list[tuple[list[tuple[float, float]], list[float]]] = []
    for pts, ws in open_chains:
        if (
            len(pts) >= 4
            and _dist(pts[0], pts[-1]) <= seam_tol
            and _polyline_length(pts) > 2.5 * seam_tol
        ):
            closed_loops.append((pts, ws))
        else:
            remaining_open.append((pts, ws))

    return closed_loops, remaining_open


def _buffer_variable_polyline(
    pts: list[tuple[float, float]],
    widths: list[float],
    closed: bool,
    width_offset: float,
) -> list[BaseGeometry]:
    """Buffer a polyline/ring with half-width compensation, preserving sharp corners."""
    if not widths or len(pts) < 2:
        return []

    if closed:
        ring_pts = list(pts)
        ring_ws = list(widths)
        if _dist(ring_pts[0], ring_pts[-1]) > 1e-4:
            ring_ws.append((ring_ws[0] + ring_ws[-1]) * 0.5)
            ring_pts.append(ring_pts[0])
        geom = LinearRing(ring_pts)
    else:
        ring_pts = pts
        ring_ws = widths
        geom = LineString(ring_pts)

    min_w = min(ring_ws)
    max_w = max(ring_ws)
    r_min = max(0.0, min_w * 0.5 + width_offset)

    results: list[BaseGeometry] = []
    if r_min > 1e-4:
        results.append(
            geom.buffer(
                r_min,
                quad_segs=8,
                cap_style="round",
                join_style="mitre",
                mitre_limit=2.0,
            )
        )

    # Handle Arachne variable-width segments wider than min_w
    if max_w - min_w > 0.02:
        n_seg = len(ring_ws)
        i = 0
        while i < n_seg:
            if ring_ws[i] <= min_w + 0.01:
                i += 1
                continue
            j = i + 1
            while j < n_seg and abs(ring_ws[j] - ring_ws[i]) <= 0.02:
                j += 1
            avg_seg_w = sum(ring_ws[i:j]) / (j - i)
            r_seg = max(0.0, avg_seg_w * 0.5 + width_offset)
            if r_seg > r_min + 0.005:
                sub_pts = ring_pts[i : j + 1]
                if len(sub_pts) >= 2:
                    results.append(
                        LineString(sub_pts).buffer(
                            r_seg,
                            quad_segs=8,
                            cap_style="round",
                            join_style="mitre",
                            mitre_limit=2.0,
                        )
                    )
            i = j

    return results


def _buffer_strokes_solid(
    strokes: list[Stroke], width_offset: float
) -> list[BaseGeometry]:
    geoms: list[BaseGeometry] = []
    for s in strokes:
        if len(s.points) < 2:
            continue
        geoms.extend(
            _buffer_variable_polyline(
                s.points, s.widths, closed=False, width_offset=width_offset
            )
        )
    return geoms


def _fill_small_holes(geom: BaseGeometry, max_hole_area: float) -> BaseGeometry:
    if max_hole_area <= 0.0 or geom.is_empty:
        return geom
    polys = [geom] if isinstance(geom, Polygon) else list(geom.geoms)
    fixed: list[Polygon] = []
    for p in polys:
        if not isinstance(p, Polygon):
            continue
        kept_holes = [h for h in p.interiors if Polygon(h).area > max_hole_area]
        fixed.append(Polygon(p.exterior, kept_holes))
    return unary_union(fixed) if fixed else MultiPolygon()


def _finalize_geometry(geom: BaseGeometry, simplify_tol: float) -> BaseGeometry:
    cleaned = clean_polygons(geom)
    if cleaned.is_empty:
        return cleaned
    if simplify_tol > 0.0:
        cleaned = cleaned.simplify(simplify_tol, preserve_topology=True)
    cleaned = shapely.set_precision(cleaned, grid_size=PRECISION_GRID)
    return clean_polygons(cleaned)


def reconstruct_layer_polygon(
    layer: LayerData,
    options: "ConvertOptions",
    use_semantic: bool,
    default_width: float = 0.42,
) -> BaseGeometry:
    """Reconstruct a clean 2D solid Polygon/MultiPolygon for a single layer."""
    if not layer.strokes:
        return MultiPolygon()

    width_offset = options.width_offset if options.width_compensation else -0.5 * default_width

    if use_semantic:
        target_strokes = [
            s for s in layer.strokes if s.feature_type == "outer_wall"
        ]
        if options.include_supports:
            excluded_strokes = [
                s for s in layer.strokes if s.feature_type == "excluded"
            ]
        else:
            excluded_strokes = []

        if not target_strokes:
            # Fallback for bridge-only / solid-top-tip layers without outer_wall
            solid_strokes = [
                s for s in layer.strokes if s.feature_type == "solid_body"
            ]
            if not solid_strokes and not excluded_strokes:
                return MultiPolygon()
            geoms = _buffer_strokes_solid(
                solid_strokes + excluded_strokes,
                options.width_offset if options.width_compensation else 0.0,
            )
            if not geoms:
                return MultiPolygon()
            return _finalize_geometry(unary_union(geoms), options.simplify_tol)

        closed_loops, open_chains = _stitch_and_classify_strokes(
            target_strokes, default_width
        )

        # Even-odd nesting of closed loops for center solid
        loop_polys: list[Polygon] = []
        for pts, _ in closed_loops:
            closed_pts = list(pts)
            if _dist(closed_pts[0], closed_pts[-1]) > 1e-4:
                closed_pts.append(closed_pts[0])
            try:
                p = Polygon(closed_pts)
                if not p.is_valid:
                    p = make_valid(p)
                for sub in (p.geoms if hasattr(p, "geoms") else [p]):
                    if isinstance(sub, Polygon) and sub.area > 1e-4:
                        loop_polys.append(sub)
            except Exception:
                continue

        loop_polys.sort(key=lambda p: p.area, reverse=True)
        center_solid: BaseGeometry = MultiPolygon()
        for p in loop_polys:
            center_solid = center_solid.symmetric_difference(p)

        parts: list[BaseGeometry] = []
        if not center_solid.is_empty:
            parts.append(center_solid)

        if options.width_compensation:
            for pts, ws in closed_loops:
                parts.extend(
                    _buffer_variable_polyline(
                        pts, ws, closed=True, width_offset=options.width_offset
                    )
                )
            for pts, ws in open_chains:
                parts.extend(
                    _buffer_variable_polyline(
                        pts, ws, closed=False, width_offset=options.width_offset
                    )
                )
        else:
            # Keep open thin walls visible even without width compensation
            for pts, ws in open_chains:
                parts.extend(
                    _buffer_variable_polyline(
                        pts, ws, closed=False, width_offset=0.0
                    )
                )

        if excluded_strokes:
            parts.extend(
                _buffer_strokes_solid(
                    excluded_strokes,
                    options.width_offset if options.width_compensation else 0.0,
                )
            )

        if not parts:
            return MultiPolygon()
        solid = unary_union(parts)
        return _finalize_geometry(solid, options.simplify_tol)

    # Fallback geometric reconstruction (no ;TYPE: comments)
    strokes = list(layer.strokes)
    if options.skip_purge_line and layer.index == 0 and len(strokes) > 1:
        # Drop isolated tiny strokes far from main cluster if multiple strokes exist
        lengths = [_polyline_length(s.points) for s in strokes]
        total_len = sum(lengths)
        if total_len > 20.0:
            filtered = [
                s
                for s, ln in zip(strokes, lengths)
                if ln > 2.0 or len(strokes) <= 3
            ]
            if filtered:
                strokes = filtered

    eff_offset = options.width_offset if options.width_compensation else 0.0
    geoms = _buffer_strokes_solid(strokes, eff_offset)
    if not geoms:
        return MultiPolygon()
    solid = unary_union(geoms)
    solid = _fill_small_holes(solid, options.fallback_fill_hole_area)
    return _finalize_geometry(solid, options.simplify_tol)
