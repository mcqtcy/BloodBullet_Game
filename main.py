# -*- coding: utf-8 -*-
"""《血弹》启动入口。双击 run.bat 或在本目录执行：python game.py"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from game import main

if __name__ == "__main__":
    main()
