"""End-to-end orchestration for converting G-code files to STL."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from .contour import reconstruct_layer_polygon
from .mesher import build_watertight_mesh, merge_similar_layers
from .parser import parse_gcode
from .postprocess import apply_origin, apply_smoothing
from .stl_io import write_stl

ProgressCallback = Optional[Callable[[str, float, str], None]]


@dataclass
class ConvertOptions:
    """Configuration options for G-code to STL conversion."""

    origin: str = "center"  # 'center', 'min', 'bed'
    mode: str = "auto"  # 'auto', 'semantic', 'fallback'
    width_compensation: bool = True
    width_offset: float = 0.0
    include_supports: bool = False
    merge_tol: float = 0.02
    arc_tol: float = 0.015
    simplify_tol: float = 0.005
    smooth_iterations: int = 0
    ascii_stl: bool = False
    skip_purge_line: bool = True
    fallback_fill_hole_area: float = 4.0


@dataclass
class ConvertResult:
    """Diagnostics and summary metrics for a completed conversion."""

    output_path: Path
    layer_count: int
    slab_count: int
    vertex_count: int
    face_count: int
    bounds_mm: tuple[tuple[float, float, float], tuple[float, float, float]]
    size_mm: tuple[float, float, float]
    volume_mm3: float
    is_watertight: bool
    is_volume: bool
    mode_used: str
    elapsed_sec: float


def convert_gcode_to_stl(
    input_path: str | Path,
    output_path: Optional[str | Path] = None,
    options: Optional[ConvertOptions] = None,
    on_progress: ProgressCallback = None,
) -> ConvertResult:
    """Convert a G-code file to an STL file and return diagnostics."""
    t0 = time.perf_counter()
    opts = options or ConvertOptions()
    in_path = Path(input_path)
    if not in_path.is_file():
        raise FileNotFoundError(f"G-code file not found: {in_path}")

    out_path = Path(output_path) if output_path is not None else in_path.with_suffix(".stl")

    def report(stage: str, ratio: float, msg: str) -> None:
        if on_progress is not None:
            on_progress(stage, max(0.0, min(1.0, ratio)), msg)

    report("parse", 0.0, "正在解析 G-code...")
    parsed = parse_gcode(
        in_path,
        arc_tol=opts.arc_tol,
        progress_cb=lambda r, m: report("parse", 0.30 * r, m),
    )
    if not parsed.layers:
        raise ValueError("未在 G-code 中检测到有效的挤出层。")

    if opts.mode == "semantic":
        use_semantic = True
    elif opts.mode == "fallback":
        use_semantic = False
    else:
        use_semantic = parsed.has_type_comments

    mode_used = "semantic" if use_semantic else "fallback"

    layers_2d = []
    total_layers = len(parsed.layers)
    for i, layer in enumerate(parsed.layers):
        if i % 10 == 0 or i == total_layers - 1:
            report(
                "contour",
                0.30 + 0.30 * ((i + 1) / total_layers),
                f"重建第 {i + 1}/{total_layers} 层轮廓",
            )
        poly = reconstruct_layer_polygon(
            layer,
            opts,
            use_semantic=use_semantic,
            default_width=parsed.default_width,
        )
        if not poly.is_empty:
            z_top = float(layer.z)
            z_bot = z_top - float(layer.height)
            layers_2d.append((z_bot, z_top, poly))

    if not layers_2d:
        raise ValueError("所有层均未生成有效的 2D 实体轮廓。")

    report("merge", 0.62, "合并相似层...")
    slabs = merge_similar_layers(layers_2d, merge_tol=opts.merge_tol)

    report("mesh", 0.65, f"构网中（{len(slabs)} 个体块）...")
    mesh = build_watertight_mesh(
        slabs,
        progress_cb=lambda r, m: report("mesh", 0.65 + 0.25 * r, m),
    )

    report("postprocess", 0.92, "对齐原点与后处理...")
    apply_smoothing(mesh, iterations=opts.smooth_iterations)
    apply_origin(mesh, origin=opts.origin)

    report("export", 0.96, "导出 STL 文件...")
    write_stl(mesh, out_path, ascii_format=opts.ascii_stl)

    bounds = mesh.bounds
    size = bounds[1] - bounds[0]
    elapsed = time.perf_counter() - t0
    report("done", 1.0, f"转换完成（耗时 {elapsed:.2f}s）")

    return ConvertResult(
        output_path=out_path,
        layer_count=len(parsed.layers),
        slab_count=len(slabs),
        vertex_count=int(len(mesh.vertices)),
        face_count=int(len(mesh.faces)),
        bounds_mm=(
            (float(bounds[0][0]), float(bounds[0][1]), float(bounds[0][2])),
            (float(bounds[1][0]), float(bounds[1][1]), float(bounds[1][2])),
        ),
        size_mm=(float(size[0]), float(size[1]), float(size[2])),
        volume_mm3=float(abs(mesh.volume)) if mesh.is_watertight else 0.0,
        is_watertight=bool(mesh.is_watertight),
        is_volume=bool(mesh.is_volume),
        mode_used=mode_used,
        elapsed_sec=elapsed,
    )
