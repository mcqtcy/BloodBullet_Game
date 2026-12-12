# -*- coding: utf-8 -*-
"""《血弹》启动入口。双击 run.bat 或在本目录执行：python game.py"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from game import main

if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        # 启动期失败（缺 pygame、显示环境不可用等）给出可读提示，避免双击后闪退看不到原因
        import traceback
        print("[血弹] 启动失败：%s" % exc)
        traceback.print_exc()
        try:
            input("按回车键退出…")
        except EOFError:
            pass
