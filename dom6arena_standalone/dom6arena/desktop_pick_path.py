"""Open a native Windows file or folder chooser from the Web UI."""
import sys
import tkinter as tk
from tkinter import filedialog


def main(kind, folder):
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        if kind == "engine":
            path = filedialog.askopenfilename(parent=root, initialdir=folder, title="选择 Dominions 6 游戏程序",
                                              filetypes=[("Windows 程序", "*.exe")])
        else:
            title = "选择 Dominions 6 存档目录" if kind == "root" else "选择测试输出目录"
            path = filedialog.askdirectory(parent=root, initialdir=folder, title=title, mustexist=kind == "root")
        print(path)
    finally:
        root.destroy()


if __name__ == "__main__":
    main(*sys.argv[1:])
