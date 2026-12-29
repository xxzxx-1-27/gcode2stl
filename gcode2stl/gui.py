"""Tkinter desktop GUI for gcode2stl."""

from __future__ import annotations

import os
import queue
import subprocess
import sys
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from gcode2stl.converter import ConvertOptions, ConvertResult, convert_gcode_to_stl
else:
    from .converter import ConvertOptions, ConvertResult, convert_gcode_to_stl

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore

    _HAS_DND = True
except ImportError:
    _HAS_DND = False


class GCode2STLApp:
    """Desktop GUI application for converting G-code files to STL."""

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("G-code 转 STL 实体重建工具 (gcode2stl)")
        self.root.geometry("680x540")
        self.root.minsize(620, 500)

        self.msg_queue: queue.Queue[tuple[str, object]] = queue.Queue()
        self.is_running = False
        self.last_output: Path | None = None

        self._build_ui()
        self.root.after(100, self._poll_queue)

    def _build_ui(self) -> None:
        pad = {"padx": 10, "pady": 6}
        main = ttk.Frame(self.root, padding=12)
        main.pack(fill=tk.BOTH, expand=True)

        # File selection section
        file_frame = ttk.LabelFrame(main, text="文件选择", padding=10)
        file_frame.pack(fill=tk.X, **pad)

        ttk.Label(file_frame, text="输入 G-code:").grid(row=0, column=0, sticky=tk.W)
        self.input_var = tk.StringVar()
        self.input_entry = ttk.Entry(file_frame, textvariable=self.input_var)
        self.input_entry.grid(row=0, column=1, sticky=tk.EW, padx=6)
        ttk.Button(file_frame, text="浏览...", command=self._browse_input).grid(
            row=0, column=2
        )

        ttk.Label(file_frame, text="输出 STL:").grid(
            row=1, column=0, sticky=tk.W, pady=(6, 0)
        )
        self.output_var = tk.StringVar()
        ttk.Entry(file_frame, textvariable=self.output_var).grid(
            row=1, column=1, sticky=tk.EW, padx=6, pady=(6, 0)
        )
        ttk.Button(file_frame, text="另存为...", command=self._browse_output).grid(
            row=1, column=2, pady=(6, 0)
        )
        file_frame.columnconfigure(1, weight=1)

        if _HAS_DND:
            self.input_entry.drop_target_register(DND_FILES)  # type: ignore[attr-defined]
            self.input_entry.dnd_bind("<<Drop>>", self._on_drop)  # type: ignore[attr-defined]

        # Options section
        opt_frame = ttk.LabelFrame(main, text="重建参数", padding=10)
        opt_frame.pack(fill=tk.X, **pad)

        ttk.Label(opt_frame, text="原点对齐:").grid(row=0, column=0, sticky=tk.W)
        self.origin_var = tk.StringVar(value="center")
        origin_cb = ttk.Combobox(
            opt_frame,
            textvariable=self.origin_var,
            values=["center", "min", "bed"],
            state="readonly",
            width=12,
        )
        origin_cb.grid(row=0, column=1, sticky=tk.W, padx=(6, 18))

        ttk.Label(opt_frame, text="重建模式:").grid(row=0, column=2, sticky=tk.W)
        self.mode_var = tk.StringVar(value="auto")
        mode_cb = ttk.Combobox(
            opt_frame,
            textvariable=self.mode_var,
            values=["auto", "semantic", "fallback"],
            state="readonly",
            width=12,
        )
        mode_cb.grid(row=0, column=3, sticky=tk.W, padx=(6, 18))

        ttk.Label(opt_frame, text="平滑迭代:").grid(row=0, column=4, sticky=tk.W)
        self.smooth_var = tk.IntVar(value=0)
        ttk.Spinbox(opt_frame, from_=0, to=20, textvariable=self.smooth_var, width=6).grid(
            row=0, column=5, sticky=tk.W, padx=6
        )

        self.width_comp_var = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            opt_frame, text="半线宽尺寸补偿（推荐）", variable=self.width_comp_var
        ).grid(row=1, column=0, columnspan=2, sticky=tk.W, pady=(8, 0))

        self.include_sup_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            opt_frame, text="包含支撑/裙边", variable=self.include_sup_var
        ).grid(row=1, column=2, columnspan=2, sticky=tk.W, pady=(8, 0))

        self.ascii_var = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            opt_frame, text="ASCII STL（默认 Binary）", variable=self.ascii_var
        ).grid(row=1, column=4, columnspan=2, sticky=tk.W, pady=(8, 0))

        # Action & progress bar
        ctrl_frame = ttk.Frame(main)
        ctrl_frame.pack(fill=tk.X, **pad)

        self.run_btn = ttk.Button(
            ctrl_frame, text="开始转换", command=self._start_convert
        )
        self.run_btn.pack(side=tk.LEFT)

        self.open_btn = ttk.Button(
            ctrl_frame,
            text="打开输出文件夹",
            command=self._open_output_dir,
            state=tk.DISABLED,
        )
        self.open_btn.pack(side=tk.LEFT, padx=(8, 0))

        self.status_var = tk.StringVar(value="请选择 G-code 文件")
        ttk.Label(ctrl_frame, textvariable=self.status_var).pack(
            side=tk.RIGHT, padx=4
        )

        self.progress = ttk.Progressbar(main, mode="determinate", maximum=100)
        self.progress.pack(fill=tk.X, padx=10, pady=(0, 8))

        # Log area
        log_frame = ttk.LabelFrame(main, text="转换日志与结果", padding=8)
        log_frame.pack(fill=tk.BOTH, expand=True, **pad)

        self.log_text = tk.Text(log_frame, height=12, state=tk.DISABLED, wrap=tk.WORD)
        scroll = ttk.Scrollbar(log_frame, command=self.log_text.yview)
        self.log_text.configure(yscrollcommand=scroll.set)
        self.log_text.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scroll.pack(side=tk.RIGHT, fill=tk.Y)

    def _log(self, text: str) -> None:
        self.log_text.configure(state=tk.NORMAL)
        self.log_text.insert(tk.END, text + "\n")
        self.log_text.see(tk.END)
        self.log_text.configure(state=tk.DISABLED)

    def _on_drop(self, event: object) -> None:
        raw = str(getattr(event, "data", "")).strip()
        if raw.startswith("{") and raw.endswith("}"):
            raw = raw[1:-1]
        if raw:
            self.input_var.set(raw)
            self.output_var.set(str(Path(raw).with_suffix(".stl")))

    def _browse_input(self) -> None:
        path = filedialog.askopenfilename(
            title="选择 G-code 文件",
            filetypes=[("G-code 文件", "*.gcode *.gco *.g"), ("所有文件", "*.*")],
        )
        if path:
            self.input_var.set(path)
            if not self.output_var.get().strip():
                self.output_var.set(str(Path(path).with_suffix(".stl")))

    def _browse_output(self) -> None:
        path = filedialog.asksaveasfilename(
            title="保存 STL 文件",
            defaultextension=".stl",
            filetypes=[("STL 模型文件", "*.stl"), ("所有文件", "*.*")],
        )
        if path:
            self.output_var.set(path)

    def _open_output_dir(self) -> None:
        if self.last_output is None:
            return
        folder = self.last_output.parent
        if sys.platform == "win32":
            os.startfile(str(folder))  # type: ignore[attr-defined]
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(folder)])
        else:
            subprocess.Popen(["xdg-open", str(folder)])

    def _start_convert(self) -> None:
        if self.is_running:
            return
        in_str = self.input_var.get().strip()
        if not in_str:
            messagebox.showwarning("提示", "请先选择输入 G-code 文件。")
            return
        out_str = self.output_var.get().strip() or str(Path(in_str).with_suffix(".stl"))
        self.output_var.set(out_str)

        options = ConvertOptions(
            origin=self.origin_var.get(),
            mode=self.mode_var.get(),
            width_compensation=self.width_comp_var.get(),
            include_supports=self.include_sup_var.get(),
            smooth_iterations=max(0, int(self.smooth_var.get())),
            ascii_stl=self.ascii_var.get(),
        )

        self.is_running = True
        self.run_btn.configure(state=tk.DISABLED)
        self.open_btn.configure(state=tk.DISABLED)
        self.progress["value"] = 0
        self._log(f"开始转换: {in_str} -> {out_str}")

        worker = threading.Thread(
            target=self._worker,
            args=(in_str, out_str, options),
            daemon=True,
        )
        worker.start()

    def _worker(self, in_str: str, out_str: str, options: ConvertOptions) -> None:
        try:
            res = convert_gcode_to_stl(
                in_str,
                out_str,
                options=options,
                on_progress=lambda stage, ratio, msg: self.msg_queue.put(
                    ("progress", (ratio, msg))
                ),
            )
            self.msg_queue.put(("done", res))
        except Exception as exc:
            self.msg_queue.put(("error", str(exc)))

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self.msg_queue.get_nowait()
                if kind == "progress":
                    ratio, msg = payload  # type: ignore[misc]
                    self.progress["value"] = float(ratio) * 100.0
                    self.status_var.set(str(msg))
                elif kind == "done":
                    res: ConvertResult = payload  # type: ignore[assignment]
                    self.is_running = False
                    self.run_btn.configure(state=tk.NORMAL)
                    self.open_btn.configure(state=tk.NORMAL)
                    self.last_output = res.output_path
                    self.progress["value"] = 100.0
                    self.status_var.set(f"转换完成（{res.elapsed_sec:.2f}s）")
                    sx, sy, sz = res.size_mm
                    self._log(
                        f"转换成功: {res.output_path}\n"
                        f"  模式: {res.mode_used} | 层数: {res.layer_count} -> 合并体块: {res.slab_count}\n"
                        f"  顶点: {res.vertex_count:,} | 三角面: {res.face_count:,}\n"
                        f"  尺寸(mm): {sx:.3f} x {sy:.3f} x {sz:.3f} | 体积: {res.volume_mm3:.2f} mm³\n"
                        f"  水密: {res.is_watertight} | 有效实体: {res.is_volume}\n"
                    )
                    messagebox.showinfo("完成", f"STL 已生成：\n{res.output_path}")
                elif kind == "error":
                    self.is_running = False
                    self.run_btn.configure(state=tk.NORMAL)
                    self.status_var.set("转换失败")
                    self._log(f"错误: {payload}\n")
                    messagebox.showerror("转换失败", str(payload))
        except queue.Empty:
            pass
        self.root.after(100, self._poll_queue)


def main() -> int:
    try:
        root = TkinterDnD.Tk() if _HAS_DND else tk.Tk()  # type: ignore[name-defined]
        GCode2STLApp(root)
        root.mainloop()
        return 0
    except Exception:
        import traceback

        traceback.print_exc()
        if sys.stdin is not None and sys.stdin.isatty():
            input("\n按回车键退出...")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
