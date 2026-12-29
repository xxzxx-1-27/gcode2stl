"""Fast Binary and ASCII STL exporter."""

from __future__ import annotations

from pathlib import Path

import trimesh


def write_stl(mesh: trimesh.Trimesh, path: str | Path, ascii_format: bool = False) -> Path:
    """Write a trimesh.Trimesh to Binary or ASCII STL."""
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    file_type = "stl_ascii" if ascii_format else "stl"
    mesh.export(str(out_path), file_type=file_type)
    return out_path
