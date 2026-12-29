"""End-to-end reconstruction, watertightness, and dimensional accuracy tests."""

from __future__ import annotations

import math
from pathlib import Path

import trimesh

from gcode2stl.converter import ConvertOptions, convert_gcode_to_stl


def _square_loop_lines(cx: float, cy: float, half_size: float, gap: float = 0.0) -> list[str]:
    x0, x1 = cx - half_size, cx + half_size
    y0, y1 = cy - half_size, cy + half_size
    return [
        f"G1 X{x0:.4f} Y{y0:.4f} F6000",
        f"G1 X{x1:.4f} Y{y0:.4f} E0.5",
        f"G1 X{x1:.4f} Y{y1:.4f} E0.5",
        f"G1 X{x0:.4f} Y{y1:.4f} E0.5",
        f"G1 X{x0:.4f} Y{y0 + gap:.4f} E0.5",
    ]


def test_half_width_compensation_and_hole_accuracy(tmp_path: Path) -> None:
    """20x20 mm square with 10 mm circular hole, 0.4 mm outer wall width."""
    # Centerline of 20x20 outer wall with w=0.4 is at half_size = 10.0 - 0.2 = 9.8
    # Centerline of 10mm hole (R=5.0) with w=0.4 is at r = 5.0 + 0.2 = 5.2
    lines = ["G90", "M83"]
    for layer_idx in range(1, 6):
        z = layer_idx * 0.2
        lines.extend(
            [
                ";LAYER_CHANGE",
                f";Z:{z:.2f}",
                ";HEIGHT:0.2",
                ";TYPE:Outer wall",
                ";WIDTH:0.4",
            ]
        )
        lines.extend(_square_loop_lines(50.0, 50.0, 9.8, gap=0.05))
        lines.extend(
            [
                "G1 X55.2 Y50.0 F6000",
                "G3 X55.2 Y50.0 I-5.2 J0.0 E1.0",
            ]
        )

    gcode_path = tmp_path / "hole_box.gcode"
    stl_path = tmp_path / "hole_box.stl"
    gcode_path.write_text("\n".join(lines), encoding="utf-8")

    res = convert_gcode_to_stl(
        gcode_path,
        stl_path,
        options=ConvertOptions(origin="center", arc_tol=0.005),
    )
    assert res.is_watertight is True
    assert res.is_volume is True
    assert res.slab_count == 1  # All 5 identical layers merged into 1 slab!

    sx, sy, sz = res.size_mm
    assert abs(sx - 20.0) < 0.02
    assert abs(sy - 20.0) < 0.02
    assert abs(sz - 1.0) < 0.01

    expected_vol = (20.0 * 20.0 - math.pi * 5.0 * 5.0) * 1.0
    assert abs(res.volume_mm3 - expected_vol) / expected_vol < 0.01


def test_multilayer_topology_change_watertight(tmp_path: Path) -> None:
    """Solid base (0..0.6) -> hollow with hole (0.6..1.6) -> stepped top (1.6..2.2)."""
    lines = ["G90", "M83"]
    for idx in range(1, 12):
        z = idx * 0.2
        lines.extend(
            [
                ";LAYER_CHANGE",
                f";Z:{z:.2f}",
                ";HEIGHT:0.2",
                ";TYPE:Outer wall",
                ";WIDTH:0.4",
            ]
        )
        if idx <= 3:
            # 20x20 solid
            lines.extend(_square_loop_lines(0.0, 0.0, 9.8))
        elif idx <= 8:
            # 20x20 with 10x10 square hole
            lines.extend(_square_loop_lines(0.0, 0.0, 9.8))
            lines.extend(_square_loop_lines(0.0, 0.0, 5.2))
        else:
            # Stepped narrower 12x12 solid top
            lines.extend(_square_loop_lines(0.0, 0.0, 5.8))

    gcode_path = tmp_path / "stepped.gcode"
    stl_path = tmp_path / "stepped.stl"
    gcode_path.write_text("\n".join(lines), encoding="utf-8")

    res = convert_gcode_to_stl(gcode_path, stl_path)
    assert res.is_watertight is True
    assert res.is_volume is True
    assert res.slab_count == 3

    expected_vol = 400.0 * 0.6 + (400.0 - 100.0) * 1.0 + 144.0 * 0.6
    assert abs(res.volume_mm3 - expected_vol) / expected_vol < 0.01


def test_fallback_uncommented_gcode_and_origins(tmp_path: Path) -> None:
    """Uncommented G-code should reconstruct via geometric buffer fallback."""
    lines = [
        "G90",
        "M83",
        "G1 X10 Y10 Z0.2 F3000",
        "G1 X20 Y10 E0.5",
        "G1 X20 Y20 E0.5",
        "G1 X10 Y20 E0.5",
        "G1 X10 Y10 E0.5",
        "G1 X10 Y10 Z0.4 F3000",
        "G1 X20 Y10 E0.5",
        "G1 X20 Y20 E0.5",
        "G1 X10 Y20 E0.5",
        "G1 X10 Y10 E0.5",
    ]
    gcode_path = tmp_path / "raw.gcode"
    gcode_path.write_text("\n".join(lines), encoding="utf-8")

    for origin in ("center", "min", "bed"):
        stl_path = tmp_path / f"raw_{origin}.stl"
        res = convert_gcode_to_stl(
            gcode_path,
            stl_path,
            options=ConvertOptions(origin=origin, ascii_stl=(origin == "min")),
        )
        assert res.mode_used == "fallback"
        assert res.is_watertight is True
        loaded = trimesh.load(str(stl_path), force="mesh")
        assert loaded.is_watertight is True
        bmin, bmax = loaded.bounds
        if origin == "center":
            assert abs((bmin[0] + bmax[0]) * 0.5) < 1e-4
            assert abs((bmin[1] + bmax[1]) * 0.5) < 1e-4
            assert abs(bmin[2]) < 1e-4
        elif origin == "min":
            assert abs(bmin[0]) < 1e-4 and abs(bmin[1]) < 1e-4 and abs(bmin[2]) < 1e-4
        elif origin == "bed":
            assert bmin[0] > 9.0 and bmin[1] > 9.0
