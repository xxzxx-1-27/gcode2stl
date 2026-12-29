"""Unit tests for G-code parser."""

from __future__ import annotations

import math
from pathlib import Path

from gcode2stl.parser import normalize_feature_type, parse_gcode


def test_normalize_feature_types() -> None:
    assert normalize_feature_type("Outer wall") == "outer_wall"
    assert normalize_feature_type("Overhang wall") == "outer_wall"
    assert normalize_feature_type("External perimeter") == "outer_wall"
    assert normalize_feature_type("WALL-OUTER") == "outer_wall"
    assert normalize_feature_type("Inner wall") == "solid_body"
    assert normalize_feature_type("Bottom surface") == "solid_body"
    assert normalize_feature_type("Sparse infill") == "sparse_infill"
    assert normalize_feature_type("Support interface") == "excluded"
    assert normalize_feature_type("Brim") == "excluded"


def test_arc_discretization_and_full_circle(tmp_path: Path) -> None:
    gcode = tmp_path / "arc.gcode"
    # Counter-clockwise full circle of radius 5 centered at (10, 10), start/end at (15, 10)
    gcode.write_text(
        "\n".join(
            [
                "G90",
                "M83",
                ";LAYER_CHANGE",
                ";Z:0.2",
                ";HEIGHT:0.2",
                ";TYPE:Outer wall",
                ";WIDTH:0.4",
                "G1 X15.0 Y10.0 Z0.2 F3000",
                "G3 X15.0 Y10.0 I-5.0 J0.0 E1.2",
            ]
        ),
        encoding="utf-8",
    )
    parsed = parse_gcode(gcode, arc_tol=0.01)
    assert len(parsed.layers) == 1
    strokes = parsed.layers[0].strokes
    assert len(strokes) == 1
    pts = strokes[0].points
    assert len(pts) > 20
    # Every point on the discretized circle should lie at radius 5 from (10, 10)
    for px, py in pts:
        assert abs(math.hypot(px - 10.0, py - 10.0) - 5.0) < 1e-6


def test_retract_wipe_zhop_and_persistent_width(tmp_path: Path) -> None:
    gcode = tmp_path / "state.gcode"
    gcode.write_text(
        "\n".join(
            [
                "G90",
                "M83",
                "G1 X0 Y0 E5.0 F1200",  # pre-layer purge line -> must be ignored
                ";LAYER_CHANGE",
                ";Z:0.2",
                ";HEIGHT:0.2",
                ";TYPE:Inner wall",
                ";WIDTH:0.50",
                "G1 X10 Y0 F3000",
                "G1 X20 Y0 E0.5",
                "G1 E-0.8 F2400",
                ";WIPE_START",
                "G1 X22 Y0 E-0.1",
                ";WIPE_END",
                "G1 X30 Y0 Z0.6 F30000",  # Z-hop travel
                "G1 Z0.2",
                "G1 E0.8 F2400",  # unretract (cancels deficit, no extrusion)
                ";TYPE:Outer wall",  # inherits WIDTH:0.50!
                "G1 X40 Y0 E0.5",
            ]
        ),
        encoding="utf-8",
    )
    parsed = parse_gcode(gcode)
    assert len(parsed.layers) == 1
    strokes = parsed.layers[0].strokes
    assert len(strokes) == 2
    assert strokes[0].feature_type == "solid_body"
    assert strokes[0].widths == [0.50]
    assert strokes[1].feature_type == "outer_wall"
    assert strokes[1].widths == [0.50]
    assert strokes[1].points == [(30.0, 0.0), (40.0, 0.0)]


def test_m82_absolute_extrusion_and_fallback_layers(tmp_path: Path) -> None:
    gcode = tmp_path / "m82.gcode"
    gcode.write_text(
        "\n".join(
            [
                "G90",
                "M82",
                "G92 E0",
                "G1 X0 Y0 Z0.2 F3000",
                "G1 X10 Y0 E0.4",
                "G1 X10 Y10 E0.8",
                "G1 E0.2 F2400",  # retract
                "G1 X20 Y20 Z0.6 F6000",  # Z-hop
                "G1 Z0.4",
                "G1 E0.8 F2400",  # unretract to max_e (no new extrusion)
                "G1 X20 Y30 E1.2",
            ]
        ),
        encoding="utf-8",
    )
    parsed = parse_gcode(gcode)
    assert not parsed.has_type_comments
    assert [round(l.z, 2) for l in parsed.layers] == [0.2, 0.4]
    assert len(parsed.layers[0].strokes) == 1
    assert len(parsed.layers[1].strokes) == 1
