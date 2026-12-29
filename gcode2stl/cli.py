"""Command-line interface for gcode2stl."""

from __future__ import annotations

import argparse
import glob
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from gcode2stl.converter import ConvertOptions, convert_gcode_to_stl
else:
    from .converter import ConvertOptions, convert_gcode_to_stl


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="gcode2stl",
        description="将 3D 打印 G-code 还原为水密实体 STL 模型。",
    )
    p.add_argument(
        "inputs",
        nargs="*",
        help="输入 G-code 文件路径（支持通配符，留空且带 --gui 时启动图形界面）",
    )
    p.add_argument(
        "-o",
        "--output",
        help="输出 STL 文件路径（仅单文件输入时有效；默认与输入文件同目录同名 .stl）",
    )
    p.add_argument(
        "--origin",
        choices=["center", "min", "bed"],
        default="center",
        help="原点对齐模式：center=XY居中Z=0（默认），min=最小角(0,0,0)，bed=保留热床坐标",
    )
    p.add_argument(
        "--mode",
        choices=["auto", "semantic", "fallback"],
        default="auto",
        help="重建模式：auto=自动检测（默认），semantic=强制语义注释，fallback=强制几何路径合并",
    )
    p.add_argument(
        "--no-width-compensation",
        action="store_true",
        help="关闭半线宽尺寸补偿",
    )
    p.add_argument(
        "--width-offset",
        type=float,
        default=0.0,
        help="额外线宽补偿微调（mm，正数外扩，负数内缩，默认 0.0）",
    )
    p.add_argument(
        "--include-supports",
        action="store_true",
        help="保留支撑/裙边/擦料塔（默认过滤）",
    )
    p.add_argument(
        "--merge-tol",
        type=float,
        default=0.02,
        help="连续相同层合并容差（mm，默认 0.02；设为 0 禁用合并）",
    )
    p.add_argument(
        "--arc-tol",
        type=float,
        default=0.015,
        help="G2/G3 圆弧离散最大弦高误差（mm，默认 0.015）",
    )
    p.add_argument(
        "--simplify-tol",
        type=float,
        default=0.005,
        help="2D 轮廓拓扑保形简化容差（mm，默认 0.005；设为 0 禁用）",
    )
    p.add_argument(
        "--smooth-iterations",
        type=int,
        default=0,
        help="可选 Taubin 保体积平滑迭代次数（默认 0 关闭）",
    )
    p.add_argument(
        "--ascii",
        action="store_true",
        help="导出为 ASCII STL（默认 Binary STL）",
    )
    p.add_argument(
        "--keep-purge-line",
        action="store_true",
        help="降级模式下保留首层疑似擦嘴线",
    )
    p.add_argument(
        "--gui",
        action="store_true",
        help="启动桌面图形界面",
    )
    return p


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.gui or not args.inputs:
        from .gui import main as gui_main

        return gui_main()

    expanded: list[Path] = []
    for item in args.inputs:
        matches = glob.glob(item)
        if matches:
            expanded.extend(Path(m) for m in sorted(matches))
        else:
            expanded.append(Path(item))

    if args.output and len(expanded) > 1:
        print("错误：指定多个输入文件时不能使用 -o/--output。", file=sys.stderr)
        return 2

    options = ConvertOptions(
        origin=args.origin,
        mode=args.mode,
        width_compensation=not args.no_width_compensation,
        width_offset=args.width_offset,
        include_supports=args.include_supports,
        merge_tol=args.merge_tol,
        arc_tol=args.arc_tol,
        simplify_tol=args.simplify_tol,
        smooth_iterations=args.smooth_iterations,
        ascii_stl=args.ascii,
        skip_purge_line=not args.keep_purge_line,
    )

    last_stage = ""

    def on_progress(stage: str, ratio: float, msg: str) -> None:
        nonlocal last_stage
        if stage != last_stage or stage == "done":
            print(f"[{int(ratio * 100):3d}%] {msg}")
            last_stage = stage

    exit_code = 0
    for in_file in expanded:
        out_file = Path(args.output) if args.output else None
        try:
            res = convert_gcode_to_stl(
                in_file, out_file, options=options, on_progress=on_progress
            )
            sx, sy, sz = res.size_mm
            print(
                f"完成: {res.output_path}\n"
                f"  模式={res.mode_used} | 层数={res.layer_count} -> 合并体块={res.slab_count}\n"
                f"  顶点={res.vertex_count:,} | 三角面={res.face_count:,}\n"
                f"  尺寸(mm)={sx:.3f} x {sy:.3f} x {sz:.3f} | 体积={res.volume_mm3:.2f} mm^3\n"
                f"  水密={res.is_watertight} | 有效实体={res.is_volume} | 耗时={res.elapsed_sec:.2f}s"
            )
        except Exception as exc:
            print(f"转换失败 ({in_file}): {exc}", file=sys.stderr)
            exit_code = 1

    return exit_code
