"""Mesh post-processing: origin alignment and optional Taubin smoothing."""

from __future__ import annotations

import numpy as np
import trimesh


def apply_origin(mesh: trimesh.Trimesh, origin: str = "center") -> trimesh.Trimesh:
    """Align mesh coordinates according to origin mode ('center', 'min', or 'bed')."""
    if len(mesh.vertices) == 0 or origin == "bed":
        return mesh

    bounds = mesh.bounds  # shape (2, 3): [min, max]
    min_pt, max_pt = bounds[0], bounds[1]

    if origin == "center":
        cx = (min_pt[0] + max_pt[0]) * 0.5
        cy = (min_pt[1] + max_pt[1]) * 0.5
        shift = np.array([-cx, -cy, -min_pt[2]], dtype=np.float64)
        mesh.apply_translation(shift)
    elif origin == "min":
        shift = -min_pt.astype(np.float64)
        mesh.apply_translation(shift)
    else:
        raise ValueError(f"Unsupported origin mode: {origin!r}")

    return mesh


def apply_smoothing(mesh: trimesh.Trimesh, iterations: int = 0) -> trimesh.Trimesh:
    """Apply optional volume-preserving Taubin smoothing."""
    if iterations > 0 and len(mesh.vertices) > 0 and len(mesh.faces) > 0:
        trimesh.smoothing.filter_taubin(mesh, iterations=iterations)
    return mesh
