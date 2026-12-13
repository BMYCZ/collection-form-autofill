# -*- mode: python ; coding: utf-8 -*-
# PyInstaller 打包配置：onedir（目录版）
#
# 用法：
#   pip install -r requirements.txt
#   pyinstaller auto_fill.spec --noconfirm
#   产物：dist/自动填表/自动填表.exe
#
# 为什么默认用 onedir 而不是 --onefile：
#   --onefile 每次启动都要把约 200MB 内容解压到临时目录，冷启动慢；
#   而且沙箱或安全软件限制临时目录写入时，会直接弹出
#   "Failed to execute script" 或 [PYI-xxxx:ERROR] Could not create temporary directory!
#   onedir 目录版启动 0.5 秒左右，也不依赖临时目录，兼容性最好。
#
# 想改成单文件：把下方 EXE 段落里的 a.binaries / a.datas 从 EXE 挪回，
# 或者直接用命令行：
#   pyinstaller auto_fill.py --onefile --windowed --icon auto_fill.ico --add-data "assets;assets"
from PyInstaller.utils.hooks import collect_submodules

# 核心依赖必须显式声明。
# 教训（v1.0.2）：源码里曾用 __import__("pytesseract") 动态导入，
# PyInstaller 静态分析看不见，而没有任何其它库依赖 pytesseract，
# 于是发布包里整个漏掉，运行时报 ModuleNotFoundError。
# 现在源码已改回静态 import，这里再做一层 hiddenimports 双保险。
hiddenimports = [
    'pyautogui', 'pytesseract', 'cv2', 'pyperclip', 'pygetwindow',
    'pygetwindow._pygetwindow_win', 'numpy',
]
hiddenimports += collect_submodules('pygetwindow')
hiddenimports += collect_submodules('pytesseract')
# 结构化定位用 comtypes 调 UI Automation，它按需加载 COM 类型库
hiddenimports += collect_submodules('comtypes')

# 这些库程序完全用不到，排除掉能显著瘦身（pandas/matplotlib 是被间接依赖拉进来的）
excludes = ['pandas', 'matplotlib', 'IPython', 'lxml', 'jinja2', 'pytest', 'setuptools', 'pip']

APP_NAME = '腾讯文档收集表自动填写工具'

a = Analysis(
    ['auto_fill.py'],
    pathex=[],
    binaries=[],
    datas=[('assets', 'assets')],
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,              # UPX 容易被杀软误报，默认关闭
    console=False,          # 隐藏控制台窗口
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=['auto_fill.ico'],
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)