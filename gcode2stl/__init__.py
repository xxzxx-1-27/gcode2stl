"""gcode2stl: Convert 3D printing G-code into watertight solid STL models."""

from .converter import ConvertOptions, ConvertResult, convert_gcode_to_stl

__all__ = ["ConvertOptions", "ConvertResult", "convert_gcode_to_stl"]
__version__ = "0.1.0"
