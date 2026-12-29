# gcode2stl

将 3D 打印 G-code 还原为**水密（watertight）、尺寸准确的实体 STL 模型**的通用 Python 工具，提供命令行（CLI）与桌面图形界面（Tkinter GUI）。

## 核心特性

- **通用切片格式兼容**：
  - 优先精准解析 Creality Print / OrcaSlicer / Bambu Studio / PrusaSlicer / Cura 的语义注释（`;TYPE:`、`;WIDTH:`、`;HEIGHT:`、`;LAYER_CHANGE` / `;LAYER:`）。
  - 完整支持 `G0/G1` 直线、`G2/G3` 圆弧自适应离散、`M82/M83` 绝对/相对挤出、`G90/G91`、`G92`、回抽/复抽追踪、`;WIPE_START`..`;WIPE_END` 与 `Z-hop` 过滤。
  - 遇到无 `;TYPE:` 注释的通用 G-code 自动降级为几何路径缓冲合并重建。
- **按层实体轮廓重建与半线宽补偿**：
  - 自动拼接 `seam_gap` 接缝断口与悬垂外墙，通过偶奇嵌套求实体截面，并按局部线宽（兼容 Arachne 可变线宽）精确补偿半线宽，保持 90° 尖角。
- **相同层合并与零内部面水密构网**：
  - 自动合并连续等截面直壁层，显著减小三角面数与文件体积。
  - 相邻变截面交界处仅对暴露台阶/悬垂区域构面，通过共形边界细分消除 T 型裂缝，保证导出 STL 100% 水密。
- **双使用形态**：支持命令行批处理与 Tkinter 桌面可视化操作。

## 安装依赖

```powershell
pip install -r requirements.txt
```

## 快速使用

### 1. 桌面图形界面（GUI）

双击 `launch_gui.bat`，或运行：

```powershell
python -m gcode2stl.gui
```

### 2. 命令行（CLI）

```powershell
# 基本用法（默认 XY 居中、底面 Z=0、Binary STL）
python -m gcode2stl input.gcode -o output.stl

# 常用参数示例
python -m gcode2stl input.gcode -o output.stl --origin center --merge-tol 0.02 --arc-tol 0.015

# 批量转换目录下所有 gcode
python -m gcode2stl *.gcode

# 查看全部参数
python -m gcode2stl --help
```

## 运行测试

```powershell
pytest -v
```
