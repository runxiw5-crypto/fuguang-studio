"""Runs only when the operator clicks the folder button on this PC."""
from pathlib import Path
import sys
import tkinter as tk
from tkinter import filedialog

window = tk.Tk()
window.withdraw()
window.attributes("-topmost", True)
path = sys.argv[1] if len(sys.argv) > 1 else ""
selected = filedialog.askdirectory(parent=window, title="选择成片总目录 · 确认后每组会自动新建文件夹",
                                   initialdir=path if path and Path(path).is_dir() else str(Path.home()),
                                   mustexist=True)
window.destroy()
sys.stdout.buffer.write(selected.encode("utf-8"))

