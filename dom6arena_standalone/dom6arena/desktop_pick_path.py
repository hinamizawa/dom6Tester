"""Open a native Windows file or folder chooser from the Web UI."""
import json
import sys
import tkinter as tk
from tkinter import filedialog


def main(kind, folder):
    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        if kind == "turns":
            paths = filedialog.askopenfilenames(parent=root, initialdir=folder, title="追加历史回合文件",
                                                filetypes=[("Dominions 6 回合", "*.trn")])
            print(json.dumps(list(paths)))
            return
        if kind == "turn":
            path = filedialog.askopenfilename(parent=root, initialdir=folder, title="选择历史回合文件",
                                              filetypes=[("Dominions 6 回合", "*.trn")])
        elif kind == "engine":
            path = filedialog.askopenfilename(parent=root, initialdir=folder, title="选择 Dominions 6 游戏程序",
                                              filetypes=[("Windows 程序", "*.exe")])
        else:
            title = {"root": "选择 Dominions 6 存档目录", "library": "选择回合档案目录",
                     "folder": "选择旧版档案目录", "destination": "选择独立游戏数据目录"}.get(kind, "选择测试输出目录")
            path = filedialog.askdirectory(parent=root, initialdir=folder, title=title, mustexist=kind in ("root", "folder"))
        print(path)
    finally:
        root.destroy()


if __name__ == "__main__":
    main(*sys.argv[1:])
