"""Layer merging and exact 2-manifold watertight 3D meshing via manifold3d."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Optional

import manifold3d
import numpy as np
import shapely
import trimesh
from shapely.geometry import Polygon
from shapely.geometry.base import BaseGeometry
from shapely.geometry.polygon import orient

from .contour import PRECISION_GRID, clean_polygons


@dataclass
class Slab:
    """A vertical prism covering [z_bot, z_top] with constant 2D cross-section."""

    z_bot: float
    z_top: float
    poly: BaseGeometry


def _poly_list(geom: BaseGeometry, min_area: float = 1e-6) -> list[Polygon]:
    if geom is None or geom.is_empty:
        return []
    if isinstance(geom, Polygon):
        return [orient(geom, 1.0)] if geom.area > min_area else []
    if hasattr(geom, "geoms"):
        out: list[Polygon] = []
        for g in geom.geoms:
            out.extend(_poly_list(g, min_area=min_area))
        return out
    return []


def merge_similar_layers(
    layers_2d: list[tuple[float, float, BaseGeometry]],
    merge_tol: float = 0.02,
) -> list[Slab]:
    """Merge consecutive layers with nearly identical 2D cross-sections into slabs."""
    slabs: list[Slab] = []
    for z_bot, z_top, poly in layers_2d:
        if poly is None or poly.is_empty:
            continue
        if slabs and abs(z_bot - slabs[-1].z_top) < 1e-3:
            z_bot = slabs[-1].z_top

        if slabs and abs(slabs[-1].z_top - z_bot) < 1e-6:
            prev = slabs[-1]
            area_tol = max(0.05, 0.002 * max(prev.poly.area, 1.0))
            if (
                prev.poly.hausdorff_distance(poly) <= merge_tol
                and prev.poly.symmetric_difference(poly).area <= area_tol
            ):
                prev.z_top = z_top
                continue

        slabs.append(Slab(z_bot=z_bot, z_top=z_top, poly=poly))
    return slabs


def _extract_manifold_rings(geom: BaseGeometry) -> list[np.ndarray]:
    """Extract oriented 2D rings (without closing point) for manifold3d.CrossSection."""
    rings: list[np.ndarray] = []
    for poly in _poly_list(geom):
        ext = np.asarray(poly.exterior.coords[:-1], dtype=np.float64)
        if len(ext) >= 3:
            rings.append(ext)
        for interior in poly.interiors:
            hole = np.asarray(interior.coords[:-1], dtype=np.float64)
            if len(hole) >= 3:
                rings.append(hole)
    return rings


def build_watertight_mesh(
    slabs: list[Slab],
    progress_cb: Optional[Callable[[float, str], None]] = None,
) -> trimesh.Trimesh:
    """Construct a guaranteed watertight 2-manifold 3D mesh from Slabs."""
    if not slabs:
        return trimesh.Trimesh()

    n_slabs = len(slabs)
    slab_manifolds: list[manifold3d.Manifold] = []

    for k, slab in enumerate(slabs):
        if progress_cb is not None and k % 10 == 0:
            progress_cb(0.5 * (k / max(1, n_slabs)), f"挤出体块 {k + 1}/{n_slabs}")

        h = float(slab.z_top - slab.z_bot)
        if h <= 1e-6:
            continue

        # Tiny vertical overlap with touching next slab eliminates coplanar kissing
        # while keeping total Z height exact (last slab has no extra overlap).
        has_touching_next = (
            k < n_slabs - 1 and abs(slab.z_top - slabs[k + 1].z_bot) < 1e-6
        )
        h_ext = h + 1e-4 if has_touching_next else h

        snapped = clean_polygons(
            shapely.set_precision(slab.poly, grid_size=PRECISION_GRID),
            min_area=1e-6,
        )
        rings = _extract_manifold_rings(snapped)
        if not rings:
            continue

        cs = manifold3d.CrossSection(rings)
        if cs.is_empty():
            continue

        m = manifold3d.Manifold.extrude(cs, h_ext).translate(
            (0.0, 0.0, float(slab.z_bot))
        )
        if not m.is_empty():
            slab_manifolds.append(m)

    if not slab_manifolds:
        return trimesh.Trimesh()

    if progress_cb is not None:
        progress_cb(0.60, f"执行流形布尔合并（{len(slab_manifolds)} 个体块）")

    combined = manifold3d.Manifold.batch_boolean(
        slab_manifolds, manifold3d.OpType.Add
    )
    combined = combined.simplify(1e-4)

    if progress_cb is not None:
        progress_cb(0.90, "提取与校验三维网格")

    mesh_gl = combined.to_mesh()
    verts = np.asarray(mesh_gl.vert_properties[:, :3], dtype=np.float64)
    faces = np.asarray(mesh_gl.tri_verts, dtype=np.int64)
    return trimesh.Trimesh(vertices=verts, faces=faces, process=True)
