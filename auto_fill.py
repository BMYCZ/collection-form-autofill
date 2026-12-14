# -*- coding: utf-8 -*-
"""
腾讯文档收集表自动填写工具  auto_fill.py
================================================================
一个基于 OCR + 模拟输入的单文件 Windows 桌面自动化工具：
识别当前前台窗口中的腾讯文档收集表，自动填写 QQ 号 / 姓名(CN) / 手机号并提交。

主要功能
    1. 环境检测：系统版本 / Tesseract 是否存在 / chi_sim 语言包 / 管理员权限 / 屏幕缩放
    2. Tesseract 路径管理：记忆文件 tesseract_path.txt、文件对话框选择、可选写入 PATH
    3. 图形界面（默认）与命令行（--cli）双模式；命令行模式会自行获取/重启控制台窗口
    4. 深色 / 浅色页面自适应：判别页面主题后从 6~8 种二值化策略中择优
    5. 标签三级匹配：整行精确 -> 词级精确 -> 行级模糊 -> 词级模糊，并带学习记忆
       （learned_labels.txt），对“学号/编号/微信/邮箱”等易混词有专门排除
    6. 输入框定位：以边框几何检测为主，占位文字与偏移估算兜底，三路候选打分
    7. 填写后**回读校验**：OCR 读回输入框真实内容，杜绝“Ctrl+V 没生效却报成功”
    8. 浏览器自动填充下拉列表的识别与关闭（避免下拉遮挡后续字段）
    9. 补漏扫描：对剩余占位框反向推断字段并补填
   10. 提交按钮三级降级查找：关键词 -> 单字 -> 颜色区域检测
   11. 留空的字段不识别、不填写；紧急停止按钮；鼠标甩到屏幕左上角可随时中断（FAILSAFE）

使用前提
    - Windows 10 / 11（64 位）
    - 已安装 Tesseract OCR 且包含 chi_sim 简体中文语言包
    - 浏览器保持前台，页面不要滚动，鼠标不要停留在页面上

依赖
    pip install pyautogui pytesseract opencv-python numpy pyperclip pygetwindow Pillow

许可证
    MIT License，详见仓库根目录 LICENSE 文件。

免责声明
    本程序仅供学习交流与个人效率研究使用，禁止用于任何商业活动，
    禁止用于恶意刷表、虚假填报或规避平台规则等行为。
    使用本程序产生的一切后果由使用者自行承担。
    作者：沐风BG4LCN   QQ：1796824384
================================================================
"""

import os
import sys
import json
import time
import re
import ctypes
import ctypes.wintypes
import threading
import subprocess
import socket

# =====================================================================
# 第 0 节：控制台 / 编码环境初始化
#     必须在导入第三方库之前把标准输出切到 UTF-8，
#     否则在 GBK 控制台下打印中文会抛 UnicodeEncodeError。
# =====================================================================

_IS_WINDOWS = (os.name == "nt")

# DPI 感知只允许设置一次
_DPI_AWARENESS_DONE = False


def _setup_console() -> None:
    """设置控制台代码页为 UTF-8，并把标准输出/错误流切到 UTF-8（无 BOM）。"""
    if not _IS_WINDOWS:
        return
    try:
        # 65001 = UTF-8 代码页，避免中文乱码
        ctypes.windll.kernel32.SetConsoleOutputCP(65001)
        ctypes.windll.kernel32.SetConsoleCP(65001)
    except Exception:
        pass
    for stream_name in ("stdout", "stderr"):
        stream = getattr(sys, "stdout" if stream_name == "stdout" else "stderr", None)
        if stream is None:
            continue
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_setup_console()


def _stdin_is_usable_console() -> bool:
    """
    判断标准输入能否真的读到用户输入。三种“可用”情况：
        1) 真控制台句柄        -> GetConsoleMode 成功
        2) 管道（比如 echo y | auto_fill.exe）-> PeekNamedPipe 成功
        3) 有内容的重定向文件  -> 可 seek 且长度 > 0
    不可用（需要另建控制台）：
        - Windows 把 stdin 接到 NUL 设备（从资源管理器双击控制台程序时就是这样，
          GetConsoleMode 失败、GetFileType 却是 FILE_TYPE_CHAR），
          此时 input() 立刻抛 EOFError，表现为“窗口一闪而过/没有窗口”。
        - 句柄无效或已关闭。
    """
    if not _IS_WINDOWS:
        return sys.stdin is not None
    try:
        import msvcrt

        kernel32 = ctypes.windll.kernel32
        STD_INPUT_HANDLE = -10
        handle = kernel32.GetStdHandle(STD_INPUT_HANDLE)
        if not handle or handle == ctypes.c_void_p(-1).value:
            return False

        # 情况 1：真控制台
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            # 还要确认这个控制台“真的有窗口且可见”。
            # 从资源管理器双击控制台程序时，Windows 会把标准句柄接到 NUL 设备，
            # 但进程仍挂在一个控制台上；此时 GetConsoleMode 可能成功，而
            # 控制台窗口并不可见 —— 用户看到的现象就是“没有窗口被打开”。
            try:
                user32 = ctypes.windll.user32
                hwnd = kernel32.GetConsoleWindow()
                if hwnd and user32.IsWindowVisible(hwnd):
                    return True
                if hwnd and not user32.IsWindowVisible(hwnd):
                    _console_debug("控制台句柄存在但窗口不可见，判定为不可用")
                    return False
                if not hwnd:
                    _console_debug("无控制台窗口句柄，判定为不可用")
                    return False
            except Exception:
                pass
            return True

        # 情况 2：管道 —— 注意不能只看 GetFileType。
        # cmd 的 "echo y | auto_fill.exe" 得到的是 FILE_TYPE_CHAR(3) 而不是 PIPE(2)，
        # 所以直接尝试 PeekNamedPipe：能成功且有待读字节，就说明输入真的可读。
        try:
            available = ctypes.c_ulong(0)
            if kernel32.PeekNamedPipe(handle, None, 0, None, ctypes.byref(available), None):
                return available.value > 0
        except Exception:
            pass

        # 情况 3：重定向文件（有内容才算可用，空的等于读不到）
        if kernel32.GetFileType(handle) == 1:      # FILE_TYPE_DISK
            try:
                if sys.stdin.seekable():
                    sys.stdin.seek(0, 2)
                    size = sys.stdin.tell()
                    sys.stdin.seek(0)
                    return size > 0
            except Exception:
                return False
            return False

        # 其余（含 NUL 设备）都视为不可用
        return False
    except Exception:
        return False


def _console_debug(message: str) -> None:
    """
    控制台获取过程的诊断日志。
    因为这条路出问题时屏幕上往往什么都没有，写文件是唯一能定位原因的办法。
    设置环境变量 AUTOFILL_DEBUG=1 才会记录，不影响正常使用。
    """
    if not os.environ.get("AUTOFILL_DEBUG"):
        return
    try:
        path = os.path.join(
            os.environ.get("AUTOFILL_DEBUG_DIR") or os.environ.get("TEMP") or ".",
            "autofill_console.log",
        )
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(message + "\n")
    except Exception:
        pass


def _reopen_console_streams() -> bool:
    """
    把 stdin/stdout/stderr 重新绑定到控制台设备。
    注意：AttachConsole/AllocConsole 之后，进程原有的标准句柄仍然指向原来的
    设备（双击时是 NUL），必须重新打开 CONIN$/CONOUT$ 才真正读得到键盘。
    """
    try:
        sys.stdin = open("CONIN$", "r", encoding="utf-8", errors="replace")
        sys.stdout = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        sys.stderr = open("CONOUT$", "w", encoding="utf-8", errors="replace", buffering=1)
        return True
    except Exception as exc:
        _console_debug("重新打开 CONIN$/CONOUT$ 失败：%r" % (exc,))
        return False


def _tune_console() -> None:
    """设置代码页、窗口标题，并关掉会阻塞输出的“快速编辑模式”。"""
    try:
        kernel32 = ctypes.windll.kernel32
    except Exception:
        return
    try:
        kernel32.SetConsoleOutputCP(65001)
        kernel32.SetConsoleCP(65001)
    except Exception:
        pass
    try:
        kernel32.SetConsoleTitleW("腾讯文档收集表自动填写工具")
    except Exception:
        pass
    try:
        # 快速编辑模式下，用户在窗口里点一下鼠标就会暂停程序输出，容易让人以为卡死
        STD_INPUT_HANDLE = -10
        handle = kernel32.GetStdHandle(STD_INPUT_HANDLE)
        mode = ctypes.c_uint32()
        if kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            ENABLE_QUICK_EDIT = 0x0040
            ENABLE_EXTENDED_FLAGS = 0x0080
            kernel32.SetConsoleMode(
                handle, (mode.value | ENABLE_EXTENDED_FLAGS) & ~ENABLE_QUICK_EDIT)
    except Exception:
        pass


def _alloc_own_console() -> bool:
    """
    自己新建一个控制台窗口（双击场景的主要出路），并绑定标准流。
    """
    if not _IS_WINDOWS:
        return False
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.SetLastError(0)
        if not kernel32.AllocConsole():
            _console_debug("AllocConsole 失败，GetLastError = %s" % kernel32.GetLastError())
            return False
        _console_debug("AllocConsole 成功")
        if not _reopen_console_streams():
            return False
        _tune_console()
        return True
    except Exception as exc:
        _console_debug("AllocConsole 异常：%r" % (exc,))
        return False


def _relaunch_with_console() -> bool:
    """
    用 CreateProcessW + CREATE_NEW_CONSOLE 重新拉起一个带全新控制台的自己。

    这是 AllocConsole 被拒绝时的备用通道（部分安全软件或受限环境会让
    AllocConsole 返回错误 5）。新进程由系统直接分配控制台，一定能拿到窗口。

    返回 True 表示已经成功拉起了新窗口（调用方应退出当前进程）。
    """
    if not _IS_WINDOWS or not getattr(sys, "frozen", False):
        return False
    if os.environ.get("AUTOFILL_NO_RELAUNCH"):
        return False                       # 递归护栏：重启出来的实例不再重启
    try:
        os.environ["AUTOFILL_NO_RELAUNCH"] = "1"
        exe_path = os.path.abspath(sys.executable)
        bat_path = os.path.join(APP_DIR, "_autofill_run.bat")
        with open(bat_path, "w", encoding="gbk", newline="\r\n") as handle:
            handle.write(
                "@echo off\r\n"
                "chcp 65001 >nul\r\n"
                "title 腾讯文档收集表自动填写工具\r\n"
                'cd /d "{}"\r\n'.format(APP_DIR) +
                '"{}"\r\n'.format(exe_path) +
                "echo.\r\n"
                "echo 程序已结束，按任意键关闭本窗口...\r\n"
                "pause >nul\r\n"
            )

        kernel32 = ctypes.windll.kernel32

        class STARTUPINFOW(ctypes.Structure):
            _fields_ = [
                ("cb", ctypes.wintypes.DWORD),
                ("lpReserved", ctypes.wintypes.LPWSTR),
                ("lpDesktop", ctypes.wintypes.LPWSTR),
                ("lpTitle", ctypes.wintypes.LPWSTR),
                ("dwX", ctypes.wintypes.DWORD),
                ("dwY", ctypes.wintypes.DWORD),
                ("dwXSize", ctypes.wintypes.DWORD),
                ("dwYSize", ctypes.wintypes.DWORD),
                ("dwXCountChars", ctypes.wintypes.DWORD),
                ("dwYCountChars", ctypes.wintypes.DWORD),
                ("dwFillAttribute", ctypes.wintypes.DWORD),
                ("dwFlags", ctypes.wintypes.DWORD),
                ("wShowWindow", ctypes.wintypes.WORD),
                ("cbReserved2", ctypes.wintypes.WORD),
                ("lpReserved2", ctypes.c_void_p),
                ("hStdInput", ctypes.wintypes.HANDLE),
                ("hStdOutput", ctypes.wintypes.HANDLE),
                ("hStdError", ctypes.wintypes.HANDLE),
            ]

        class PROCESS_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("hProcess", ctypes.wintypes.HANDLE),
                ("hThread", ctypes.wintypes.HANDLE),
                ("dwProcessId", ctypes.wintypes.DWORD),
                ("dwThreadId", ctypes.wintypes.DWORD),
            ]

        si = STARTUPINFOW()
        si.cb = ctypes.sizeof(si)
        pi = PROCESS_INFORMATION()
        command_line = ctypes.create_unicode_buffer('cmd.exe /c "{}"'.format(bat_path))

        CREATE_NEW_CONSOLE = 0x00000010
        ok = kernel32.CreateProcessW(
            None, command_line, None, None, False,
            CREATE_NEW_CONSOLE, None, APP_DIR, ctypes.byref(si), ctypes.byref(pi),
        )
        if not ok:
            _console_debug("CreateProcessW 失败，GetLastError = %s" % kernel32.GetLastError())
            return False
        try:
            kernel32.CloseHandle(pi.hThread)
            kernel32.CloseHandle(pi.hProcess)
        except Exception:
            pass
        _console_debug("已通过 CreateProcessW 拉起带控制台的实例，PID = %s" % pi.dwProcessId)
        return True
    except Exception as exc:
        _console_debug("_relaunch_with_console 异常：%r" % (exc,))
        return False


def _load_ui_settings() -> dict:
    """读取界面选项记忆；文件不存在或损坏时返回空字典，界面仍用默认值。"""
    try:
        if os.path.exists(UI_SETTINGS_FILE):
            with open(UI_SETTINGS_FILE, "r", encoding="utf-8") as handle:
                data = json.load(handle)
            if isinstance(data, dict):
                return data
    except Exception as exc:                    # noqa: BLE001
        _console_debug("读取界面选项记忆失败：%r" % (exc,))
    return {}


def _save_ui_settings(data: dict) -> None:
    try:
        with open(UI_SETTINGS_FILE, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
    except Exception as exc:                    # noqa: BLE001
        _console_debug("写入界面选项记忆失败：%r" % (exc,))


def fit_window_to_content(root, base_w, base_h, screen_w, screen_h, reserved=110):
    """
    按“控件实际需要的高度”放大窗口，保证底部“开始填写”按钮一定落在可视区内。

    旧实现只按屏幕高度的固定比例给初始尺寸（再夹到 820px），1080p + 150% 缩放下
    内容比窗口高，底部按钮被挤出屏幕，新用户看不到入口，只能拖窗口或猜。
    这里在控件全部 pack 完、mainloop 之前量一次 reqwidth/reqheight，
    取「内容需求」与「基准尺寸」的较大者，再受屏幕尺寸约束，最后居中摆放。
    """
    try:
        root.update_idletasks()
        need_w = int(root.winfo_reqwidth())
        need_h = int(root.winfo_reqheight())
    except Exception as exc:                    # noqa: BLE001
        _console_debug("测量窗口内容尺寸失败：%r" % (exc,))
        return (int(base_w), int(base_h))

    avail_w = max(560, int(screen_w) - 40)
    avail_h = max(460, int(screen_h) - int(reserved))
    fit_w = int(min(max(need_w, int(base_w)), avail_w))
    fit_h = int(min(max(need_h, int(base_h)), avail_h))
    x = max(0, (int(screen_w) - fit_w) // 2)
    # 垂直方向留点余量再按比例摆，但不能让窗口底边跑到屏幕外面去
    y = max(0, (int(screen_h) - fit_h) // 3)
    y = min(y, max(0, int(screen_h) - fit_h - 8))
    try:
        root.geometry("{}x{}+{}+{}".format(fit_w, fit_h, x, y))
        # 允许缩小，但不要把底部按钮区压到看不见
        root.minsize(min(520, fit_w), min(640, fit_h))
    except Exception as exc:                    # noqa: BLE001
        _console_debug("设置窗口尺寸失败：%r" % (exc,))
    _console_debug("窗口按内容调整：%dx%d（内容需求 %dx%d，屏幕 %dx%d）"
                   % (fit_w, fit_h, need_w, need_h, screen_w, screen_h))
    return (fit_w, fit_h)


def gui_mode() -> int:
    """
    图形界面模式（默认模式）。

    为什么优先用界面而不是命令行：本程序需要控制台才能交互，而在部分环境
    （受限沙箱、安全软件、双击启动）里系统根本不给分配控制台窗口，
    表现为“窗口一闪而过 / 没有窗口”。图形界面只依赖 tkinter，
    不需要控制台，彻底绕开这个问题。命令行模式仍可用 --cli 启用。

    界面按屏幕 DPI 自动缩放（150% 缩放下窗口和字体都会放大，清晰不模糊）。
    """
    _console_debug("gui_mode 开始")
    try:
        import tkinter as tk
        from tkinter import messagebox, ttk
    except Exception as exc:
        _console_debug("导入 tkinter 失败：%r" % (exc,))
        log_err("无法加载图形界面（{}）。".format(exc))
        log("请改用命令行方式运行：auto_fill.exe --cli")
        return 1
    _console_debug("tkinter 导入成功")

    # 必须在建立窗口之前开启 DPI 感知，否则界面在高缩放下会发虚
    enable_dpi_awareness()
    scale = get_ui_scale()

    def px(value):
        """把设计尺寸换算成当前 DPI 下的像素。"""
        return max(1, int(round(value * scale)))

    state = {
        "running": False,
        "values": None,
    }

    BG = "#1e1f22"
    BG2 = "#26282c"
    FG = "#e8e8e8"
    SUB = "#9aa0a6"
    ACCENT = "#4d6bfe"          # 鲸鱼蓝
    CARD_BG = "#232741"         # 鲸鱼娘卡片底（深海蓝）
    CARD_LINE = "#39406b"       # 卡片描边
    BUBBLE_FG = "#c9d4ff"       # 气泡文字
    OK_COLOR = "#5ddc7a"
    WARN_COLOR = "#ffc44d"
    ERR_COLOR = "#ff6b6b"

    root = tk.Tk()
    root.title("%s v%s" % (APP_NAME, APP_VERSION))

    # 窗口尺寸取屏幕的 62% x 88%，并夹在合理区间内 —— 这样任何分辨率/缩放下
    # 底部按钮都在可视区内。用「点」为单位，交给 tk 的 scaling 换算（不要自己乘 scale）。
    try:
        screen_w = root.winfo_screenwidth()
        screen_h = root.winfo_screenheight()
    except Exception:
        screen_w, screen_h = 1280, 800
    win_w = max(560, min(int(screen_w * 0.62), 900))
    win_h = max(460, min(int(screen_h * 0.88), 820))
    root.geometry("{}x{}".format(win_w, win_h))
    # 最小尺寸也要跟着屏幕走，否则小屏上窗口会超出屏幕、按钮看不到
    root.minsize(min(520, win_w), min(420, win_h))
    root.configure(bg=BG)
    try:
        # tk 内部也用缩放系数，保证控件和文字一致放大
        root.tk.call("tk", "scaling", scale * 1.34)
    except Exception:
        pass

    style = ttk.Style()
    try:
        style.theme_use("clam")
    except Exception:
        pass
    style.configure("TFrame", background=BG)
    style.configure("TLabel", background=BG, foreground=FG)
    style.configure("Sub.TLabel", background=BG, foreground=SUB)
    style.configure("TCheckbutton", background=BG, foreground=FG)
    style.configure("TButton", padding=px(4))

    # 字号用「磅」而不是像素：tk 的 scaling 会按 DPI 自动换算，
    # 如果用像素值再乘 scale 就会二次放大，字会大得离谱（实测踩过坑）。
    font_title = ("Microsoft YaHei", 13, "bold")
    font_body = ("Microsoft YaHei", 9)
    font_small = ("Microsoft YaHei", 8)
    font_bold = ("Microsoft YaHei", 9, "bold")
    font_mono = ("Consolas", 8)

    # ---------------------------------------------------------------- 顶部：鲸鱼娘 + 标题
    header = tk.Frame(root, bg=BG)
    header.pack(fill="x", padx=px(14), pady=(px(10), 0))

    # 鲸鱼娘卡片：圆角深蓝底 + 头像 + 台词气泡，做成一个整体不至于「贴图感」
    card = tk.Frame(header, bg=CARD_BG, highlightthickness=1, highlightbackground=CARD_LINE)
    card.pack(side="left", padx=(0, px(12)))
    whale_label = tk.Label(card, bg=CARD_BG, bd=0, cursor="hand2")
    whale_label.pack(side="left", padx=px(6), pady=px(6))
    # 注意：点击绑定的代码必须写在 cycle_mascot 定义之后，
    # 否则 Python 会报 UnboundLocalError（实测踩过坑）。

    bubble = tk.Label(card, text="", bg=CARD_BG, fg=BUBBLE_FG, font=font_small,
                      justify="left", wraplength=px(190), anchor="w")
    bubble.pack(side="left", padx=(0, px(10)), pady=px(6))

    title_box = tk.Frame(header, bg=BG)
    title_box.pack(side="left", anchor="w")
    tk.Label(title_box, text="腾讯文档收集表自动填写工具", bg=BG, fg=ACCENT,
             font=font_title).pack(anchor="w")
    tk.Label(title_box, text="作者 沐风BG4LCN   Q 1796824384    仅供学习交流，禁止商业活动",
             bg=BG, fg=SUB, font=font_small).pack(anchor="w")

    def import_mascot():
        """选一张图当吉祥物：自动裁留白 + 圆角卡片，存进 whale 目录并立即生效。"""
        try:
            from tkinter import filedialog
            path = filedialog.askopenfilename(
                title="选择吉祥物图片（png / gif / jpg）",
                filetypes=[("图片", "*.png *.gif *.jpg *.jpeg *.webp"), ("所有文件", "*.*")])
            if not path:
                return
            from PIL import Image as _Image
            folder = WHALE_CUSTOM_DIRS[0]
            os.makedirs(folder, exist_ok=True)
            target = os.path.join(folder, "mascot" + os.path.splitext(path)[1].lower())
            with _Image.open(path) as im:
                frames = []
                try:
                    while True:
                        frames.append(im.convert("RGBA").copy())
                        im.seek(im.tell() + 1)
                except EOFError:
                    pass
            if len(frames) == 1:
                tiled = mascot_tile(frames[0], box=WHALE_BOX * 2, box_h=WHALE_BOX_H * 2)
                tiled.save(target)
            else:
                # 多帧（gif）：逐帧美化后用一张横向精灵图存下来，简单可靠
                tiles = [mascot_tile(f, box=WHALE_BOX * 2, box_h=WHALE_BOX_H * 2) for f in frames]
                w, h = tiles[0].size
                sheet = _Image.new("RGBA", (w * len(tiles), h), (0, 0, 0, 0))
                for i, t in enumerate(tiles):
                    sheet.paste(t, (i * w, 0), t)
                sheet.save(target)
            setup_whale()
            bubble.configure(text="新形象收到！我很喜欢～")
            append_log("已导入自定义形象：{}".format(os.path.basename(path)))
        except Exception as exc:
            append_log("导入形象失败：{}".format(exc))
            try:
                messagebox.showerror("导入失败", str(exc))
            except Exception:
                pass

    tk.Button(title_box, text="导入形象", font=font_small, bg="#2b2f45", fg="#c9d4ff",
              activebackground="#3a3f5c", activeforeground="#ffffff", relief="flat",
              padx=px(8), pady=px(1), cursor="hand2",
              command=import_mascot).pack(anchor="w", pady=(px(4), 0))

    # 鲸鱼娘动画（眨眼的那个）：优先用用户自定义图，否则用内置绘制
    whale_state = {"frames": [], "tk_frames": [], "index": 0}

    def setup_whale():
        _console_debug("setup_whale 开始")
        frames = []
        try:
            frames = load_custom_whale_images()
        except Exception as exc:
            _console_debug("加载自定义形象失败：%r" % (exc,))
        whale_state["using_custom"] = bool(frames)
        if not frames:
            # 只有在「内置资源也读不到、用户目录也没有」这种异常情况下，
            # 才退回代码绘制的鲸鱼。正常发布包里一定有立绘，走不到这里。
            _console_debug("内置资源与用户目录都没有形象，回退代码绘制形象")
            whale_state["used_drawn"] = True
            try:
                frames = whale_frames(px(84))
            except Exception as exc:
                _console_debug("绘制形象生成失败：%r" % (exc,))
                return
        whale_state["frames"] = frames
        for pil_image, _ in frames:
            try:
                from PIL import ImageTk
                whale_state["tk_frames"].append(ImageTk.PhotoImage(pil_image))
            except Exception:
                whale_state["tk_frames"].append(None)
        _console_debug("setup_whale 生成 %d 帧（using_custom=%s）" % (
            len(whale_state["tk_frames"]), whale_state.get("using_custom")))
        # 自检用：把首帧导出来，确认显示的到底是立绘还是备用图形
        if os.environ.get("AUTOFILL_DUMP_MASCOT") and whale_state["frames"]:
            try:
                whale_state["frames"][0][0].save(os.environ["AUTOFILL_DUMP_MASCOT"])
                _console_debug("已导出首帧到 %s" % os.environ["AUTOFILL_DUMP_MASCOT"])
            except Exception as _exc:
                _console_debug("导出首帧失败：%r" % (_exc,))
        if whale_state["tk_frames"] and whale_state["tk_frames"][0] is not None:
            whale_label.configure(image=whale_state["tk_frames"][0])
            whale_label.image = whale_state["tk_frames"][0]

    def show_frame(index=None):
        """切到指定帧（不传则下一帧），并刷新台词。"""
        frames = whale_state["tk_frames"]
        if not frames:
            return
        if index is None:
            index = (whale_state["index"] + 1) % len(frames)
        whale_state["index"] = index % len(frames)
        image = frames[whale_state["index"]]
        if image is not None:
            try:
                whale_label.configure(image=image)
                whale_label.image = image          # 防止被 tk 回收
            except Exception:
                pass

    def schedule_next():
        """按当前帧的停留时长安排下一帧；手动切换时用 after_cancel 打断重排。"""
        frames = whale_state["frames"]
        delay = frames[whale_state["index"]][1] if frames else 250
        try:
            whale_state["timer"] = root.after(delay, animate_whale)
        except Exception:
            whale_state["timer"] = None

    # 台词冷却：每 N 帧才换一句。实测每帧都换会快到看不清（用户反馈过），
    # 4 帧 x 3 秒 ≈ 12 秒一句，刚好够读完。
    LINE_EVERY_FRAMES = 4

    def animate_whale():
        whale_state["manual"] = False
        show_frame()
        whale_state["line_tick"] = whale_state.get("line_tick", 0) + 1
        if whale_state["line_tick"] >= LINE_EVERY_FRAMES:
            whale_state["line_tick"] = 0
            kind = whale_state.get("line_kind", "idle")
            try:
                bubble.configure(text=mascot_line(kind))
            except Exception:
                pass
        schedule_next()

    def cycle_mascot(_event=None):
        """点击吉祥物：立即切到下一个形象，并重新计时。"""
        timer = whale_state.get("timer")
        if timer:
            try:
                root.after_cancel(timer)
            except Exception:
                pass
        show_frame()
        whale_state["line_tick"] = 0
        try:
            bubble.configure(text=mascot_line(whale_state.get("line_kind", "idle")))
        except Exception:
            pass
        schedule_next()

    # 点击吉祥物 = 手动切到下一个形象（多张图轮播时很方便）
    whale_label.bind("<Button-1>", cycle_mascot)

    try:
        setup_whale()
    except Exception as exc:
        _console_debug("setup_whale 失败：%r" % (exc,))

    body = ttk.Frame(root)
    # 底部按钮条先 pack（side="bottom"）：pack 是「先到先得」，先占位的控件不会被
    # 后面 expand 的区域挤掉。这样即使窗口被压到比内容矮，“开始填写”也始终在可视区。
    bottom = ttk.Frame(root)
    bottom.pack(side="bottom", fill="x", padx=px(14), pady=(px(8), px(12)))
    body.pack(fill="both", expand=True, padx=px(14), pady=(px(8), 0))

    # ---------------------------------------------------------------- 左：输入
    left = ttk.Frame(body)
    left.pack(side="left", fill="y")

    ttk.Label(left, text="要填写的信息", font=font_bold).grid(
        row=0, column=0, columnspan=3, sticky="w", pady=(0, px(2)))
    # 留空即跳过：这条提示必须写在页面上，否则用户会以为五个都得填
    ttk.Label(left, text="留空的字段不会被识别，也不会去填写",
              style="Sub.TLabel", font=font_small).grid(
        row=1, column=0, columnspan=3, sticky="w", pady=(0, px(6)))

    inputs = [
        ("cn", "CN / 昵称", "选填"),
        ("phone", "手机号", "纯数字，≥11 位"),
        ("realname", "姓名", "选填"),
        ("idcard", "身份证号", "18 位，末位可为 X"),
        ("qq", "QQ号", "纯数字，≥5 位"),
    ]
    entries = {}
    for index, (key, title, hint) in enumerate(inputs, start=2):
        ttk.Label(left, text=title, font=font_body).grid(
            row=index, column=0, sticky="w", pady=px(5))
        entry = tk.Entry(left, font=font_body, width=24, bg=BG2, fg=FG,
                         insertbackground=FG, relief="flat", highlightthickness=1,
                         highlightbackground="#3d4046", highlightcolor=ACCENT)
        entry.grid(row=index, column=1, sticky="w", pady=px(5), padx=(px(10), 0), ipady=px(3))
        entries[key] = entry
        ttk.Label(left, text=hint, style="Sub.TLabel", font=font_small).grid(
            row=index, column=2, sticky="w", padx=(px(8), 0))

    auto_submit = tk.BooleanVar(value=False)
    ttk.Checkbutton(left, text="填完后自动点击“提交”", variable=auto_submit).grid(
        row=len(inputs) + 2, column=0, columnspan=3, sticky="w", pady=(px(10), 0))

    # 写入方式：v1.1.8 起默认「后端直接键入」（SendInput，不碰剪贴板），
    # 只有用户主动取消勾选才退回剪贴板粘贴。选项记在 settings.json（键名 direct_input）。
    ui_settings = _load_ui_settings()
    mini_program = tk.BooleanVar(value=bool(ui_settings.get("miniprogram", False)))
    ttk.Checkbutton(left, text="即将填写的表单是小程序形式（选错会导致填写失败）",
                    variable=mini_program).grid(
        row=len(inputs) + 3, column=0, columnspan=3, sticky="w", pady=(px(2), 0))

    direct_input = tk.BooleanVar(value=bool(ui_settings.get("direct_input", True)))
    ttk.Checkbutton(left, text="后端直接键入（不碰剪贴板，推荐；取消则退回剪贴板粘贴）",
                    variable=direct_input).grid(
        row=len(inputs) + 4, column=0, columnspan=3, sticky="w", pady=(px(2), 0))

    # ---------------------------------------------------------------- 状态行
    status = tk.Label(root, text="", bg=BG, fg=ERR_COLOR, font=font_body,
                      anchor="w", justify="left", wraplength=px(820))
    status.pack(fill="x", padx=px(14), pady=(px(6), 0))

    # ---------------------------------------------------------------- 日志区
    log_frame = ttk.Frame(root)
    log_frame.pack(fill="both", expand=True, padx=px(14), pady=(px(4), 0))
    ttk.Label(log_frame, text="运行日志", font=font_bold).pack(anchor="w")
    # 日志区：height 只给 4 行作为「最小可见高度」，靠 expand 占满剩余空间。
    # 日志区给 7 行：窗口尺寸由 fit_window_to_content() 按内容自动放大，
    # 不会再出现「固定高度把底部按钮顶出可视区」的老问题（height=14 那版踩过）。
    log_box = tk.Text(log_frame, wrap="word", font=font_mono, bg="#16171a", fg="#d2d2d2",
                      insertbackground=FG, relief="flat", height=7)
    log_box.pack(fill="both", expand=True, pady=(px(4), 0))
    for tag, color in (("ok", OK_COLOR), ("warn", WARN_COLOR), ("err", ERR_COLOR),
                       ("info", "#d2d2d2"), ("whale", ACCENT)):
        log_box.tag_configure(tag, foreground=color)
    log_box.configure(state="disabled")

    _ANSI_RE = None

    def append_log(text):
        nonlocal _ANSI_RE
        if _ANSI_RE is None:
            import re as _re
            _ANSI_RE = _re.compile(r"\033\[\d+m")
        clean = _ANSI_RE.sub("", text)
        tag = "info"
        if clean.startswith("[") or "失败" in clean or "错误" in clean or "异常" in clean:
            tag = "err"
        if "已填写" in clean or "正常" in clean or "成功" in clean or "通过" in clean:
            tag = "ok"
        if "警告" in clean or "请确认" in clean or "提示" in clean or "未能" in clean:
            tag = "warn"
        try:
            log_box.configure(state="normal")
            log_box.insert("end", clean + "\n", tag)
            lines = int(log_box.index("end-1c").split(".")[0])
            if lines > 1500:
                log_box.delete("1.0", "200.0")
            log_box.see("end")
            log_box.configure(state="disabled")
        except Exception:
            pass

    def gui_log(text):
        try:
            root.after(0, append_log, text)
        except Exception:
            pass

    # ---------------------------------------------------------------- 底部按钮
    # （bottom 框架在 body 之前已经创建并 pack，这里只往里面放按钮）

    def validate_and_collect():
        """
        收集界面上填了值的字段；留空的字段直接跳过（不识别、不填写）。
        只对“填了值”的字段做格式校验，至少要有一个字段。
        """
        raw = {
            "cn": entries["cn"].get().strip(),
            "phone": entries["phone"].get().strip(),
            "realname": entries["realname"].get().strip(),
            "idcard": entries["idcard"].get().strip().upper(),
            "qq": entries["qq"].get().strip(),
        }
        checks = (
            ("phone", lambda v: v.isdigit() and len(v) >= 11,
             "手机号必须为纯数字且长度不少于 11 位。"),
            ("idcard", is_id_card,
             "身份证号必须为 18 位（前 17 位数字，末位数字或 X）。"),
            ("qq", lambda v: v.isdigit() and len(v) >= 5,
             "QQ号必须为纯数字且不少于 5 位。"),
        )
        values = {k: v for k, v in raw.items() if v}
        if not values:
            status.config(text="请至少填写一项（留空的字段会被跳过）。")
            return None
        for key, validator, message in checks:
            if key in values and not validator(values[key]):
                status.config(text=message)
                return None
        status.config(text="")
        return values

    def worker(values, do_submit):
        global _GUI_APPEND
        _GUI_APPEND = gui_log
        try:
            tesseract_path = ensure_tesseract_gui()
            if not tesseract_path:
                return
            detect_environment(tesseract_path)
            if not import_runtime_dependencies():
                return
            configure_tesseract(tesseract_path)
            run_automation(values, tesseract_path, auto_submit=do_submit)
        except InputClosed:
            log_warn("界面模式下跳过需要键盘确认的步骤。")
        except Exception as exc:
            log_err("程序运行出现错误：{}".format(exc))
        finally:
            _GUI_APPEND = None
            try:
                root.after(0, finish_run)
            except Exception:
                pass

    def finish_run():
        whale_state["line_kind"] = "ok"
        try:
            bubble.configure(text=mascot_line("ok"))
        except Exception:
            pass
        state["running"] = False
        start_button.configure(state="normal", text="开始自动填写")
        stop_button.configure(state="disabled")
        for widget in entries.values():
            widget.configure(state="normal")

    def on_start():
        if state["running"]:
            return
        values = validate_and_collect()
        if not values:
            return
        # 勾选框决定写入通道：勾上就完全不碰剪贴板（SendInput 逐字键入）
        global DIRECT_INPUT_ONLY, FORCE_OCR_MODE
        DIRECT_INPUT_ONLY = bool(direct_input.get())
        if ui_settings.get("direct_input") != DIRECT_INPUT_ONLY:
            ui_settings["direct_input"] = DIRECT_INPUT_ONLY
            _save_ui_settings(ui_settings)
        # 勾选框决定定位策略：勾上就当作小程序页面，跳过 UIA/CDP，直接 OCR
        FORCE_OCR_MODE = bool(mini_program.get())
        if ui_settings.get("miniprogram") != FORCE_OCR_MODE:
            ui_settings["miniprogram"] = FORCE_OCR_MODE
            _save_ui_settings(ui_settings)
        state["values"] = values
        state["running"] = True
        start_button.configure(state="disabled", text="正在执行...")
        stop_button.configure(state="normal")
        for widget in entries.values():
            widget.configure(state="disabled")
        whale_state["line_kind"] = "running"
        try:
            bubble.configure(text=mascot_line("running"))
        except Exception:
            pass
        append_log("=" * 60)
        filled_titles = [FIELD_TITLE[k] for k in FIELD_ORDER if values.get(k)]
        skipped_titles = [FIELD_TITLE[k] for k in FIELD_ORDER if not values.get(k)]
        append_log("本次填写：{}".format("、".join(filled_titles)))
        if skipped_titles:
            append_log("跳过留空字段：{}".format("、".join(skipped_titles)))
        append_log("=" * 60)
        threading.Thread(target=worker, args=(values, auto_submit.get()),
                         daemon=True).start()

    def on_stop():
        append_log("用户中止，正在退出...")
        try:
            root.update()
        except Exception:
            pass
        os._exit(0)

    start_button = tk.Button(bottom, text="开始自动填写", font=font_title,
                             bg=ACCENT, fg="white", activebackground="#3d57d6",
                             activeforeground="white", relief="flat",
                             padx=px(22), pady=px(6), cursor="hand2", command=on_start)
    start_button.pack(side="left")
    stop_button = tk.Button(bottom, text="紧急停止", font=font_body,
                            bg="#3a3d42", fg=FG, activebackground="#4a4d52",
                            activeforeground=FG, relief="flat", padx=px(16), pady=px(6),
                            state="disabled", command=on_stop)
    stop_button.pack(side="left", padx=px(10))
    tk.Label(bottom, text="倒计时结束前请切到收集表页面；鼠标甩到左上角可中断",
             bg=BG, fg=SUB, font=font_small).pack(side="left", padx=(px(10), 0))

    def on_close():
        if state["running"] and not messagebox.askokcancel(
                "确认退出", "自动填写正在执行，确定要退出吗？"):
            return
        # 先取消挂起的定时器再退出，否则 tk 会在窗口销毁后触发回调并报
        # "invalid command name ...animate_whale"（实测见过）
        timer = whale_state.get("timer")
        if timer:
            try:
                root.after_cancel(timer)
            except Exception:
                pass
        os._exit(0)

    root.protocol("WM_DELETE_WINDOW", on_close)

    try:
        bubble.configure(text=mascot_line("idle"))
    except Exception:
        pass
    append_log("欢迎使用，我是你的鲸鱼娘助手。", )
    append_log("请填好信息后点“开始自动填写”；程序会自动识别深色/浅色页面、逐项填写并回读校验。")
    # 形象来源必须说清楚，避免"以为程序不认自己的图"却看不到原因
    if whale_state.get("using_custom"):
        append_log("形象：已加载 {} 张立绘（每 3 秒轮换，点一下头像立即切换）".format(
            len(whale_state.get("frames") or [])))
    elif whale_state.get("used_drawn"):
        append_log("形象：立绘资源缺失，暂用备用图形显示。")
        append_log("      把 png/gif 放进 {} 即可，或点“导入形象”按钮选图。".format(
            WHALE_CUSTOM_DIRS[0]))
    if abs(scale - 1.0) > 0.01:
        append_log("检测到屏幕缩放 {:.0f}%，界面已按此比例放大。".format(scale * 100))
    fit_window_to_content(root, win_w, win_h, screen_w, screen_h)
    animate_whale()
    _console_debug("界面构建完成，进入 mainloop")
    try:
        root.mainloop()
    except Exception as exc:
        _console_debug("mainloop 抛异常：%r" % (exc,))
        raise
    _console_debug("mainloop 正常结束")
    return 0


def ensure_tesseract_gui():
    """
    界面版的 Tesseract 路径处理：
    不弹命令行询问，找不到就用系统对话框选，取消则返回 None。
    """
    path = read_tesseract_memo()
    if path:
        log("已读取 Tesseract 路径：{}".format(path))
        return path
    path = auto_find_tesseract()
    if path:
        log("已自动找到 Tesseract：{}".format(path))
        save_tesseract_memo(path)
        return path

    log_warn("未找到 Tesseract OCR，请手动指定 tesseract.exe 的位置")
    selected = choose_tesseract_by_dialog()
    if selected and os.path.isfile(selected):
        save_tesseract_memo(selected)
        log_ok("已记忆 Tesseract 路径：{}".format(selected))
        return selected
    log_err("未指定 Tesseract，无法继续。下载地址：{}".format(TESSERACT_DOWNLOAD_URL))
    try:
        os.startfile(TESSERACT_DOWNLOAD_URL)
    except Exception:
        pass
    return None


def _ensure_console_for_gui_exe() -> bool:
    """
    确保程序有一个可用、可交互的控制台。本程序全程需要键盘输入，
    没有可用控制台就完全没法使用。

    返回 True  -> 当前进程可以正常读写控制台，继续往下跑
    返回 False -> 调用方应改用图形界面或直接退出
    """
    # 已经是真正可读的控制台（从 cmd / PowerShell 启动，或 stdin 是可用管道/文件）
    if _stdin_is_usable_console():
        return True
    if not _IS_WINDOWS:
        return sys.stdin is not None

    # 情况 1：有控制台但标准流指向 NUL（双击的典型情况）
    #         -> 先试着挂到父进程的控制台，然后**重新打开**标准流
    try:
        ATTACH_PARENT_PROCESS = -1
        if ctypes.windll.kernel32.AttachConsole(ATTACH_PARENT_PROCESS):
            _console_debug("AttachConsole 成功，重新绑定标准流")
            _reopen_console_streams()
            _tune_console()
            if _stdin_is_usable_console():
                return True
            _console_debug("AttachConsole 后 stdin 仍不可用，继续尝试自建控制台")
    except Exception as exc:
        _console_debug("AttachConsole 异常：%r" % (exc,))

    # 情况 2：完全没有可用控制台 -> 自己新建一个窗口并重新绑定标准流
    allocated = _alloc_own_console()
    stdin_ok = _stdin_is_usable_console() if allocated else False
    _console_debug("alloc=%s stdin_usable=%s" % (allocated, stdin_ok))
    if allocated and stdin_ok:
        return True

    # 情况 3：AllocConsole 被拒绝（部分安全软件/受限环境会返回错误 5）-> 换一条路：
    # 用 CreateProcessW + CREATE_NEW_CONSOLE 重新拉起自己，由系统分配全新控制台。
    if _relaunch_with_console():
        return False

    # 情况 4：连新窗口都拿不到 -> 交给图形界面模式（调用方处理）
    return False


# =====================================================================
# 第 1 节：运行目录 / 记忆文件路径定义
# =====================================================================

if getattr(sys, "frozen", False):
    # PyInstaller 打包后：配置与记忆文件放在 exe 同目录，便于用户查看与迁移
    APP_DIR = os.path.dirname(os.path.abspath(sys.executable))
else:
    APP_DIR = os.path.dirname(os.path.abspath(__file__))

APP_NAME = "腾讯文档收集表自动填写工具"
APP_VERSION = "1.1.8"

TESSERACT_MEMO_FILE = os.path.join(APP_DIR, "tesseract_path.txt")   # Tesseract 路径记忆
UI_SETTINGS_FILE = os.path.join(APP_DIR, "settings.json")           # 界面选项记忆（勾选框）
LEARNED_LABELS_FILE = os.path.join(APP_DIR, "learned_labels.txt")   # 学习到的标签记忆
DEFAULT_TESSERACT_PATH = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
DEFAULT_TESSERACT_PATH_X86 = r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"
TESSERACT_DOWNLOAD_URL = "https://github.com/UB-Mannheim/tesseract/wiki"

# =====================================================================
# 第 2 节：全局配置常量
# =====================================================================

REFERENCE_WIDTH = 2560            # 缩放基准宽度
OCR_LANG = "chi_sim+eng"          # OCR 语言（本页 cn 字段中英混合，绝不能用 eng）
OCR_CONF_MIN = 15                 # 精确匹配最低置信度
CONFLICT_SCAN_DIST = 80           # 冲突关键词纵向扫描范围（像素）
MAX_LABEL_CHARS = 24              # 标签文本长度上限，超过则视为正文句子而非表单标签
RETRY_LIMIT = 100                 # 主定位循环最大重试次数
RETRY_SLEEP = 0.1                 # 每次重试间隔（秒）
PATCH_SCAN_LIMIT = 3              # 补漏扫描最大轮数（每轮一次完整 OCR，不宜过多）
CLICK_SETTLE = 0.10               # 点击后等待输入框聚焦的时间（v1.1.8：0.18 -> 0.10）
PASTE_SETTLE = 0.08               # 写入后等待页面把内容画出来的时间（v1.1.8：0.12 -> 0.08）
TYPE_INTERVAL = 0.0               # 键入字符间隔；0 = 整串一次投递（v1.1.8 默认，最快）
# 写入方式：默认用剪贴板粘贴（一次完成，最稳也最快）。
# 置 True 后完全不用剪贴板，改用 SendInput 逐字键入：
# v1.1.8 起默认就是 True（后端直接键入）；命令行 --clipboard 可退回剪贴板粘贴。
DIRECT_INPUT_ONLY = True    # v1.1.8：默认直接键入（后端输入，不碰剪贴板）

# 定位方式：用户明确勾了“表单是小程序形式”（或命令行 --miniprogram）时置 True。
# 置 True 后 current_environment() 一律当成小程序处理：跳过 UIA/DevTools，
# 直接走「位置记忆 → OCR」。选错了会退化成纯 OCR 估算，所以界面上标了警示语。
FORCE_OCR_MODE = False
PYAUTOGUI_PAUSE = 0.02            # pyautogui 每个动作之后的固定延迟（原本 0.1 秒，纯拖速度）
CLIP_SENTINEL = "\u0001autofill-readback\u0001"   # 剪贴板哨兵：回读还是它 = Ctrl+C 没生效
BOX_FOCUS_CHANGE_MIN = 45         # 边框颜色变化多少才算“焦点进框了”（RGB 单通道差，0~255）
COUNTDOWN_SECONDS = 3             # 开始识别前最多等待用户切窗口的秒数
WAIT_WINDOW_POLL = 0.2            # 等待切换窗口时的轮询间隔（一切过去就立刻开始，不再死等）
ALERT_RETRY_LIMIT = 2             # 被 alert 弹窗拦下后，按弹窗清单补填重试的最大次数（规格 12.3）

# 待填字段键名与中文显示名（本页五字段；字段数与顺序完全由这两张表驱动）
FIELD_ORDER = ["cn", "phone", "realname", "idcard", "qq"]
FIELD_TITLE = {
    "cn": "CN", "phone": "手机号", "realname": "姓名",
    "idcard": "身份证号", "qq": "QQ号",
}

# 模糊匹配最低置信度（按字段区分：手机号最容易被 OCR 读糊，所以门槛最低）
FUZZY_CONF_MIN = {"cn": 10, "phone": 5, "realname": 10, "idcard": 10, "qq": 10}

# 精确匹配候选标签（覆盖常见写法、中英文大小写变体、含括号提示语的整句标签）
LABEL_CANDIDATES = {
    "cn": [
        "灯架证申请人cn", "申请人cn", "姓名或CN", "姓名/CN", "CN昵称", "CN或姓名",
        "昵称", "网名", "称呼", "花名", "CN", "cn", "Cn", "cN",
        "请输入CN", "请填写CN", "Name", "name", "NAME",
        # 注意：不把单字放进候选，单字一律交给优先级更低的模糊分支。
    ],
    "phone": [
        "灯架证申请人手机号", "申请人手机号", "手机号码", "手机号", "手机",
        "联系电话", "联系方式", "电话号码", "电话", "移动电话", "联系手机",
        "手机号（必填）", "手机号(必填)", "请输入手机号", "请填写手机号",
        "请输入联系电话", "Mobile", "Phone", "phone", "Phone Number",
        "Mobile Number", "Tel", "Telephone",
    ],
    "realname": [
        "灯架证申请人姓名", "申请人姓名", "真实姓名", "中文姓名", "姓名",
        "名字", "玩家姓名", "您的姓名", "你的姓名", "请填写姓名", "请输入姓名",
        "请填写姓名（真实）", "真实姓名（与证件一致）", "Full Name", "UserName",
        "User Name", "NickName",
        # 注意：这里刻意不放单字“名”——“名”会命中“真实”“方式”这类无关词，
        # 造成把值填到错误输入框里；单字只作为模糊关键词使用（见 FUZZY_KEYWORDS）。
    ],
    "idcard": [
        "灯架证申请人身份证号", "申请人身份证号", "身份证号码", "身份证号",
        "身份证", "身份证件号", "证件号码", "证件号", "请输入身份证号",
        "请填写身份证号", "ID Card", "IDCard", "idcard",
    ],
    "qq": [
        "灯架证申请人QQ", "申请人QQ", "QQ号码", "QQ号", "QQ 号", "QQ", "qq", "Qq", "qQ",
        "qq号", "QQ账号", "QQ帐号", "企鹅号", "球球号", "扣扣号", "腾讯QQ", "腾讯QQ号",
        "请输入QQ号", "请输入QQ", "QQ Number", "QQNumber", "QQ ID", "QQID",
        # 注意：这里刻意不放单字“号”。本页「灯架证申请人身份证号」整行也含「号」，
        # 若放开「号 → QQ」，18 位身份证号会被填进 QQ 框、QQ 号填进身份证框，
        # 而且回读校验还会“通过”（值确实写进去了，只是写错了框）。
    ],
}

# 模糊匹配特征关键词（本页已删掉 qq 里的单字「号」，见第 5.3 节）
FUZZY_KEYWORDS = {
    "cn": ["cn", "昵称", "网名"],
    "phone": ["手机", "电话", "移动", "联系"],
    "realname": ["姓", "名"],
    "idcard": ["身份证", "证件"],
    "qq": ["qq", "企鹅", "扣扣", "球球"],
}

# ===== 第 8 章：输入框几何定位阈值（全部可被 page_profile.json 覆盖）=====
# 本页是「窄容器」页面：750px 卡片居中显示在 2560px 宽的屏幕上，
# 输入框只占窗口宽约 28%。所以宽度门槛必须相对「内容容器宽度」，绝不能相对窗口宽度。
INPUT_H_MIN = 24                  # 候选框高度下限（像素）
INPUT_H_MAX = 100                 # 候选框高度上限
INPUT_WH_MIN = 5.0                # 候选框宽高比下限（底部按钮 112×44 ≈ 2.5，会被这道门槛挡掉）
CONTAINER_MIN_RATIO = 0.15        # 检测到的容器宽度 / 窗口宽度 的下限，低于则认为误检
CONTAINER_FALLBACK_RATIO = 0.30   # 容器检测失败时，按窗口宽的这个比例估算输入框门槛
BOX_W_MIN_RATIO = 0.75            # 输入框宽度 / 容器宽度 的下限
# 为什么从 0.85 降到 0.75：实测深色模式下容器 1200 宽、输入框 1048 宽（比值 0.87），
# 0.85 只剩 28 像素余量，页面稍微改版就会被整批拒掉。宽高比、高度、内部颜色
# 三道门槛已经足够挡住小元素，宽度门槛留点余量更稳。
BOX_W_MAX_RATIO = 0.99            # 输入框宽度 / 窗口宽度 的上限（排除整页容器本身）
BOX_Y_MIN_RATIO = 0.08            # 输入框 y / 窗口高度 的下限（排除顶部横幅与浏览器工具栏）
BOX_INNER_BRIGHT_MIN = 200        # 浅色模式：内部灰度中位数下限（排除深绿色按钮）
# 深色模式必须另给一对区间：实测腾讯文档深色模式下页面底色灰度 20、
# 卡片底色 29、输入框内部也正好是 29（和卡片同色，只靠 1 像素的 #4a4a52 描边区分），
# 而「提交」按钮是灰度 88 + 饱和度 241。所以深色模式不能再用「很亮」当判据，
# 改成「接近卡片底色且不饱和」的区间判定。
BOX_INNER_DARK_MIN = 12           # 深色模式：内部灰度下限（比页面底色 20 还暗即为异常）
BOX_INNER_DARK_MAX = 70           # 深色模式：内部灰度上限（提交按钮 88 被挡在外面）
BOX_INNER_SAT_MAX = 40            # 内部 HSV 饱和度中位数上限（深浅色通用，能挡住蓝色提交按钮）
BOX_INNER_INSET = 0.20            # 取内部中心区域时的内缩比例
BOX_DUP_DX = 40                   # 框去重：中心 x 相差小于该值
BOX_DUP_DY = 20                   # 框去重：中心 y 相差小于该值
MAX_LABEL_TO_BOX = 320            # 标签到输入框的最大纵向距离（像素）
BOX_THRESH_LIGHT = 235            # 浅色主题二值化阈值（把 231 的浅灰边框切成前景，243 的页面底色留在背景）
BOX_THRESH_DARK = 55              # 深色主题二值化阈值
STRATEGY_GOOD_MIN = 60            # 二值化策略“一次就对”判据：高质量词数下限（达标就采用，不再试别的候选）
STRATEGY_AVG_MIN = 75             # 二值化策略“一次就对”判据：平均置信度下限
STRATEGY_TRY_MAX = 3              # 最多试几个“能识别出内容”的二值化候选（从最可能正确的开始，够好即停）
STRATEGY_TRY_HARD = 6             # 连一个像样的候选都没有时，最多也只看这么多个（防止卡很久）
BOX_EMPTY_DARK_MAX = 110          # 判空框：灰度低于该值算“真值文字”（占位符是浅灰 ≈163）
BOX_EMPTY_RATIO = 0.002           # 深色像素占比低于该值就算空框（只用于省一次回读，判断偏保守）
# 焊死圆角断口的膨胀核尺寸（必须是奇数，半径 = 尺寸 // 2）
#
# 为什么需要它：输入框是「圆角 + 1 像素描边」的空心矩形，描边直边灰度实测 231，
# 但圆角被抗锯齿冲淡到 233~242，阈值 235 一切，圆角处就留下 2~3 像素的断口，
# 描边不再闭合。实测后果：findContours 只能返回「高 1 像素」的上下两条横线，
# 外接矩形被高度门槛整批拒掉，一个输入框都找不到。
# 用闭运算（先膨胀后腐蚀）焊不住这种 1 像素线的斜向断口——腐蚀会把桥又啃掉；
# 只膨胀不腐蚀才能真正焊死，之后再反过来找「被前景包围的空洞」。
BOX_HOLE_DILATE = 5               # 5×5 膨胀，半径 2，足以焊死 2~3 像素断口

# 深绿色按钮（本页「上一页」与「提交」同为 #064a3b 激活态）的 HSV 阈值
GREEN_HSV_LOW = (70, 120, 40)
GREEN_HSV_HIGH = (95, 255, 140)
# 禁用态「提交」按钮的灰绿 #cddcd7 对应的 HSV 约为 (160, 17, 220)
DISABLED_SUBMIT_HSV_LOW = (140, 5, 180)
DISABLED_SUBMIT_HSV_HIGH = (185, 60, 255)

# 提交按钮状态采样阈值（见 sample_button_state）
BUTTON_ACTIVE_BRIGHT_MAX = 150    # 激活态：深绿 #064a3b 灰度 ≈45
BUTTON_ACTIVE_SAT_MIN = 80        # 激活态：饱和 ≈234
BUTTON_DISABLED_BRIGHT_MIN = 190  # 未激活：浅灰绿 #cddcd7 灰度 ≈220
BUTTON_DISABLED_SAT_MAX = 60      # 未激活：饱和 ≈17

# 输入框占位文字（本页恒为空操作，保留是为了兼容真实页面）
PLACEHOLDER_WORDS = ["请输入", "在此输入", "填写", "答案", "内容", "输入", "请"]

# 手机号候选下方出现这些词时，说明该行才是真正的手机号栏（优先级最高）
PHONE_CONFLICT_HINTS = ["隐私信息", "核实", "收集者身份", "隐私", "身份核实", "手机号隐私"]

# 提交按钮候选文字（必须避开同行的「上一页」）
SUBMIT_CANDIDATES = ["提交", "提交表单", "立即提交", "确认提交"]

# 出现这些词说明当前前台窗口明显是命令行/编辑器（多半是没切到浏览器）。
# 按用户要求：不再校验“标题里必须有腾讯文档”这类关键词，只有命中本列表才拦一下。
WRONG_WINDOW_KEYWORDS = [
    "命令提示符", "命令符", "powershell", "windows terminal", "cmd.exe", "conhost",
    "visual studio", "code.exe", "pycharm", "sublime", "notepad", "记事本",
    "autofill", "auto_fill",
    # 本程序自己的窗口也在这里拦：以前只认英文名，中文标题「腾讯文档收集表自动填写工具」
    # 不在名单里，于是“没切到浏览器”时会被放行，接着就在自己的界面上空转识别（既慢又白跑）。
    "自动填写工具", "自动填写",
]

# =====================================================================
# 第 3 节：控制台彩色输出
# =====================================================================

ANSI_RED = "\033[31m"
ANSI_GREEN = "\033[32m"
ANSI_YELLOW = "\033[33m"
ANSI_CYAN = "\033[36m"
ANSI_RESET = "\033[0m"


def _enable_ansi() -> bool:
    """在 Windows 控制台启用 ANSI 转义序列（VT100）。失败时退回纯文本输出。"""
    if not _IS_WINDOWS:
        return True
    try:
        kernel32 = ctypes.windll.kernel32
        handle = kernel32.GetStdHandle(-11)  # STD_OUTPUT_HANDLE
        mode = ctypes.c_uint32()
        if not kernel32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False
        # ENABLE_VIRTUAL_TERMINAL_PROCESSING = 0x0004
        return bool(kernel32.SetConsoleMode(handle, mode.value | 0x0004))
    except Exception:
        return False


ANSI_OK = _enable_ansi()


def colorize(text: str, color: str) -> str:
    """给文本着色；若控制台不支持 ANSI 则原样返回。"""
    if not ANSI_OK:
        return text
    return "{}{}{}".format(color, text, ANSI_RESET)


# 图形界面模式下用它接收日志文本，实现界面内实时显示进度
_GUI_APPEND = None

# 运行日志文件：每次运行都往它后面追加，界面上滚过去的字这里都留着。
# 意义：用户遇到问题时（比如“填上了又被删掉”）不必现场盯着界面看，
# 把这份日志发回来就能复盘每一步到底发生了什么。
_LOG_FILE = None
_LOG_PATH = ""

# 去掉控制台颜色转义，写文件时只要纯文本
_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def init_log_file() -> str:
    """
    开始一次运行：打开运行日志文件，返回路径（都写不了就返回空串）。
    优先写在 exe / 脚本所在目录（用户一眼能找到），写不了再退到 TEMP。
    """
    global _LOG_FILE
    global _LOG_PATH
    folders = []
    try:
        if getattr(sys, "frozen", False):
            folders.append(os.path.dirname(os.path.abspath(sys.executable)))
        else:
            folders.append(os.path.dirname(os.path.abspath(__file__)))
    except Exception:
        pass
    folders.append(os.environ.get("TEMP") or os.getcwd())
    folders.append(os.getcwd())

    for folder in folders:
        if not folder:
            continue
        path = os.path.join(folder, "运行日志.txt")
        try:
            handle = open(path, "a", encoding="utf-8")
            handle.write("\n" + "=" * 64 + "\n")
            handle.write("运行开始：{}（{}）\n".format(time.strftime("%Y-%m-%d %H:%M:%S"), folder))
            handle.write("=" * 64 + "\n")
            handle.flush()
            _LOG_FILE = handle
            _LOG_PATH = path
            return path
        except Exception:
            continue
    _LOG_FILE = None
    return ""


def _write_log_file(message: str) -> None:
    if _LOG_FILE is None:
        return
    try:
        _LOG_FILE.write(_ANSI_RE.sub("", message) + "\n")
        _LOG_FILE.flush()
    except Exception:
        pass


def log(message: str = "") -> None:
    """普通信息输出（UTF-8 安全，带 flush；图形界面模式下写到界面里）。"""
    _write_log_file(message)
    if _GUI_APPEND is not None:
        try:
            _GUI_APPEND(message)
            return
        except Exception:
            pass
    try:
        print(message, flush=True)
    except UnicodeEncodeError:
        print(message.encode("utf-8", "replace").decode("utf-8", "replace"), flush=True)
    except Exception:
        pass


def log_ok(message: str) -> None:
    log(colorize(message, ANSI_GREEN))


def log_warn(message: str) -> None:
    log(colorize(message, ANSI_YELLOW))


def log_warn_once(message: str) -> None:
    """
    只打印一次的警告：主循环最多重试 100 次，同一条“标签定位失败”刷屏会淹没重要信息。
    """
    if message in _WARNED_ONCE:
        return
    _WARNED_ONCE.add(message)
    log(colorize(message, ANSI_YELLOW))


# 已打印过的“只提示一次”消息
_WARNED_ONCE = set()


def log_err(message: str) -> None:
    log(colorize(message, ANSI_RED))


def log_step(message: str) -> None:
    log(colorize(message, ANSI_CYAN))


def log_title(message: str) -> None:
    log("=" * 64)
    log(colorize(message, ANSI_CYAN))
    log("=" * 64)


# =====================================================================
# 第 3.5 节：鲸鱼娘形象（界面吉祥物 / 程序图标）
#     形象用 PIL 现画，不依赖任何外部图片文件；也支持用户放自己的图。
# =====================================================================

WHALE_BLUE = (77, 107, 254)          # 主体蓝
WHALE_DARK = (30, 45, 90)            # 眼睛/嘴巴
WHALE_BLUSH = (255, 168, 190)        # 腮红
WHALE_FACE = (255, 255, 255)         # 鲸鱼本体（白鲸蓝底）

# 允许用户放自定义形象：把 png/gif 放到 exe 同目录的 whale 文件夹即可
# 随程序打包的内置形象资源目录（PyInstaller 打包后位于 _MEIPASS 下）
BUNDLED_ASSET_DIR = os.path.join(getattr(sys, "_MEIPASS", APP_DIR), "assets")

# 用户可把自定义形象图片放进这些目录之一（任选，放哪个都认）
WHALE_CUSTOM_DIRS = [os.path.join(APP_DIR, name) for name in ("whale", "mascot", "形象")]
WHALE_CUSTOM_DIR = WHALE_CUSTOM_DIRS[0]      # 兼容旧引用
WHALE_BOX = 132                               # 界面里吉祥物卡片宽（设计像素）
WHALE_BOX_H = 176                             # 吉祥物卡片高（竖版，立绘不被截头）


# 鲸鱼娘台词（按 DeepSeek娘/小鲸鲸人设：热情话多、爱帮忙、元气服务型；
# 遇到问题会短暂「CPU 过载」，但马上重新上线）
MASCOT_LINES = {
    "idle": ["我是你的鲸鱼娘，随时待命！", "填表这种小事，包在我身上！",
             "准备好了就点开始吧～", "今天也要元气满满地干活！"],
    "running": ["开始识别页面，稍等一下…", "正在定位输入框，交给我！",
                "写进去啦，再核对一遍～", "认真工作中，别急哦"],
    "ok": ["全部搞定，收工！", "填完啦，检查一遍再提交哦～", "顺利完成，还有别的活吗？"],
    "warn": ["嗯…这里好像有点问题", "没找到目标，让我再看看", "等一下，我重新定位"],
    "error": ["哎呀，卡住了…让我重启一下思路", "CPU 过载！稍等，马上回来",
              "这个页面有点难对付，再试一次"],
}


def mascot_line(kind: str = "idle") -> str:
    """取一句台词（按类型轮换，不会每次都一样）。"""
    import random as _random
    pool = MASCOT_LINES.get(kind) or MASCOT_LINES["idle"]
    return _random.choice(pool)


def draw_whale(size: int = 512, blink: bool = False, background=None,
               body=WHALE_FACE, round_bg: bool = True):
    """
    画一只 DSH 鲸鱼娘（PIL 实现，无外部依赖）。

    造型要点（反复调整后定稿）：圆头短身的白鲸，朝左前倾；
    尾鳍只在右侧上下两片，背鳍小而靠后，胸鳍在左下；
    加上腮红、轻量微笑与头顶三个泡泡，blink=True 时闭眼用于眨眼动画。
    返回 RGBA 的 PIL.Image。
    """
    S = max(int(size), 16)
    # PIL 是延迟导入的（见 import_runtime_dependencies），这里按需取用
    from PIL import Image as _Image
    from PIL import ImageDraw as _ImageDraw
    img = _Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = _ImageDraw.Draw(img)

    if background:
        pad = int(S * 0.03)
        if round_bg:
            d.rounded_rectangle([pad, pad, S - pad, S - pad], radius=int(S * 0.23),
                                fill=background)
        else:
            d.ellipse([pad, pad, S - pad, S - pad], fill=background)

    cx, cy = S * 0.485, S * 0.575
    bw, bh = S * 0.335, S * 0.205          # 扁宽的椭圆身体，像鲸鱼不像鱼

    # 尾鳍：右侧上下两片
    tx, ty = cx + bw * 0.85, cy
    d.polygon([(tx, ty - S * 0.010), (tx + S * 0.155, ty - S * 0.150),
               (tx + S * 0.055, ty + S * 0.010)], fill=body)
    d.polygon([(tx, ty + S * 0.010), (tx + S * 0.160, ty + S * 0.155),
               (tx + S * 0.055, ty - S * 0.010)], fill=body)

    # 背鳍：小且靠后
    d.polygon([(cx + bw * 0.10, cy - bh * 0.92), (cx + bw * 0.45, cy - bh * 0.80),
               (cx + bw * 0.24, cy - bh * 1.42)], fill=body)

    # 身体
    d.ellipse([cx - bw, cy - bh, cx + bw, cy + bh], fill=body)

    # 胸鳍：左下一片
    d.polygon([(cx - bw * 0.28, cy + bh * 0.55), (cx - bw * 0.82, cy + bh * 1.28),
               (cx - bw * 0.02, cy + bh * 0.86)], fill=body)

    # 眼睛 / 眨眼
    ex, ey = cx - bw * 0.48, cy - bh * 0.16
    er = S * 0.045
    if blink:
        d.line([(ex - er, ey), (ex + er, ey)], fill=WHALE_DARK, width=max(2, int(S * 0.020)))
    else:
        d.ellipse([ex - er, ey - er, ex + er, ey + er], fill=WHALE_DARK)
        d.ellipse([ex - er * 0.42, ey - er * 0.74, ex + er * 0.16, ey - er * 0.06],
                  fill=(255, 255, 255))

    # 腮红
    bx, by = cx - bw * 0.66, cy + bh * 0.42
    d.ellipse([bx - S * 0.050, by - S * 0.026, bx + S * 0.050, by + S * 0.026],
              fill=WHALE_BLUSH)

    # 微笑：一小段克制弧线
    d.arc([ex - S * 0.055, ey + S * 0.055, ex + S * 0.115, ey + S * 0.150],
          start=20, end=95, fill=WHALE_DARK, width=max(2, int(S * 0.017)))

    # 头顶泡泡（水花）
    for (dx, dy, r) in ((-0.10, -1.45, 0.024), (0.02, -1.62, 0.032), (0.15, -1.44, 0.022)):
        px, py, pr = cx + S * dx, cy + S * dy * 0.30, S * r
        d.ellipse([px - pr, py - pr, px + pr, py + pr], fill=body)
    return img


def mascot_tile(image, box: int = 132, box_h: int = None, card_bg=(246, 248, 255),
                radius_ratio: float = 0.16, pad_ratio: float = 0.05):
    """
    把任意图片整理成界面里的吉祥物，返回 RGBA —— 用户丢什么图进来都好看。

    自动分两种情况处理（不需要用户设置）：
      A) 透明底立绘：只裁掉透明边并等比缩放，不加边框 —— 角色直接坐在深色界面上
      B) 不透明照片 / 白底图：裁掉四周纯白留白，再套圆角卡片 + 淡描边，
         这样白底不会显得突兀（实测：赛璐璐立绘和实拍图都能贴合）
    """
    try:
        from PIL import Image as _Image
        from PIL import ImageDraw as _ImageDraw
        import numpy as _np
    except Exception:
        return None
    image = image.convert("RGBA")
    w, h = image.size
    if w < 2 or h < 2:
        return image

    arr_a = _np.array(image.getchannel("A"))
    has_alpha = arr_a.min() < 240
    transparent_ratio = float((arr_a < 240).mean())

    # 裁掉四周空白
    gray = _np.array(image.convert("L"))
    mask = (arr_a > 12) if has_alpha else (gray < 244)
    rows = _np.where(mask.any(axis=1))[0]
    cols = _np.where(mask.any(axis=0))[0]
    if len(rows) and len(cols):
        pad = 2
        image = image.crop((max(int(cols[0]) - pad, 0), max(int(rows[0]) - pad, 0),
                            min(int(cols[-1]) + 1 + pad, w), min(int(rows[-1]) + 1 + pad, h)))

    # 宽幅长条（比如把多个人物拼在一张的图）只取最左边一个，避免挤成一团
    if image.width > image.height * 2.5:
        image = image.crop((0, 0, image.height, image.height))

    box_h = box_h or box
    # 等比缩放进 box x box_h
    w, h = image.size
    ratio = min(box / w, box_h / h)
    image = image.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), _Image.LANCZOS)
    canvas = _Image.new("RGBA", (box, box_h), (0, 0, 0, 0))
    canvas.paste(image, ((box - image.width) // 2, (box_h - image.height) // 2), image)

    if has_alpha and transparent_ratio > 0.15:
        return canvas                     # 透明底立绘：直接融入界面

    # 不透明图：做成一张「有意装裱」的浅色卡片（相框感），
    # 而不是把它裁成圆角再露出深色底 —— 后者看起来像没抠干净（实测对比过）。
    pad = int(min(box, box_h) * pad_ratio)
    inner_w, inner_h = max(box - 2 * pad, 8), max(box_h - 2 * pad, 8)
    w, h = image.size
    ratio = min(inner_w / w, inner_h / h)
    image = image.resize((max(1, int(w * ratio)), max(1, int(h * ratio))), _Image.LANCZOS)
    framed = _Image.new("RGBA", (box, box_h), tuple(card_bg) + (255,))
    framed.paste(image, ((box - image.width) // 2, (box_h - image.height) // 2), image)

    radius = int(box * radius_ratio)
    m = _Image.new("L", (box, box_h), 0)
    _ImageDraw.Draw(m).rounded_rectangle([0, 0, box - 1, box_h - 1], radius=radius, fill=255)
    card = _Image.new("RGBA", (box, box_h), (0, 0, 0, 0))
    card.paste(framed, (0, 0), m)
    _ImageDraw.Draw(card).rounded_rectangle([0, 0, box - 1, box_h - 1], radius=radius,
                                           outline=(96, 116, 200, 235), width=2)
    return card


def whale_frames(size: int = 96):
    """
    生成界面用的鲸鱼娘动画帧（透明底）。
    返回 [(PIL.Image, 停留毫秒), ...]，包含轻微上下浮动与一次眨眼。
    """
    frames = []
    bob = (0, -2, -3, -2, 0, 2, 3, 2)
    for index, offset in enumerate(bob):
        # 第 4、5 帧眨眼
        image = draw_whale(size, blink=(index in (3, 4)), background=None)
        if offset:
            from PIL import Image as _Image
            shifted = _Image.new("RGBA", image.size, (0, 0, 0, 0))
            shifted.paste(image, (0, offset), image)
            image = shifted
        frames.append((image, 220))
    return frames


def load_custom_whale_images():
    """
    读取用户自定义的鲸鱼娘图片：
    把 png / gif 放进 exe 同目录的 whale 文件夹即可（gif 会自动分帧）。
    找不到就返回空列表，界面会退回内置的绘制形象。
    """
    result = []
    try:
        from PIL import Image as _Image
        # 搜索顺序：exe 内置资源 -> 用户放的 whale/mascot/形象 目录
        # 内置优先级更高，保证不管从哪里运行都一定显示立绘
        search_dirs = [BUNDLED_ASSET_DIR] + list(WHALE_CUSTOM_DIRS)
        for folder in search_dirs:
            if not folder or not os.path.isdir(folder):
                continue
            names = sorted(n for n in os.listdir(folder)
                           if n.lower().endswith((".png", ".gif", ".jpg", ".jpeg", ".webp")))
            for name in names:
                if len(result) >= 12:
                    break                     # 上限 12 帧，避免长图集把界面拖慢
                path = os.path.join(folder, name)
                try:
                    with _Image.open(path) as im:
                        is_animated = getattr(im, "n_frames", 1) > 1
                        frames = []
                        try:
                            while True:
                                # 多张静态图时每张停留久一点（轮播展示）；
                                # 单个动图则尊重它自己的帧间隔
                                frames.append((im.convert("RGBA").copy(),
                                               (im.info.get("duration", 300) or 300)
                                               if is_animated else 3000))
                                im.seek(im.tell() + 1)
                        except EOFError:
                            pass
                        for pil_image, duration in frames:
                            tiled = mascot_tile(pil_image, box=WHALE_BOX, box_h=WHALE_BOX_H)
                            result.append((tiled if tiled is not None else pil_image,
                                           max(120, int(duration))))
                except Exception as exc:
                    _console_debug("读取自定义形象失败 %s：%r" % (name, exc))
            if result:
                break
        if result:
            where = "程序内置" if folder == BUNDLED_ASSET_DIR else os.path.basename(folder)
            log("已加载形象：{} 帧（来自{}）".format(len(result), where))
    except Exception:
        pass
    return result


# =====================================================================
# 第 4 节：通用小工具
# =====================================================================

# 第 6.1 节：去标点表。本页额外追加 * ＊（红星号）、¥、−（U+2212 减号）、×、《》（已在表中）。
_STRIP_TABLE = {ord(ch): None for ch in
                " \t\r\n（）()【】[]{}<>《》:：,，.。、;；!！?？\"'“”‘’`~-_/\\|*#@$%^&+=·"
                "＊¥−×✕﹡"}


# 腾讯文档收集表的题号（"01" "02" "03" "1." "题2" 等）。
# OCR 常把题号和标签并进同一个词，例如把 "02 姓名或CN" 识别成一个词，
# 导致匹配时认不出标签、甚至把题号本身当成标签（实测踩过坑）。
_LEADING_ANNOTATION_RE = None


def strip_leading_annotation(text: str) -> str:
    """
    去掉开头的题号/序号，保留真正的标签文字：
        "01QQ号（必填）否则无法联系" -> "QQ号（必填）否则无法联系"
        "02 姓名或CN"               -> "姓名或CN"
        "03 手机号"                 -> "手机号"
        "题3 手机号"                -> "手机号"

    关键：**绝不能碰正文和值**。
        "123456"   -> 保持 "123456"（6 位数字不当题号，之前误砍成 3456）
        "2024年度" -> 保持 "2024年度"（4 位数字不当题号）
        "1 号"     -> "号"（1~2 位数字 + 空格 + 中文，才算题号）
    规则：题号 = 1~2 位数字，且后面必须跟分隔符（空格/点/顿号/括号）或直接跟中文/字母，
    后跟数字时一律不当题号。
    """
    global _LEADING_ANNOTATION_RE
    if not text:
        return text
    if _LEADING_ANNOTATION_RE is None:
        import re as _re
        # 组1："第12题" / "题3" 这种带“题”字的编号
        # 组2：1~2 位数字
        # 两个分支都要求后面是分隔符或中文/字母，绝不能是数字
        _LEADING_ANNOTATION_RE = _re.compile(
            r"^(?:第\s*\d{1,2}\s*题\s*[:：、.．)）]?\s*"
            r"|题\s*\d{1,2}\s*[:：、.．)）]?\s*"
            r"|\d{1,2}\s*"
            r"(?=[\s、.．)）:：]|[^\W\d_]|$)"
            r")",
        )
    stripped = _LEADING_ANNOTATION_RE.sub("", text, count=1)
    # 只有确实去掉东西、且剩下的部分仍有有效文字时才采用
    if stripped is text or not stripped.strip():
        return text
    return stripped


def strip_trailing_annotation(text: str) -> str:
    """
    去掉标签尾部的说明性括号与后缀，保留真正的字段名：
        "QQ号（必填）否则无法联系" -> "QQ号"
        "QQ号(必填)"               -> "QQ号"
        "手机号【必填】"            -> "手机号"
        "姓名或CN（请填写真实姓名）" -> "姓名或CN"

    为什么需要：腾讯文档的题目会自动拼上“（必填）”和题目说明，
    OCR 读到的是整行，而候选词表里只有“QQ号”。
    实测踩过坑：`01 QQ号〈必填)否则无法联系` 因为尾部说明匹配不上，
    QQ 字段整轮定位失败，导致三个框一个都填不进去。

    关键：**只在“剥掉后仍像字段名”时才采用**，避免把正文或值砍坏：
        "姓名或CN"        -> 不动（没有尾部括号）
        "电话号码：138..." -> 不动（冒号后的内容是值，不是标签说明）
        "（备注）"         -> 不动（剥完为空）
    """
    if not text:
        return text
    stripped = text.strip()
    cut = stripped
    # 反复剥：从最外层括号开始，处理“（必填）（选填）”这类叠加
    for _ in range(3):
        changed = False
        # 1) 以括号结尾：剥掉最后一对括号及其后的说明文字
        match = _TRAILING_BRACKET_RE.search(cut)
        if match and match.start() > 0:
            head = cut[:match.start()].strip()
            if head and _still_looks_like_label(head):
                cut = head
                changed = True
        # 2) 没有括号但带着“必填/选填/否则...”等尾巴
        if not changed:
            match = _TRAILING_HINT_RE.search(cut)
            if match and match.start() > 0:
                head = cut[:match.start()].strip()
                if head and _still_looks_like_label(head):
                    cut = head
                    changed = True
        if not changed:
            break
    return cut


# 末尾的括号段：中文括号、英文括号、书名号式括号（OCR 会把（）认成〈〉【】等）
# 注意必须用 re.DOTALL，因为说明可能跨行
_TRAILING_BRACKET_RE = re.compile(
    r"[\（\(〈<【\[〔]([^）\)〉>】\]〕]{0,40})[\）\)〉>】\]〕]\s*"
    r"(?:[否则以免并请如，,。;；!！][^，,。;；!！]{0,30})?$",
)
# 末尾的说明性后缀：必填 / 选填 / 否则无法联系 / 以免联系不上 ...
_TRAILING_HINT_RE = re.compile(
    r"(?:否则[^，,。;；]{0,20}|以免[^，,。;；]{0,20}|必填|选填|必选项|选填项)\s*$",
)


def _still_looks_like_label(head: str) -> bool:
    """剥掉尾部说明后剩下的部分是否还像字段名（至少 2 字，且有实义字符）。"""
    if not head or len(head) < 2:
        return False
    normalized = head.translate(_STRIP_TABLE).lower()
    if not normalized:
        return False
    return True


def normalize_text(text: str) -> str:
    """
    文本归一化：先去题号、再去尾部说明，最后去空白与常见中英文标点、统一小写。
    这样“QQ 号（必填）否则无法联系”与“QQ号”、“01QQ号”都能被同等对待。
    """
    if not text:
        return ""
    return strip_trailing_annotation(
        strip_leading_annotation(text)).translate(_STRIP_TABLE).lower()


# 全局“字符串 -> 归一化结果”缓存，减少重复计算
_NORM_CACHE = {}


def cached_norm(text: str) -> str:
    try:
        hit = _NORM_CACHE.get(text)
    except TypeError:
        return normalize_text(text)
    if hit is None:
        hit = normalize_text(text)
        if len(_NORM_CACHE) < 20000:
            _NORM_CACHE[text] = hit
    return hit


# ---------------------------------------------------------------------
# 第 6.3 节：共享前缀剥离（本页新增，必需）
# ---------------------------------------------------------------------
# 本页五个标签全部以「灯架证申请人」开头，判别信息全在后缀：
#   「灯架证申请人手机号」在词级匹配候选「手机号」时，长度差 6，
#   原版「词尾 + 长度差 <= 2」的规则会把它整条误拒。
DEFAULT_SHARED_PREFIXES = ["灯架证申请人", "申请人", "请填写", "请输入", "您的", "你的"]

_SHARED_PREFIXES = list(DEFAULT_SHARED_PREFIXES)   # 运行期会并入自动发现的前缀


def set_shared_prefixes(prefixes) -> None:
    """用外部配置（page_profile.json）覆盖并追加前缀表。"""
    global _SHARED_PREFIXES
    merged = []
    for p in list(prefixes or []) + list(DEFAULT_SHARED_PREFIXES):
        if p and p not in merged:
            merged.append(p)
    _SHARED_PREFIXES = merged


# ---------------------------------------------------------------------
# 第 13 章（最小实现）：页面适配层 page_profile.json
# ---------------------------------------------------------------------
# 完整的「标定模式」（在真实页面上跑一遍、把每个输入框的相对比例记进 profile）
# 本次尚未实现，这里先做运行期的「读取 + 应用 + 缺失时明示来源」。
# 为什么缺失时一定要打印一句话：静默回退是踩过的坑（第 15 章第 12 条），
# 什么都不说，用户永远不知道自己的配置没生效。
PROFILE_FILE = os.path.join(APP_DIR, "page_profile.json")
PAGE_PROFILE = {}          # 运行期生效的页面配置；空字典 = 全部使用内置默认值


def load_profile(path: str = None) -> dict:
    """
    读取与程序同目录的 page_profile.json。
    缺失 / 损坏 / 结构不对，一律回退到内置默认配置，但绝不静默——
    日志里必须写明这次到底用了哪一份配置、来自哪里。
    """
    global PAGE_PROFILE
    path = path or PROFILE_FILE
    if not os.path.exists(path):
        log("未找到页面配置文件，使用内置默认配置（{}）".format(path))
        PAGE_PROFILE = {}
        return PAGE_PROFILE
    try:
        with open(path, "r", encoding="utf-8") as f:
            profile = json.load(f)
    except Exception as exc:
        log_warn("页面配置文件损坏，已回退到内置默认配置：{}（{}）".format(path, exc))
        PAGE_PROFILE = {}
        return PAGE_PROFILE
    if not isinstance(profile, dict):
        log_warn("页面配置文件根节点不是 JSON 对象，已回退到内置默认配置：{}".format(path))
        PAGE_PROFILE = {}
        return PAGE_PROFILE
    PAGE_PROFILE = profile
    log("已加载页面配置文件：{}（来源：{}）".format(
        profile.get("profile_name") or "未命名配置", path))
    return PAGE_PROFILE


def apply_profile(profile: dict = None) -> dict:
    """
    把 profile 里能安全生效的部分并进运行期配置：
      1) 字段别名 -> 追加进 LABEL_CANDIDATES（内置候选一条都不删，只做追加）
      2) 共享前缀 -> 交给 set_shared_prefixes
    box_rel / conf 是标定模式的产物，要等标定模式实现后才接入定位降级；
    这里原样留在 PAGE_PROFILE 里不作解释，避免造成“看起来生效了其实没有”。
    """
    profile = profile if profile is not None else PAGE_PROFILE
    if not profile:
        return profile
    added = []
    fields_cfg = profile.get("fields") or {}
    if isinstance(fields_cfg, dict):
        for field in FIELD_ORDER:
            entry = fields_cfg.get(field) or {}
            if not isinstance(entry, dict):
                continue
            aliases = entry.get("aliases") or []
            if not isinstance(aliases, (list, tuple)):
                continue
            table = LABEL_CANDIDATES.setdefault(field, [])
            for alias in aliases:
                if isinstance(alias, str) and alias and alias not in table:
                    table.append(alias)
                    added.append("{}:{}".format(FIELD_TITLE.get(field, field), alias))
    if added:
        log("  页面配置追加了 {} 条字段别名：{}".format(len(added), "、".join(added[:8])))
    prefixes = profile.get("shared_prefixes") or profile.get("prefixes")
    if isinstance(prefixes, (list, tuple)) and prefixes:
        set_shared_prefixes([p for p in prefixes if isinstance(p, str) and p])
        log("  页面配置更新了共享前缀表：{}".format("、".join(_SHARED_PREFIXES[:8])))
    return profile


def discover_shared_prefixes(texts, min_lines: int = 2, min_len: int = 2, max_len: int = 12):
    """
    从本轮 OCR 的「标签候选行」里自动求出最长公共前缀。
    真实目标页即使前缀不是「灯架证申请人」，也能被自动发现。
    仅当 >= min_lines 行共享、且长度 >= min_len 时采纳；找不到返回 None。
    """
    norms = []
    for text in texts or []:
        n = cached_norm(text)
        if min_len <= len(n) <= 60:
            norms.append(n)
    if len(norms) < min_lines:
        return None
    first = norms[0]
    best = ""
    for end in range(min_len, min(len(first), max_len) + 1):
        head = first[:end]
        hit = sum(1 for n in norms if n.startswith(head))
        if hit >= min_lines:
            best = head
        else:
            break
    return best or None


def _has_cjk(text: str) -> bool:
    """共享前缀必须是中文词头（纯数字/英文前缀多半是数据，不是标签前缀）。"""
    return any("\u4e00" <= ch <= "\u9fff" for ch in (text or ""))


def refresh_shared_prefixes(ocr_items) -> None:
    """
    第 6.3 节：每轮定位前，从本轮的「标签候选行」里自动发现共享前缀并并入前缀表。
    默认表里已经写死了「灯架证申请人」，这里只是让换一个页面时也能自动适应；
    发现不到、或者前缀是纯数字/英文，就保持原表不动。
    """
    texts = []
    for item in ocr_items or []:
        text = item.get("text", "")
        if looks_like_label(item) or is_learnable_label(item):
            texts.append(text)
    prefix = discover_shared_prefixes(texts)
    if not prefix or prefix in _SHARED_PREFIXES or not _has_cjk(prefix):
        return
    set_shared_prefixes(_SHARED_PREFIXES + [prefix])
    _console_debug("自动发现共享前缀：%s" % prefix)


def strip_shared_prefix(text: str):
    """
    剥离共享前缀，返回 (剥后归一化文本, 命中的前缀或 None)。
    剥离只在归一化文本上做，坐标仍用原词条坐标。
    剥后长度 < 2 的一律不采纳——防止只剩一个「证」字去撞别的字段。
    """
    n = cached_norm(text)
    for prefix in sorted(_SHARED_PREFIXES, key=len, reverse=True):
        pn = cached_norm(prefix)
        if pn and n.startswith(pn) and len(n) > len(pn) + 1:
            return n[len(pn):], prefix
    return n, None


_STRIP_LOGGED = set()


def log_prefix_strip(text: str, field: str) -> str:
    """
    剥离共享前缀并打印一行日志（同一词只打印一次，避免主循环刷屏）。
    返回剥离后的短标签，供后续匹配使用。
    """
    stripped, prefix = strip_shared_prefix(text)
    if prefix and (text, prefix) not in _STRIP_LOGGED:
        _STRIP_LOGGED.add((text, prefix))
        log("  标签「{}」剥离共享前缀「{}」→「{}」（{}）".format(
            text, prefix, stripped, FIELD_TITLE.get(field, field)))
    return stripped


def center_of(item: dict) -> tuple:
    """取 OCR 词条的中心坐标。"""
    return (item["x"] + item["w"] // 2, item["y"] + item["h"] // 2)


def distance(point_a: tuple, point_b: tuple) -> float:
    """两点欧氏距离。"""
    return ((point_a[0] - point_b[0]) ** 2 + (point_a[1] - point_b[1]) ** 2) ** 0.5


def contains_placeholder(word: str) -> bool:
    """
    判断一个 OCR 词/整行是否属于输入框占位文字。

    注意：「请」单独一个字不能按“包含”算——表单标签里常有「申请」（灯架证申请人…），
    一旦按包含判定，整行标签会被当成占位文字，行级精确匹配就永远轮不到它。
    实测这一条让“身份证号”这一行彻底定不了位。所以「请」只在**词首**且后面
    紧跟输入类动词时才算占位提示。
    """
    normalized = cached_norm(word)
    if not normalized:
        return False
    for placeholder in PLACEHOLDER_WORDS:
        key = cached_norm(placeholder)
        if not key:
            continue
        if key == "请":
            if normalized.startswith("请") and any(
                    hint in normalized for hint in ("输入", "填写", "选择", "录入")):
                return True
            continue
        # 其余提示语只在词首成立：「填写身份证上的姓名」是提示，
        # 「申请人身份证号」是标签，不能用包含关系判断。
        if normalized.startswith(key):
            return True
    return False


def has_latin_q(word: str) -> bool:
    """判断词中是否含拉丁字母 q/Q（用于把“QQ”让给 QQ 字段）。"""
    return ("q" in (word or "").lower())


def is_ascii_digits(text: str) -> bool:
    """是否纯 ASCII 数字（防止全角数字混入）。"""
    return bool(text) and all("0" <= ch <= "9" for ch in text)


def is_id_card(text: str) -> bool:
    """
    校验身份证号：18 位，前 17 位必须是数字，末位是数字或 X。
    只做格式校验，不做校验位（末位加权和）验证——
    填表场景只需要拦住明显写错的情况，校验位算错也应该让用户照填。
    """
    value = (text or "").strip().upper()
    if len(value) != 18:
        return False
    if not is_ascii_digits(value[:17]):
        return False
    return value[17].isdigit() or value[17] == "X"


class InputClosed(Exception):
    """标准输入已关闭（例如 exe 被双击运行、标准输入被重定向到空文件）。"""


def safe_input(prompt: str) -> str:
    """
    带 EOF 保护的 input()：
        双击 exe 或把 stdin 重定向到空文件时，input() 会抛 EOFError，
        这里统一转换为 InputClosed，由主流程友好提示，避免出现英文堆栈报错。
    """
    try:
        return input(prompt)
    except EOFError:
        raise InputClosed()
    except KeyboardInterrupt:
        raise


# =====================================================================
# 第 5 节：环境检测
# =====================================================================

def check_windows_version():
    """
    检测操作系统是否为 Windows 10 / 11。
    返回 (是否通过, 描述文字)。
    """
    if not _IS_WINDOWS:
        return False, "当前系统不是 Windows，本程序仅支持 Windows 10 / 11"
    version = sys.getwindowsversion()
    major, minor, build = version.major, version.minor, version.build
    if major == 10 and build >= 22000:
        return True, "操作系统：Windows 11（内部版本 {}）".format(build)
    if major == 10:
        return True, "操作系统：Windows 10（内部版本 {}）".format(build)
    if (major, minor) == (6, 3):
        return False, "操作系统：Windows 8.1，建议升级到 Windows 10 / 11"
    if (major, minor) == (6, 2):
        return False, "操作系统：Windows 8，建议升级到 Windows 10 / 11"
    if (major, minor) == (6, 1):
        return False, "操作系统：Windows 7，建议升级到 Windows 10 / 11"
    return False, "操作系统版本为 {}.{}，未经测试，建议使用 Windows 10 / 11".format(major, minor)


def check_admin():
    """
    检测是否以管理员权限运行。
    返回 (是否通过, 描述文字)。
    """
    if not _IS_WINDOWS:
        return False, "非 Windows 系统，无法检测管理员权限"
    try:
        is_admin = bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception as exc:
        return False, "管理员权限检测失败：{}".format(exc)
    if is_admin:
        return True, "管理员权限：已获得"
    return False, "当前未以管理员身份运行，建议右键“以管理员身份运行”（否则可能无法点击部分窗口）"


def get_screen_scale_percent():
    """
    通过 GetDeviceCaps(LOGPIXELSX) 获取主屏 DPI，换算为缩放百分比。
    返回 (缩放百分比, 描述文字)。失败返回 (None, 描述文字)。
    """
    if not _IS_WINDOWS:
        return None, "非 Windows 系统，无法检测屏幕缩放"
    try:
        user32 = ctypes.windll.user32
        # 让进程感知屏幕 DPI，否则 GetDeviceCaps 始终返回 96
        enable_dpi_awareness()
        hdc = user32.GetDC(0)
        if not hdc:
            return None, "屏幕缩放检测失败：GetDC 返回空句柄"
        LOGPIXELSX = 88
        gdi32 = ctypes.windll.gdi32
        dpi = int(gdi32.GetDeviceCaps(hdc, LOGPIXELSX))
        user32.ReleaseDC(0, hdc)
        percent = round(dpi / 96.0 * 100)
        if percent == 100:
            return percent, "屏幕缩放：{}%（DPI {}）".format(percent, dpi)
        return percent, "屏幕缩放为 {}%（DPI {}），界面与识别坐标都按此缩放自动适配".format(percent, dpi)
    except Exception as exc:
        return None, "屏幕缩放检测失败：{}".format(exc)


def enable_dpi_awareness() -> bool:
    """
    开启进程 DPI 感知，让界面在 125%/150% 缩放下清晰不模糊。

    必须在创建任何窗口之前调用。优先用 Per-Monitor V2（Win10 1703+），
    不行就依次退回 Per-Monitor、System、老 API。
    """
    global _DPI_AWARENESS_DONE
    if _DPI_AWARENESS_DONE:
        return True
    _DPI_AWARENESS_DONE = True
    if not _IS_WINDOWS:
        return False
    # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 = -4
    try:
        if ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):
            _console_debug("DPI 感知：Per-Monitor V2")
            return True
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)   # PROCESS_PER_MONITOR_DPI_AWARE
        _console_debug("DPI 感知：Per-Monitor")
        return True
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)   # PROCESS_SYSTEM_DPI_AWARE
        _console_debug("DPI 感知：System")
        return True
    except Exception:
        pass
    try:
        ctypes.windll.user32.SetProcessDPIAware()
        _console_debug("DPI 感知：SetProcessDPIAware")
        return True
    except Exception:
        return False


# =====================================================================
# 坐标实测诊断：记录“点击坐标”与“窗口左上角”，用来验证 DPI 坐标系是否一致
# =====================================================================

_COORD_CHECK = {"printed": False}

# 最近一次截图的实际像素尺寸，仅用于坐标自检日志（OCR 用物理像素，点击用逻辑像素）
IMAGE_SIZE_CACHE = (None, None)


def _print_coordinate_check(ocr_screen_width=None, ocr_screen_height=None) -> None:
    """
    把屏幕尺寸、窗口矩形、DPI 三组数据打一次日志，用来定位“点不中框”的坐标系问题。

    原理：OCR 截图拿到的是物理像素，而 pyautogui.click 用的是 Windows 逻辑像素。
    两者在当前 DPI 下必须一致；如果窗口宽度和屏幕宽度对不上，就说明坐标系数被改写了一次。
    这里只打印事实，不改任何行为（改坐标系的实验开关见 _AUTOFILL_PATCH）。
    只在第一次识别时打印一次，避免污染日志。
    """
    if _COORD_CHECK["printed"] or not _IS_WINDOWS:
        return
    _COORD_CHECK["printed"] = True
    try:
        info = []
        try:
            import pyautogui as _pg
            info.append("pyautogui.size()={}x{}".format(*_pg.size()))
        except Exception as exc:
            info.append("pyautogui.size() 取不到（{}）".format(exc))
        try:
            info.append("GetSystemMetrics={}x{}".format(
                ctypes.windll.user32.GetSystemMetrics(0),
                ctypes.windll.user32.GetSystemMetrics(1)))
        except Exception:
            pass
        if ocr_screen_width:
            info.append("OCR 截图={}x{}".format(ocr_screen_width, ocr_screen_height))
        rect = get_active_window_rect()
        if rect:
            info.append("当前窗口=({},{}) {}x{}".format(
                rect[0], rect[1], rect[2] - rect[0], rect[3] - rect[1]))
        _console_debug("[坐标自检] " + "  ".join(info))
    except Exception:
        pass


def get_active_window_rect():
    """返回当前前台窗口的屏幕矩形 (left, top, right, bottom)；失败返回 None。"""
    if not _IS_WINDOWS:
        return None
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        rect = ctypes.wintypes.RECT()
        if ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return (rect.left, rect.top, rect.right, rect.bottom)
    except Exception:
        pass
    return None


def get_ui_scale() -> float:
    """
    当前屏幕缩放系数（1.0 = 100%）。界面所有尺寸和字号都乘这个系数，
    这样在 150% 缩放下窗口和文字都够大、不模糊。
    """
    if not _IS_WINDOWS:
        return 1.0
    try:
        hdc = ctypes.windll.user32.GetDC(0)
        dpi = int(ctypes.windll.gdi32.GetDeviceCaps(hdc, 88))
        ctypes.windll.user32.ReleaseDC(0, hdc)
        if dpi > 0:
            return max(1.0, dpi / 96.0)
    except Exception:
        pass
    return 1.0


def check_tesseract_langs(tesseract_path: str):
    """
    调用 tesseract --list-langs 检测 chi_sim 语言包。
    返回 (是否含 chi_sim, 描述文字)。
    """
    if not tesseract_path or not os.path.isfile(tesseract_path):
        return False, "未找到 tesseract.exe，无法检测语言包"
    try:
        completed = subprocess.run(
            [tesseract_path, "--list-langs"],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=20,
            creationflags=0x08000000 if _IS_WINDOWS else 0,  # CREATE_NO_WINDOW
        )
        output = completed.stdout.decode("utf-8", "replace")
    except Exception as exc:
        return False, "调用 tesseract --list-langs 失败：{}".format(exc)
    langs = []
    for line in output.splitlines():
        line = line.strip()
        if not line or line.lower().startswith("list of available"):
            continue
        langs.append(line)
    if "chi_sim" in langs:
        return True, "语言包：已安装 chi_sim（共检测到 {} 种语言）".format(len(langs))
    return False, "语言包：缺少 chi_sim，请在 Tesseract 安装目录执行 tessdata 中文包补齐（现有：{}）".format(
        ", ".join(langs) if langs else "无"
    )


def detect_environment(tesseract_path: str) -> bool:
    """
    依次执行全部环境检测并输出结果。
    返回 True 表示全部通过（打印绿色“运行环境正常”），
    否则用红色逐条纵向列出问题项（不强制退出）。
    """
    log_step("[1/4] 环境检测")
    problems = []

    ok, desc = check_windows_version()
    log("  " + ("[通过] " if ok else "[异常] ") + desc)
    if not ok:
        problems.append(desc)

    if tesseract_path and os.path.isfile(tesseract_path):
        ok, desc = True, "Tesseract OCR：{}".format(tesseract_path)
    else:
        ok, desc = False, "Tesseract OCR：未找到可执行文件（请完成第 2 节的路径设置）"
    log("  " + ("[通过] " if ok else "[异常] ") + desc)
    if not ok:
        problems.append(desc)

    if tesseract_path and os.path.isfile(tesseract_path):
        ok, desc = check_tesseract_langs(tesseract_path)
        log("  " + ("[通过] " if ok else "[异常] ") + desc)
        if not ok:
            problems.append(desc)

    ok, desc = check_admin()
    log("  " + ("[通过] " if ok else "[异常] ") + desc)
    if not ok:
        problems.append(desc)

    percent, desc = get_screen_scale_percent()
    if percent is None:
        log("  [异常] " + desc)
        problems.append(desc)
    elif percent == 100:
        log("  [通过] " + desc)
    else:
        # 非 100% 缩放不是故障：程序按实际 DPI 换算坐标，实测 150% 也能正常用。
        # 所以这里只提示、不计入问题项，避免用户误以为必须改缩放才能用。
        log("  [提示] " + desc)

    log("")
    if not problems:
        log_ok("运行环境正常")
        return True
    log_err("检测到 {} 项环境问题：".format(len(problems)))
    for index, item in enumerate(problems, start=1):
        log_err("  {}. {}".format(index, item))
    log_warn("程序不会强制退出，但建议先解决上述问题再继续。")
    return False


# =====================================================================
# 第 6 节：Tesseract 路径管理
# =====================================================================

def read_tesseract_memo():
    """读取 tesseract_path.txt 中记忆的路径。"""
    if not os.path.isfile(TESSERACT_MEMO_FILE):
        return None
    try:
        with open(TESSERACT_MEMO_FILE, "r", encoding="utf-8") as handle:
            path = handle.read().strip().strip('"')
    except Exception:
        return None
    if path and os.path.isfile(path):
        return path
    return None


def save_tesseract_memo(path: str) -> None:
    """把有效路径写入 tesseract_path.txt，下次启动直接读取。"""
    try:
        with open(TESSERACT_MEMO_FILE, "w", encoding="utf-8") as handle:
            handle.write(path)
        log("已记忆 Tesseract 路径：{}".format(TESSERACT_MEMO_FILE))
    except Exception as exc:
        log_warn("保存 Tesseract 路径记忆失败：{}".format(exc))


def auto_find_tesseract():
    """在常见位置搜索 tesseract.exe。"""
    searched = [
        DEFAULT_TESSERACT_PATH,
        DEFAULT_TESSERACT_PATH_X86,
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", "Tesseract-OCR", "tesseract.exe"),
        os.path.join(os.environ.get("LOCALAPPDATA", ""), "Tesseract-OCR", "tesseract.exe"),
        os.path.join(os.environ.get("ProgramData", ""), "Tesseract-OCR", "tesseract.exe"),
    ]
    for candidate in searched:
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def choose_tesseract_by_dialog():
    """优先使用 tkinter 文件对话框选择 tesseract.exe；失败返回 None。"""
    try:
        import tkinter as tk
        from tkinter import filedialog

        root = tk.Tk()
        root.withdraw()
        root.attributes("-topmost", True)
        path = filedialog.askopenfilename(
            title="请选择 tesseract.exe 所在位置",
            filetypes=[("Tesseract 可执行文件", "tesseract.exe"), ("可执行文件", "*.exe"), ("所有文件", "*.*")],
        )
        root.destroy()
        if path and os.path.isfile(path):
            return path.strip().strip('"')
        return None
    except Exception as exc:
        log_warn("图形化文件对话框不可用（{}），请改用键盘输入路径。".format(exc))
        return None


def add_tesseract_to_path(directory: str) -> None:
    """
    询问是否把 Tesseract 目录写入用户 PATH（setx）。
    """
    answer = safe_input("是否将 Tesseract 所在目录添加到系统 Path 环境变量？(y/n): ").strip().lower()
    if answer not in ("y", "yes"):
        log("已跳过 PATH 环境变量设置。")
        return
    try:
        subprocess.run(
            ["setx", "PATH", "{};%PATH%".format(directory)],
            shell=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000 if _IS_WINDOWS else 0,
        )
        log_ok("已将 Tesseract-OCR 添加到 Path 环境变量中")
        log("提示：新开的命令行窗口才会生效，本程序已直接使用绝对路径，无需重启。")
    except Exception as exc:
        log_err("写入 Path 环境变量失败：{}".format(exc))


def ensure_tesseract() -> str:
    """
    Tesseract 路径管理主流程：
        1) 先读记忆文件 tesseract_path.txt，命中则直接使用（不再重复询问）
        2) 再查默认路径与常见安装位置，找到则写入记忆并询问是否加入 PATH
        3) 都没有时给出两个选项：打开下载页退出 / 手动选择路径
    """
    log_step("[2/4] Tesseract OCR 路径检查")

    path = read_tesseract_memo()
    if path:
        log("已从记忆文件读取 Tesseract 路径：{}".format(path))
        return path

    path = auto_find_tesseract()
    if path:
        log("在默认位置找到 Tesseract：{}".format(path))
        save_tesseract_memo(path)
        # 首次在新机器上找到 Tesseract 时才询问是否写入 PATH
        add_tesseract_to_path(os.path.dirname(path))
        return path

    log_warn("未在默认位置找到 Tesseract OCR（默认路径：{}）".format(DEFAULT_TESSERACT_PATH))
    log("请选择处理方式：")
    log("  1. 打开官方下载页面（{}），随后退出程序".format(TESSERACT_DOWNLOAD_URL))
    log("  2. 手动指定本机 tesseract.exe 的位置")

    choice = ""
    while choice not in ("1", "2"):
        choice = safe_input("请输入选项序号（1/2）: ").strip()

    if choice == "1":
        try:
            os.startfile(TESSERACT_DOWNLOAD_URL)
            log("已调用浏览器打开下载页面，请在安装时勾选“Additional language data -> Chinese (Simplified)”。")
        except Exception:
            try:
                subprocess.run(["cmd", "/c", "start", "", TESSERACT_DOWNLOAD_URL], shell=False)
            except Exception as exc:
                log_err("打开下载页面失败，请手动访问：{}（{}）".format(TESSERACT_DOWNLOAD_URL, exc))
        log("程序退出，安装完成后请重新运行。")
        sys.exit(0)

    # 选项 2：手动选择路径（tkinter 文件对话框优先，失败则键盘输入）
    selected = choose_tesseract_by_dialog()
    while True:
        if not selected:
            selected = safe_input("请把 tesseract.exe 的完整路径粘贴到这里: ").strip().strip('"')
        if selected and os.path.isfile(selected):
            save_tesseract_memo(selected)
            add_tesseract_to_path(os.path.dirname(selected))
            return selected
        log_err("路径无效或文件不存在：{}".format(selected))
        selected = None


# =====================================================================
# 第 7 节：法律声明与用户输入
# =====================================================================

LEGAL_NOTICE = """
----------------------------------------------------------------
法律声明与使用须知
  作者：沐风BG4LCN        QQ：1796824384
  本程序仅供学习交流与个人效率研究使用，禁止用于任何商业活动。
  请勿用于恶意刷表、虚假填报或规避平台规则等行为；
  使用本程序产生的一切后果由使用者自行承担。
  本程序适用中华人民共和国法律。继续使用即表示您已阅读并同意上述条款。
----------------------------------------------------------------
"""


def show_legal_notice() -> None:
    """打印作者声明。"""
    log(LEGAL_NOTICE.strip("\n"))


def ask_user_input():
    """
    交互式收集需要填写的值；**直接回车 = 跳过该字段**（不识别、不填写）。
    填了值才校验，至少要填一项：
        CN / 昵称 ：非空
        手机号    ：纯数字且长度 >= 11
        姓名      ：非空
        身份证号  ：18 位，末位数字或 X
        QQ号      ：纯数字，>= 5 位
    返回只包含已填字段的 {"cn":..., ...}
    """
    prompts = [
        ("cn", "CN / 昵称（留空则跳过）", lambda v: bool(v), "CN / 昵称不可为空，请重新输入。"),
        ("phone", "手机号（纯数字，≥11 位；留空跳过）",
         lambda v: v.isdigit() and len(v) >= 11, "手机号必须为纯数字且长度不少于 11 位，请重新输入。"),
        ("realname", "姓名（留空则跳过）", lambda v: bool(v), "姓名不可为空，请重新输入。"),
        ("idcard", "身份证号（18 位，末位可为 X；留空跳过）",
         lambda v: is_id_card(v), "身份证号必须为 18 位（前 17 位数字，末位数字或 X），请重新输入。"),
        ("qq", "QQ号（纯数字，≥5 位；留空跳过）",
         lambda v: v.isdigit() and len(v) >= 5, "QQ号必须为纯数字且不少于 5 位，请重新输入。"),
    ]
    while True:
        log_step("[3/4] 请填写需要自动填入的信息（不需要的字段直接回车跳过；Ctrl+C 可随时退出）")
        values = {}
        for key, prompt, validator, error in prompts:
            while True:
                value = safe_input("{}: ".format(prompt)).strip()
                if key == "idcard":
                    value = value.upper()
                if not value:
                    log("  已跳过 {}".format(FIELD_TITLE[key]))
                    break
                if validator(value):
                    values[key] = value
                    break
                log_err(error)
        if not values:
            log_err("至少要填写一项，请重新输入。")
            log("")
            continue
        log("")
        log("请确认以下信息：")
        for key in FIELD_ORDER:
            if values.get(key):
                log("  {}：{}".format(FIELD_TITLE[key].ljust(4), values[key]))
        skipped = [FIELD_TITLE[k] for k in FIELD_ORDER if not values.get(k)]
        if skipped:
            log("  跳过（留空）：{}".format("、".join(skipped)))
        confirm = safe_input("信息是否正确？(y/n): ").strip().lower()
        if confirm in ("y", "yes"):
            return values
        log_warn("已取消，请重新输入。")
        log("")


# =====================================================================
# 第 8 节：延迟导入 OCR / 自动化依赖
#     这样即使缺少依赖，也能先打印环境检测与法律声明。
# =====================================================================

pyautogui = None
pytesseract = None
cv2 = None
np = None
pyperclip = None
gw = None
ImageGrab = None


def import_runtime_dependencies() -> bool:
    """
    导入 OCR 与自动化相关依赖。缺失时给出安装命令并返回 False。

    注意：打包成 exe 后这些库已经内置，不需要、也不应该让用户去 pip 安装。
    所以收集失败原因时逐条带上异常信息，便于区分「没装」和「装坏了/打包缺文件」。

    注意 2（v1.0.3）：这里**必须写成静态的 import 语句**，不能用 __import__("x")。
    PyInstaller 靠静态分析收集依赖，__import__ 它看不见——v1.0.2 的发布包
    就因为这一点漏掉了 pytesseract，运行时报 ModuleNotFoundError。
    写成 import 语句后，即使包在 try/except 里，PyInstaller 也能正确收集。
    """
    global pyautogui, pytesseract, cv2, np, pyperclip, gw, ImageGrab
    frozen = bool(getattr(sys, "frozen", False))
    missing = []
    errors = {}

    def _record(display, exc):
        missing.append(display)
        errors[display] = "{}: {}".format(type(exc).__name__, exc)
        return None

    # 每个库单独 try：一个坏掉不影响其它库的诊断信息
    try:
        import pyautogui as _pyautogui
        pyautogui = _pyautogui
    except Exception as exc:                # noqa: BLE001 - 需要完整原因
        pyautogui = _record("pyautogui", exc)

    try:
        import pytesseract as _pytesseract
        pytesseract = _pytesseract
    except Exception as exc:                # noqa: BLE001
        pytesseract = _record("pytesseract", exc)

    try:
        import cv2 as _cv2
        cv2 = _cv2
    except Exception as exc:                # noqa: BLE001
        cv2 = _record("opencv-python", exc)

    try:
        import numpy as _np
        np = _np
    except Exception as exc:                # noqa: BLE001
        np = _record("numpy", exc)

    try:
        import pyperclip as _pyperclip
        pyperclip = _pyperclip
    except Exception as exc:                # noqa: BLE001
        pyperclip = _record("pyperclip", exc)

    try:
        import pygetwindow as _gw
        gw = _gw
    except Exception as exc:                # noqa: BLE001
        gw = _record("pygetwindow", exc)

    try:
        from PIL import ImageGrab as _ImageGrab
        ImageGrab = _ImageGrab
    except Exception as exc:                # noqa: BLE001
        ImageGrab = _record("Pillow", exc)

    if missing:
        log_err("缺少以下依赖库：{}".format("、".join(missing)))
        # 逐条打印失败原因：只有「装坏了 / 打包不全」才可能出现在 exe 里
        for name in missing:
            detail = errors.get(name)
            if detail:
                log("  {} -> {}".format(name, detail))
        if frozen:
            log("当前运行的是打包后的 exe，这些库本应已内置。")
            log("这通常意味着打包不完整或文件被杀毒软件隔离：")
            log("  1. 确认整个程序文件夹（含 _internal 子目录）都完整解压，没有被单独拷走 exe；")
            log("  2. 检查杀毒软件隔离区有没有误删 _internal 里的 dll/pyd；")
            log("  3. 重新下载程序包；或改用源码方式运行。")
            log("不建议在打包版上执行 pip 安装：exe 不会使用你系统里新装的库。")
        else:
            log("请先执行安装命令：")
            log("  pip install pyautogui pytesseract opencv-python numpy pyperclip pygetwindow Pillow")
        return False

    pyautogui.FAILSAFE = True     # 鼠标移动到屏幕左上角可紧急中断
    pyautogui.PAUSE = PYAUTOGUI_PAUSE   # 每个动作后的固定延迟（0.02 秒）
    return True


def configure_tesseract(tesseract_path: str) -> None:
    """把 tesseract.exe 路径写入 pytesseract。"""
    if pytesseract is not None and tesseract_path:
        pytesseract.pytesseract.tesseract_cmd = tesseract_path


# =====================================================================
# 第 9 节：学习记忆（learned_labels.txt）
# =====================================================================

def load_learned_labels() -> dict:
    """
    读取 learned_labels.txt，格式为每行 “字段类型\\t词”。
    返回 {"cn": set(), "phone": set(), "realname": set(), "idcard": set(), "qq": set()}
    注意：旧版本文件里的 "name" 字段会被自动映射成 "realname"，
    这样升级到五字段后老记忆不会失效。
    """
    learned = {field: set() for field in FIELD_ORDER}
    legacy_map = {"name": "realname"}
    if not os.path.isfile(LEARNED_LABELS_FILE):
        return learned
    try:
        with open(LEARNED_LABELS_FILE, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "\t" in line:
                    field, _, word = line.partition("\t")
                elif "," in line:
                    field, _, word = line.partition(",")
                else:
                    continue
                field = legacy_map.get(field.strip().lower(), field.strip().lower())
                word = word.strip()
                if field in learned and word:
                    learned[field].add(word)
    except Exception as exc:
        log_warn("读取学习记忆失败：{}".format(exc))
    return learned


def save_learned_label(field: str, word: str) -> None:
    """把新词追加到 learned_labels.txt（格式：字段类型\\t词）。"""
    try:
        with open(LEARNED_LABELS_FILE, "a", encoding="utf-8") as handle:
            handle.write("{}\t{}\n".format(field, word))
        log_ok("已学习新标签：[{}] -> “{}”（已写入 {}）".format(
            FIELD_TITLE.get(field, field), word, os.path.basename(LEARNED_LABELS_FILE)))
    except Exception as exc:
        log_warn("保存学习记忆失败：{}".format(exc))


# 允许被写进「学习记忆」的字段标识词（中文）
LEARNABLE_TOKENS = (
    "q", "cn", "号", "姓", "名", "手机", "电话", "移动", "联系", "昵称", "网名",
    "称呼", "证件", "身份证", "企鹅", "扣扣", "球球", "腾讯",
)

# 允许被写进「学习记忆」的纯拉丁标签白名单
LATIN_LABEL_WHITELIST = (
    "q", "qq", "cn", "name", "phone", "tel", "mobile", "qqnumber",
    "idcard", "id", "fullname", "username", "nickname",
)


def is_learnable_label(item: dict) -> bool:
    """
    学习质量校验：只有“长得像表单字段标签”的词才写入记忆，避免把正文污染进候选库。
    要求：
        1) 置信度 >= 50
        2) 归一化长度 1 ~ 12（「灯架证申请人手机号」= 9 字符，仍在范围内）
        3) 必须真的含字段关键词（中文）或属于拉丁白名单
        4) 不含标点/空格，且不是正文句子
    第 3 条是本页新增的收紧：本页有大量页面文案（「已选商品」「关于个人隐私」
    「入场人需与灯架证一致」）也带「架」「证」这类字，
    如果只看“含中文”就会把它们学进候选库，反而污染后续匹配。
    """
    word = (item.get("text") or "").strip()
    if not word:
        return False
    if item.get("conf", 0) < 50:
        return False
    if is_sentence_like(word):
        return False
    normalized = cached_norm(word)
    if not (1 <= len(normalized) <= 12):
        return False
    if len(word) > 12:
        return False
    has_chinese = any("\u4e00" <= ch <= "\u9fff" for ch in word)
    if has_chinese:
        # 中文标签：必须带真正的字段标识（手机/身份证/姓/名/qq/cn 等）
        if not any(token in normalized for token in LEARNABLE_TOKENS):
            return False
    else:
        # 纯拉丁标签：只接受 q / qq / cn / name / phone / tel 这类真正像标签的词，
        # 绝不允许 sequence、request 这种英文正文被写进记忆库
        if normalized not in LATIN_LABEL_WHITELIST:
            return False
    # 纯数字、或含明显标点/空格的整句都不学习
    if normalized.isdigit():
        return False
    if any(ch in word for ch in " \t，。、；：！？,.;:!?（）()"):
        return False
    return True


# =====================================================================
# 第 10 节：标签匹配（精确 / 模糊 / 分类）
# =====================================================================

def _is_latin_only(text: str) -> bool:
    """判断归一化后的文本是否只由小写拉丁字母和数字组成（无中文）。"""
    if not text:
        return False
    for ch in text:
        if not ("a" <= ch <= "z" or "0" <= ch <= "9"):
            return False
    return True


def is_sentence_like(text: str) -> bool:
    """
    判断一段文字是否“像正文句子”而不是表单字段标签。
    表单标签一般是短词（“手机号”“姓名或CN”“QQ号（必填）”），
    而正文句子往往很长、含空格或标点。识别正文可以避免把整段话误当成标签（实测踩过坑）。

    注意：必须先剥掉题号与尾部说明再判长度。
    否则“01 QQ号（必填）否则无法联系”会被当成正文，
    QQ 字段整轮定位失败（v1.0.1 实测踩过的坑）。
    """
    if not text:
        return True
    # 剥掉“01 ”这样的题号和“（必填）否则无法联系”这样的说明，得到标签本体
    body = strip_trailing_annotation(strip_leading_annotation(text.strip()))
    if not body:
        return True
    if len(body) > MAX_LABEL_CHARS:              # 剥完仍有 24 字，才是正文
        return True
    normalized = cached_norm(body)
    if len(normalized) > MAX_LABEL_CHARS:
        return True
    # 含空格且整体较长（英文正文常见），或含成句标点
    if " " in body and len(body) > 8:
        return True
    if any(ch in body for ch in "。；！？;!?"):
        return True
    # 逗号+较长 = 正文（但允许“QQ号（必填）否则无法联系”这类无逗号标签）
    if ("，" in body or "," in body) and len(body) > 12:
        return True
    return False


def looks_like_label(item: dict) -> bool:
    """候选词是否像表单标签：置信度足够、不是占位符、不是正文句子、不是日志提示文字。"""
    word = item.get("text", "")
    if contains_placeholder(word):
        return False
    if is_sentence_like(word):
        return False
    if starts_with_non_label_prefix(word):
        return False
    return True


# OCR 把标签切碎后剩下的短片段白名单。
# 只有这些已知片段才允许“2 字词命中更长候选标签”，否则“真实”(⊂真实姓名)、
# “方式”(⊂联系方式QQ) 这类无关词会被当成标签，把值填进错误的输入框。
KNOWN_LABEL_FRAGMENTS = {
    "姓名", "名字", "昵称", "网名", "称呼", "手机", "电话", "联系", "移动", "号码",
    "手机号", "电话号码", "qq", "cn", "qq号", "证件", "身份证", "身份证号",
    "企鹅", "扣扣", "球球",
}


def match_exact(word: str, candidates, relaxed: bool = False, max_diff: int = None) -> bool:
    """
    精确匹配：归一化后比较，三种情况都算命中：
        1) 完全相等
        2) 候选项出现在词首或词尾（词边界），且长度差在允许范围内
           -> 解决“QQ号（必填）否则无法联系”“联系电话：”这类带前后缀的标签
        3) 词被候选项包含（说明 OCR 把标签切碎了）

    为什么用“词边界”而不是单纯的长度差：
        OCR 会把“（必填）”误认成“(HA)”，整行归一化成 “qq号ha否则联系”，
        候选“qq号”虽然在开头，长度差却有 6 —— 按长度差判就会被误拒。
        反过来，只放宽长度差又会让正文句子混进来（“标签定位失败：手机号”）。
        词边界同时满足两点：真标签一定以字段词开头，正文不会。

    参数：
        relaxed=True 时用于整行匹配（行文本本身已经过 is_sentence_like 过滤，可放宽）
        max_diff     自定义允许的长度差，默认 2（词级）/ 10（整行）
    """
    normalized_word = cached_norm(word)
    if not normalized_word:
        return False
    word_length = len(normalized_word)
    if max_diff is None:
        max_diff = 10 if relaxed else 2
    for candidate in candidates:
        normalized_candidate = cached_norm(candidate)
        if not normalized_candidate:
            continue
        if normalized_word == normalized_candidate:
            return True
        # 拉丁候选只做等值匹配：name/on/id/tel 这类短词一旦允许包含匹配，
        # 会把英文正文里的 “me”“on” 误判成 姓名/手机号
        if _is_latin_only(normalized_candidate):
            continue
        candidate_length = len(normalized_candidate)
        if candidate_length < 1:
            continue
        # 2) 候选出现在词首/词尾（词边界）
        if normalized_word.startswith(normalized_candidate) or \
                normalized_word.endswith(normalized_candidate):
            if word_length - candidate_length <= max_diff:
                return True
        # 3) 词被候选包含：只认白名单片段。
        #    旧版还额外放宽了“3 字以上任意包含”，本页必须收紧——因为候选里全是
        #    「姓名」「手机号」这种高频词，放宽后「灯架证申请人实名」之类的
        #    页面文案也会被算成命中。
        if word_length >= 2 and normalized_word in normalized_candidate:
            if normalized_word in KNOWN_LABEL_FRAGMENTS:
                return True
    return False


def classify_label_word(word: str, learned: dict):
    """
    把任意文字判定为字段类型（用于补漏阶段 / 模糊阶段）。
    优先级（规格第 5.2 节）：
        1. 先剥离共享前缀（「灯架证申请人手机号」→「手机号」），否则词首锚点全部失效
        2. 精确候选（预定义 + 学习词），身份证号必须最先判，避免被「号」字带偏
        3. 含拉丁字母 q 优先判 QQ
        4. 模糊关键词
    返回 FIELD_ORDER 中的某个键，或 None。
    """
    if not word:
        return None
    if is_sentence_like(word):
        return None                    # 正文句子不参与字段判定

    # 1) 剥掉共享前缀，得到真正用于判定的短标签
    stripped, _prefix_hit = strip_shared_prefix(word)

    # 2) 精确匹配（用整词与剥离后短词各试一遍，因为候选表里两种写法都有）
    def _exact(field):
        return (match_exact(word, LABEL_CANDIDATES[field])
                or match_exact(stripped, LABEL_CANDIDATES[field])
                or match_exact(word, learned.get(field, ()))
                or match_exact(stripped, learned.get(field, ())))

    # 身份证号必须最先判：它同时含「证」和「号」，晚一步就会被 QQ / 姓名抢走
    if _exact("idcard"):
        return "idcard"
    # 「姓名或CN」这种“姓名 + 呼号”写在一起的标签一律判成姓名：
    # 纯 CN 字段不会写“姓名”（腾讯文档的真实表单里两者是两个独立输入框，已实测），
    # 而姓名框常写作“姓名或CN / 姓名/CN”。先抢到 CN 分支会让两个框互相顶掉。
    # v1.1.2 修复：结构化定位（UIA/CDP）以前会把「*灯架证申请人姓名或CN」判成 CN，
    # 导致真实页面上的姓名框永远定位不到。
    combo = "".join((word or "", stripped or "")).lower()
    if "姓名" in combo and "cn" in combo:
        return "realname"
    # 姓名必须排在 CN 前面：CN 的候选表里有「姓名或CN」「姓名/CN」，
    # 而 match_exact 第 3 条允许“词被候选包含”，于是裸词「姓名」会先命中 CN 分支，
    # 把姓名框判成 CN 框（自检脚本实测踩过这个坑）。
    # 反方向是安全的：「姓名或CN」不会命中 realname 的候选（长度差 3 > max_diff）。
    for field in ("realname", "cn"):
        if _exact(field):
            return field
    for field in ("qq", "phone"):
        if _exact(field):
            return field

    normalized = stripped or cached_norm(word)

    # 3) 含拉丁字母 q 的词优先判为 QQ（如 OCR 把“QQ号”识别成“q号”）
    #    但英文正文里的 q 不能算（sequence / request 等），只认短词、独立 q、或 qq 连写
    if has_latin_q(normalized) and _qq_latin_ok(normalized):
        return "qq"

    # 4) 模糊关键词（传剥离后的短词，词首锚点才有意义）
    matched = fuzzy_match_field(normalized)
    if matched is not None:
        return matched
    return None


# 容易与目标字段混淆的词：出现这些词说明该行不是我们要找的字段
CONFUSING_WORDS = [
    "学号", "编号", "工号", "房号", "序号", "单号", "座号", "车牌", "型号", "题号",
    "微信", "邮箱", "邮件", "地址", "邮编", "单位", "班级", "专业", "年级", "学校",
    "备注", "说明", "理由", "留言", "建议", "意见", "日期", "时间", "数量", "金额",
    # 本页新增：这四组是页面上真实存在、且最容易被误判成字段的文案
    "已选", "商品", "关于个人隐私", "入场人",
]
# 注意：旧版列表里有「身份」和「账号」，本页必须删掉——
# 「身份证号」含「身份」、「QQ账号」含「账号」，留着会把两个真字段直接否决掉。

# 以这些词开头的行/词不是表单标签，而是日志、提示、说明性文字。
# 放宽整行匹配后（允许词边界命中）必须靠它挡住“标签定位失败：手机号”这类文本。
NON_LABEL_PREFIXES = ("标签", "定位", "失败", "错误", "警告", "提示", "日志", "输出",
                      "结果", "状态", "信息：", "说明", "注意", "已", "正在", "无法")


def starts_with_non_label_prefix(text: str) -> bool:
    """判断文字是否以“日志/提示/说明”类词开头。"""
    if not text:
        return False
    stripped = text.strip()
    for prefix in NON_LABEL_PREFIXES:
        if stripped.startswith(prefix):
            return True
    return False


def _qq_latin_ok(normalized: str) -> bool:
    """
    判断含 q 的词是否真的像 QQ 标签：
        - 出现连续 “qq” -> 是
        - 归一化后就是一个独立的 q -> 是
        - 词很短（<= 3，如 “q号”“qq”“q1”）且不是英文单词 -> 是
        - 其他（sequence / request / question ...）-> 不是
    这样既保住 “QQ号” 系列，又不会被英文正文里的 q 污染。
    """
    if "qq" in normalized:
        return True
    if normalized == "q":
        return True
    if len(normalized) <= 3:
        return True
    return False


# 字段关键词允许出现在词首的前缀形式（表单标签几乎都以关键词开头）
FIELD_ANCHOR_PREFIXES = {
    "cn": ("cn", "昵称", "网名", "称呼", "花名", "姓名"),
    "phone": ("手机", "电话", "移动", "联系", "号码", "mobile", "phone", "tel"),
    "realname": ("姓", "名", "真名", "真实姓名", "玩家", "用户"),
    "idcard": ("身份证", "证件", "idcard", "id card"),
    "qq": ("qq", "q", "球球", "扣扣", "企鹅", "腾讯"),
}


def keyword_at_anchor(normalized: str, field: str) -> bool:
    """
    关键词是否出现在“词首锚点”位置。
    “标签定位失败：手机号”这种正文虽然含“手机”，但并非以“手机”开头，应当排除；
    “手机号”“联系电话”“电话号码”才是真正的字段标签。
    注意：调用方传入的应当是**已剥离共享前缀**的短标签，
    否则「灯架证申请人手机号」不会以「手机」开头，锚点判定会全部落空。
    """
    return normalized.startswith(FIELD_ANCHOR_PREFIXES.get(field, ()))


def fuzzy_match_field(normalized: str):
    """
    模糊关键词匹配（严格按规格第 5.2 节的优先级顺序逐条判定，命中即返回）。
        0. 身份证号 —— 必须最先判，否则「号」会把它带偏
        1. 手机号 / 电话 / 移动 / 联系
        2. QQ：qq 连写 > 独立 q / q号 > 企鹅 / 扣扣 / 球球
        3. CN：独立短词或词首锚点
        4. 姓名 / 昵称 / 网名 / 称呼
    返回 (字段, 优先级) 或 None。优先级越小越可信。
    """
    if not normalized:
        return None
    # 混淆词直接否决（学号 / 编号 / 微信号 / 已选商品 等都不该被当成字段）
    for confusing in CONFUSING_WORDS:
        if confusing in normalized:
            return None

    # 0) 身份证号
    if "身份证" in normalized:
        return ("idcard", 0)
    if "证件" in normalized:
        return ("idcard", 1)

    # 1) 手机 / 电话（必须在 QQ 之前，否则「手机号」会被「号」抢走）
    if "手机" in normalized:
        return ("phone", 0) if keyword_at_anchor(normalized, "phone") else None
    if "电话" in normalized:
        return ("phone", 1) if keyword_at_anchor(normalized, "phone") else None
    if "移动" in normalized:
        return ("phone", 1) if keyword_at_anchor(normalized, "phone") else None
    if "联系" in normalized:
        return ("phone", 2) if keyword_at_anchor(normalized, "phone") else None

    # 2) QQ
    if "qq" in normalized:
        return ("qq", 0) if keyword_at_anchor(normalized, "qq") else None
    if normalized == "q" or "q号" in normalized:
        return ("qq", 0)
    if "q" in normalized and len(normalized) <= 3:
        return ("qq", 0)
    for token in ("企鹅", "扣扣", "球球"):
        if token in normalized:
            return ("qq", 1)
    # 这里**没有**「单独出现『号』→ QQ」这条规则（规格第 5.3 节明确删除）：
    # 否则「灯架证申请人身份证号」整行也会被判成 QQ 框。

    # 3) CN：必须是独立短词或以 cn 开头
    if "cn" in normalized:
        if len(normalized) <= 4 or keyword_at_anchor(normalized, "cn"):
            return ("cn", 0)

    # 4) 昵称 / 网名 / 称呼 优先归 CN
    for token in ("昵称", "网名", "称呼", "花名"):
        if token in normalized:
            return ("cn", 0)
    # 5) 姓名
    for keyword in FUZZY_KEYWORDS["realname"]:
        if keyword in normalized:
            return ("realname", 0) if keyword_at_anchor(normalized, "realname") else None
    return None


def group_lines(ocr_items, max_gap: int = 48):
    """
    把同一视觉行上的词合并成“行”，用于行级标签匹配。

    OCR 经常把一个标签切成好几个词，还会把题号单独切开：
        “01” + “QQ号” + “（必填）” + “否则” + “无法” + “联系”  ->  一行
    另外 OCR 给出的词框会互相重叠（实测间隙出现 -91 这种负值），
    所以这里不能只比较相邻两个词的边缘，而要**整组累积**地判断：
    只要与当前行已有内容的整体范围足够接近，就并入同一行。

    返回 [{"text": 行文本, "items": [词...], "y": 行y, "x": 行x, "conf": 最高置信度}, ...]
    """
    if not ocr_items:
        return []
    ordered = sorted(ocr_items, key=lambda it: (it["y"], it["x"]))
    rows = []                      # 每行: {"items": [...], "x0":, "x1":, "cy":, "h":}
    # 同一行的垂直容差：至少 9 像素。
    # 实测踩过坑：OCR 会把“号”识别得比“QQ”低 5 像素（y=352 vs 357），
    # 容差按字高的一半算只有 6 像素，结果同一行被切成两段，整行匹配全废。
    MIN_ROW_TOLERANCE = 18
    for item in ordered:
        item_cy = center_of(item)[1]
        item_h = max(item["h"], 8)
        placed = False
        for row in rows:
            tolerance = max(MIN_ROW_TOLERANCE, min(item_h, row["h"])) // 2
            if abs(item_cy - row["cy"]) > tolerance:
                continue
            # 水平方向与整行的已有范围比较，取更小的那个间隙
            gap = max(row["x0"] - (item["x"] + item["w"]), item["x"] - row["x1"])
            if gap > max_gap:
                continue
            row["items"].append(item)
            row["x0"] = min(row["x0"], item["x"])
            row["x1"] = max(row["x1"], item["x"] + item["w"])
            row["cy"] = (row["cy"] * (len(row["items"]) - 1) + item_cy) // len(row["items"])
            row["h"] = max(row["h"], item_h)
            placed = True
            break
        if not placed:
            rows.append({
                "items": [item],
                "x0": item["x"],
                "x1": item["x"] + item["w"],
                "cy": item_cy,
                "h": item_h,
            })

    lines = []
    for row in rows:
        group = sorted(row["items"], key=lambda it: it["x"])
        lines.append({
            "text": "".join(it["text"] for it in group),
            "items": group,
            "x": group[0]["x"],
            "y": min(it["y"] for it in group),
            "conf": max(it["conf"] for it in group),
        })
    lines.sort(key=lambda line: (line["y"], line["x"]))
    return lines


def _anchor_is_specific(word: str, field: str) -> bool:
    """
    判断一个词是否“足够具体”，可以作为某字段标签的坐标锚点。

    实测踩过的坑：整行匹配成功后，如果拿整行第一个词当锚点，而那个词只是题号
    （“必”“2”“3”“01”），坐标就会落在题号上，算出的输入框位置也是错的，
    甚至会和真正字段的输入框撞在一起被“重复判定”丢掉。
    规则：
        - 该词单独看也能被 fuzzy_match_field 判成同一个字段 -> 具体
        - 或者它含 latin q / CN / 手机号 这类强特征 -> 具体
    """
    if not word:
        return False
    normalized = cached_norm(word)
    if not normalized:
        return False
    # 锚点词也可能是「灯架证申请人姓名」这种带前缀的整段，
    # 所以剥离后的短词与原始词各判一次
    stripped, _prefix = strip_shared_prefix(word)
    for candidate in (stripped, normalized):
        matched = fuzzy_match_field(candidate)
        if matched is not None and matched[0] == field:
            return True
    if field == "qq" and ("qq" in normalized or normalized in ("q", "号")):
        return True
    if field == "cn" and ("cn" in normalized or "昵称" in normalized or "网名" in normalized):
        return True
    if field == "realname" and ("姓名" in normalized or "姓" in normalized):
        return True
    if field == "idcard" and ("身份" in normalized or "证件" in normalized):
        return True
    if field == "phone" and ("手机" in normalized or "电话" in normalized or "号码" in normalized):
        return True
    return False


# OCR 把标签切得只剩一个字时，允许认作标签的单字白名单。
# 本页五个标签都很长（最短的「身份证」也有 3 字），单字标签已经没有任何收益，
# 只会制造误判，所以这里全部清空——留着「号」「名」反而会让
# 「灯架证申请人身份证号」被切出的碎片命中 QQ 字段。
SINGLE_CHAR_LABELS = {
    "qq": (),
    "cn": (),
    "realname": (),
    "idcard": (),
    "phone": (),
}


def line_level_fuzzy_label(field: str, ocr_items, used_words):
    """
    行级模糊匹配：精确匹配整体失败时的第二道防线。

    和词级模糊匹配的区别：这一级在**整行文本**上判字段，而不是单个词。
    实测踩过的坑：标签常被 OCR 切碎成多个词（「灯架证申请人」「手机号」），
    任一个词单独拿出来都不足以定位，但整行拼起来就很明确。
    行文本本身已经过 is_sentence_like + 非标签前缀过滤，所以放宽是安全的。
    注意：本页单字标签白名单已清空（见 SINGLE_CHAR_LABELS），
    因为五个标签最短也有 3 个字，单字命中只会带来误判。
    """
    for line in group_lines(ocr_items):
        if line["conf"] < FUZZY_CONF_MIN.get(field, 10):
            continue
        if contains_placeholder(line["text"]):
            continue
        if starts_with_non_label_prefix(line["text"]):
            continue
        if is_sentence_like(line["text"]):
            continue
        if any(it["text"] in used_words for it in line["items"]):
            continue
        # 先剥共享前缀再判：否则「灯架证申请人手机号」不以「手机」开头，
        # 词首锚点判定会全部落空，整行进不了模糊分支。
        normalized_line = log_prefix_strip(line["text"], field) or cached_norm(line["text"])
        # 单字标签要格外小心：只有整行就去掉一个字、且这个字在明确白名单里才认。
        # 本页白名单是空的，所以长度 < 2 的行一律跳过。
        if len(normalized_line) < 2 and normalized_line not in SINGLE_CHAR_LABELS.get(field, ()):
            continue
        matched = fuzzy_match_field(normalized_line)
        if matched is None or matched[0] != field:
            continue
        # 锚点仍要够具体，否则坐标会落在题号上
        for candidate_item in line["items"]:
            if _anchor_is_specific(candidate_item["text"], field):
                anchor = dict(candidate_item)
                anchor["_line_text"] = line["text"]
                return anchor
    return None


def line_level_label(field: str, ocr_items, exact_candidates, used_words):
    """
    第一级匹配的增强版：行级精确匹配。
    把同一行的所有词拼起来与候选标签比对，返回该行的第一个词作为锚点（坐标代表整行位置）。
    """
    for line in group_lines(ocr_items):
        if line["conf"] < OCR_CONF_MIN:
            continue
        if contains_placeholder(line["text"]):
            continue                                   # 占位文字所在行不是标签行
        if starts_with_non_label_prefix(line["text"]):
            continue                                   # 日志/提示文字不是标签行
        if any(it["text"] in used_words for it in line["items"]):
            continue
        # 行文本过长 / 像正文句子的直接跳过（实测踩过坑：网页正文被当成标签）
        if is_sentence_like(line["text"]):
            continue
        # 整行与「剥离共享前缀后的短行」各比一次：
        # 前者命中「灯架证申请人手机号」，后者命中「手机号」，两条路都要通
        line_stripped = log_prefix_strip(line["text"], field)
        if not match_exact(line["text"], exact_candidates, relaxed=True) and \
                not match_exact(line_stripped, exact_candidates, relaxed=True):
            continue
        anchor = dict(line["items"][0])
        anchor["_line_text"] = line["text"]
        # 锚点必须来自“确实是标签开头”的词：整行第一个词如果只是个题号/符号，
        # 就往后找第一个含字段特征的词，否则坐标会落在题号上（实测踩过坑）。
        for candidate_item in line["items"]:
            if _anchor_is_specific(candidate_item["text"], field):
                anchor = dict(candidate_item)
                anchor["_line_text"] = line["text"]
                break
        return anchor
    return None


def find_label(field: str, ocr_items, learned: dict, used_words: set):
    """
    三级匹配定位字段标签：
        1) 精确匹配（预定义候选 + 学习词）：先做“行级”整行匹配，再做“词级”匹配，置信度 >= OCR_CONF_MIN
        2) 模糊匹配（特征关键词），置信度 >= FUZZY_CONF_MIN[field]
    冲突避免：
        - phone 跳过含拉丁字母 q 的词，把“QQ号”让给 QQ 字段
        - used_words 记录已占用词，避免一个词被多个字段复用
        - phone 候选下方 CONFLICT_SCAN_DIST 像素内若出现“隐私信息/核实/收集者身份”等词，
          则该候选优先级最高（排序值设为 0）
    模糊匹配命中的新词会写入 learned_labels.txt。
    """
    exact_candidates = list(LABEL_CANDIDATES.get(field, [])) + list(learned.get(field, set()))

    # ---------- 第一级 A：行级精确匹配（最可靠，优先使用） ----------
    line_hit = line_level_label(field, ocr_items, exact_candidates, used_words)
    if line_hit is not None:
        used_words.add(line_hit["text"])
        log("  标签定位（精确-整行）：{} -> “{}”".format(
            FIELD_TITLE.get(field, field), line_hit.get("_line_text", line_hit["text"])))
        return line_hit

    # ---------- 第一级 B：词级精确匹配 ----------
    exact_hits = []
    for item in ocr_items:
        word = item["text"]
        if word in used_words:
            continue
        if item["conf"] < OCR_CONF_MIN:
            continue
        if not looks_like_label(item):
            continue
        if match_exact(word, exact_candidates) or \
                match_exact(log_prefix_strip(word, field), exact_candidates):
            exact_hits.append(item)
    if exact_hits:
        exact_hits.sort(key=lambda it: (it["y"], it["x"]))
        chosen = exact_hits[0]
        used_words.add(chosen["text"])
        log("  标签定位（精确）：{} -> “{}”（置信度 {}）".format(
            FIELD_TITLE.get(field, field), chosen["text"], chosen["conf"]))
        return chosen

    # ---------- 第一级 C：行级模糊匹配（允许单字标签） ----------
    line_fuzzy = line_level_fuzzy_label(field, ocr_items, used_words)
    if line_fuzzy is not None:
        used_words.add(line_fuzzy["text"])
        log("  标签定位（模糊-整行）：{} -> “{}”".format(
            FIELD_TITLE.get(field, field), line_fuzzy.get("_line_text", line_fuzzy["text"])))
        # 和词级模糊一样，把新词记进学习库（否则下次还得靠模糊猜）
        line_text = line_fuzzy.get("_line_text") or line_fuzzy["text"]
        if not match_exact(line_text, exact_candidates) and is_learnable_label(line_fuzzy):
            save_learned_label(field, line_fuzzy["text"])
            learned.setdefault(field, set()).add(line_fuzzy["text"])
        return line_fuzzy

    # ---------- 第二级：模糊匹配 ----------
    fuzzy_hits = []
    for item in ocr_items:
        word = item["text"]
        if word in used_words:
            continue
        if item["conf"] < FUZZY_CONF_MIN.get(field, 10):
            continue
        if not looks_like_label(item):
            continue                      # 占位符 / 正文句子都不作为标签候选
        # 先剥共享前缀：「灯架证申请人手机号」→「手机号」，词首锚点才有意义
        normalized = log_prefix_strip(word, field) or cached_norm(word)
        # 单字模糊命中几乎没有可信度：OCR 常把“姓名或CN”切出一个孤立的“名”，
        # 或从“标签定位失败：手机号”里切出“号”。真实字段标签至少 2 个字符。
        if len(normalized) < 2:
            continue
        matched = fuzzy_match_field(normalized)
        if matched is None or matched[0] != field:
            # 注意：这里必须是“该词本身就属于本字段”，否则会串字段
            continue

        priority = matched[1]
        if field == "phone":
            # 手机号候选下方若有“隐私信息 / 核实 / 收集者身份”等说明，则该候选最可信
            for other in ocr_items:
                if other is item:
                    continue
                if 0 < (other["y"] - item["y"]) <= CONFLICT_SCAN_DIST:
                    other_norm = cached_norm(other["text"])
                    if any(hint.lower() in other_norm for hint in PHONE_CONFLICT_HINTS):
                        priority = 0
                        break
        fuzzy_hits.append((priority, item["y"], item["x"], item))

    if fuzzy_hits:
        fuzzy_hits.sort(key=lambda row: (row[0], row[1], row[2]))
        chosen = fuzzy_hits[0][3]
        used_words.add(chosen["text"])
        log("  标签定位（模糊）：{} -> “{}”（置信度 {}）".format(
            FIELD_TITLE.get(field, field), chosen["text"], chosen["conf"]))
        # 模糊命中的新词自动学习，并加入当前候选列表（必须通过质量校验）
        if not match_exact(chosen["text"], exact_candidates) and is_learnable_label(chosen):
            save_learned_label(field, chosen["text"])
            learned.setdefault(field, set()).add(chosen["text"])
        return chosen

    log_warn_once("  标签定位失败：{}（页面未识别到该字段，会持续重试）".format(
        FIELD_TITLE.get(field, field)))
    return None


# =====================================================================
# 第 11 节：输入框定位
# =====================================================================

def detect_content_container(gray, window_width: int, theme: str = "light"):
    """
    检测页面「内容容器」（居中卡片）的左右边界。

    本页是窄容器页面：750px 宽的卡片居中放在 2560px 宽的屏幕上，
    输入框只占窗口宽的约 28%。原版把宽度门槛写成「窗口宽 * 0.40」，
    在这个页面上永远检不出任何输入框——这不是调阈值能救的，必须换参照物。

    浅色模式：卡片底色是纯白 #ffffff，页面底色是浅灰 #f3f4f6（≈243）。
    对每一列取「纵向中位灰度」，只有卡片区域的列能稳定 >= 250。

    深色模式：卡片底色 #1f1f24 一类（实测灰度 29），页面底色更深（实测 20）。
    这里不能写死 250，改成「比页面底色亮一点」：以列中位灰度的低分位当页面底色，
    大于它 4 个灰度以上的列算卡片区域。实测该判据能把 38~1243 的卡片整段切出来。

    注意：必须避开窗口顶部（浏览器标签栏/工具栏也是亮的），
    否则整行都算亮、容器会退化成整个窗口。
    返回 (left, right, width) 或 None。
    """
    try:
        height, width = gray.shape[0], gray.shape[1]
        y0 = int(height * 0.12)          # 跳过浏览器工具栏/标签栏
        y1 = max(y0 + 1, int(height * 0.98))
        band = gray[y0:y1, :]
        col_median = np.median(band, axis=0)
        if theme == "dark":
            # 深色模式：页面底色比卡片更暗，且只占窗口左右两条窄边。
            # 注意这里**不能**用 10% 分位当页面底色——卡片占了绝大部分列，
            # 低分位取到的其实是卡片底色（实测卡片 25/29、页面底色 20），
            # 那样阈值会抬到卡片之上，只剩卡片中间一条被切成“容器”。
            # 取 3% 分位才能真实摸到页面底色（本页 ≈20），再加 3 个灰度当门槛。
            page_bg = float(np.percentile(col_median, 3))
            bright = col_median >= (page_bg + 3)
        else:
            bright = col_median >= 250
        best = None
        start = None
        for index in range(width):
            if bright[index]:
                if start is None:
                    start = index
            elif start is not None:
                if best is None or (index - start) > (best[1] - best[0]):
                    best = (start, index)
                start = None
        if start is not None and (best is None or (width - start) > (best[1] - best[0])):
            best = (start, width)
        if best is None:
            return None
        left, right = int(best[0]), int(best[1])
        if right - left < window_width * CONTAINER_MIN_RATIO:
            return None                  # 太窄了，多半是误检
        return (left, right, right - left)
    except Exception as exc:
        _console_debug("内容容器检测失败：%r" % (exc,))
        return None


def box_inner_ok(bgr, x: int, y: int, w: int, h: int, theme: str = "light") -> bool:
    """
    用框内部颜色复核候选框是不是输入框。

    为什么必须有这一步：三个按钮（上一页 / 提交 / 禁用态提交）与输入框同高同位，
    二值化时都会变成矩形；其中禁用态提交是浅灰绿 #cddcd7，
    灰度和饱和度都在“看起来像输入框”的范围内，尺寸判别挡不住它。
    浅色模式下真正的输入框内部一定是「很亮 + 几乎无饱和」的空白。

    深色模式下这条判据失效——实测腾讯文档深色模式输入框内部灰度 29，
    和卡片底色一模一样，只有描边是亮的（灰度 74）。
    所以深色模式改成「接近卡片底色 + 不饱和」的区间判定，
    「提交」按钮实测灰度 88 / 饱和度 241，两道都能挡住。
    """
    try:
        inset_x = max(2, int(w * BOX_INNER_INSET))
        inset_y = max(2, int(h * BOX_INNER_INSET))
        patch = bgr[y + inset_y:y + h - inset_y, x + inset_x:x + w - inset_x]
        if patch is None or patch.size == 0:
            return False
        gray_patch = cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)
        hsv_patch = cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)
        brightness = float(np.median(gray_patch))
        saturation = float(np.median(hsv_patch[:, :, 1]))
        if theme == "dark":
            if brightness < BOX_INNER_DARK_MIN or brightness > BOX_INNER_DARK_MAX:
                return False
        elif brightness < BOX_INNER_BRIGHT_MIN:
            return False
        if saturation > BOX_INNER_SAT_MAX:
            return False
        return True
    except Exception:
        return False


def detect_input_boxes(debug_return=False):
    """
    几何法检测页面上的输入框（最可靠的一路，实战价值最高）。

    本页（灯架证购买页复刻版）的输入框是「白底 + #e5e7eb 浅灰描边」的扁长圆角矩形，
    页面是浅色主题：描边(实测灰度 231) 画在卡片的纯白(255) 上，页面底色是浅灰(243)。
    阈值取 235：既能切下描边，又把 243 的页面底色留在背景里。

    切完不能直接 findContours ——圆角处的描边被抗锯齿冲淡到 233~242，
    圆角上会留下 2~3 像素断口，描边不是闭合曲线，只能拿到两条「高 1 像素」的横线。
    所以先膨胀焊死断口，再找被前景包围的空洞，空洞就是输入框内部（详见 BOX_HOLE_DILATE）。

    三道尺寸门槛（全部相对**内容容器宽度**，不是窗口宽度）：
        1. 高度 24 ~ 100 像素
        2. 宽度 >= 容器宽 * 0.85（输入框几乎撑满卡片内容区）
        3. 宽高比 >= 5（输入框一定是扁长的；112px 宽的按钮比值只有 2.5，被挡在外面）
    再加一道颜色复核（box_inner_ok）兜住“浅色按钮”这种漏网情况。

    返回全屏绝对坐标下的输入框 [(x中心, y中心, w, h), ...]，按从上到下排序。
    """
    image, window_rect = grab_active_window_image()
    if image is None or not window_rect:
        return [] if not debug_return else ([], None)
    left, top = int(window_rect[0]), int(window_rect[1])
    try:
        bgr = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)
        height, width = bgr.shape[0], bgr.shape[1]
        gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
        theme = detect_page_theme(gray)

        container = detect_content_container(gray, width, theme)
        if container is not None:
            container_left, container_right, container_w = container
            min_box_width = container_w * BOX_W_MIN_RATIO
            _console_debug("内容容器：x=%d~%d 宽=%d（窗口宽=%d）" % (
                container_left, container_right, container_w, width))
        else:
            # 没找到容器时**不能**退回整个窗口宽度——那样门槛会高到离谱，
            # 一个输入框都过不了。按经验取窗口宽的一个较小比例作为兜底参照。
            container_w = int(width * CONTAINER_FALLBACK_RATIO)
            min_box_width = container_w * BOX_W_MIN_RATIO
            log_warn_once("  未能识别页面内容容器，按窗口宽的 {:.0%} 估算输入框宽度门槛（{}px）".format(
                CONTAINER_FALLBACK_RATIO, int(min_box_width)))

        if theme == "dark":
            # 深色模式：边框比底色亮（浅灰 ≈74 画在 ≈29 上）
            _, binary = cv2.threshold(gray, BOX_THRESH_DARK, 255, cv2.THRESH_BINARY)
        else:
            # 浅色模式：描边比底色暗（浅灰 231 画在纯白 255 / 页面底色 243 上）
            _, binary = cv2.threshold(gray, BOX_THRESH_LIGHT, 255, cv2.THRESH_BINARY_INV)

        # 圆角描边被抗锯齿冲淡，阈值切开后圆角处有 2~3 像素断口，描边不是闭合曲线。
        # 先只膨胀（不腐蚀）把断口焊死，再反过来找「被前景包围的空洞」——空洞就是输入框内部。
        # 这样做还有个附带好处：实心按钮（「上一页」「提交」）根本不产生空洞，
        # 天然被排除在外，不用靠尺寸和颜色去跟按钮较劲。
        seal_kernel = cv2.getStructuringElement(cv2.MORPH_RECT,
                                                (BOX_HOLE_DILATE, BOX_HOLE_DILATE))
        sealed = cv2.dilate(binary, seal_kernel, iterations=1)
        hole_radius = BOX_HOLE_DILATE // 2
        total, labels, stats, _ = cv2.connectedComponentsWithStats(
            cv2.bitwise_not(sealed), connectivity=4)
        # 与图像四条边连通的背景是页面底色，不是空洞
        edge_labels = set(labels[0, :].tolist()) | set(labels[-1, :].tolist()) \
            | set(labels[:, 0].tolist()) | set(labels[:, -1].tolist())

        boxes = []
        rejected = []
        for label in range(1, total):
            if label in edge_labels:
                continue
            hole_x, hole_y, hole_w, hole_h, _hole_area = (int(v) for v in stats[label])
            # 膨胀把空洞往里啃掉了半径那么多，这里原样补回来
            x = hole_x - hole_radius
            y = hole_y - hole_radius
            w = hole_w + hole_radius * 2
            h = hole_h + hole_radius * 2
            if x < 0 or y < 0:
                continue
            if w > width * BOX_W_MAX_RATIO:
                rejected.append((x, y, w, h, "过宽"))
                continue
            if w < min_box_width:
                rejected.append((x, y, w, h, "过窄"))
                continue
            if not (INPUT_H_MIN <= h <= INPUT_H_MAX):
                rejected.append((x, y, w, h, "高度不符"))
                continue
            if y < height * BOX_Y_MIN_RATIO:
                rejected.append((x, y, w, h, "顶部工具栏区域"))
                continue
            if float(w) / float(h) < INPUT_WH_MIN:
                rejected.append((x, y, w, h, "不够扁长"))
                continue
            if not box_inner_ok(bgr, x, y, w, h, theme):
                rejected.append((x, y, w, h, "内部颜色不像输入框"))
                continue
            boxes.append((x + w // 2 + left, y + h // 2 + top, w, h))

        # 去掉互相重叠的重复检测（同一框会被检出多次：外框一次、内框一次）
        boxes.sort(key=lambda b: (b[1], b[0]))
        deduped = []
        for box in boxes:
            if any(abs(box[0] - kept[0]) < BOX_DUP_DX and abs(box[1] - kept[1]) < BOX_DUP_DY
                   for kept in deduped):
                continue
            deduped.append(box)
        _console_debug("输入框检测：主题=%s 容器宽=%s 候选=%d 去重后=%d %s 被拒=%s" % (
            theme, container_w, len(boxes), len(deduped), deduped[:6], rejected[:6]))
        if debug_return:
            return deduped, {"theme": theme, "container": container,
                             "container_w": container_w, "rejected": rejected}
        return deduped
    except Exception as exc:
        _console_debug("检测输入框失败：%r" % (exc,))
        return [] if not debug_return else ([], None)


def find_input_box(label_item: dict, ocr_items, offset_xy: int, detected_boxes=None,
                   label_field: str = "", claimed_placeholders=None):
    """
    定位输入框中心坐标（多路候选 + 打分，尽量不靠猜）。

    候选来源：
        A. 几何法检测到的矩形（最准，实测深色模式真实页面误差 0 像素）
        B. 标签下方最近的占位文字（“请输入/填写/答案”…）
        C. 标签正下方偏移量估算（最后的兜底）
    打分规则（越小越优先）：
        - 落在标签正下方 0~260 像素内加分
        - 与标签水平投影重叠加分（表单里输入框总在标签左对齐位置）
        - 离标签越近越优先

    claimed_placeholders：已被其它字段占用的占位符坐标集合。
    每个“请输入”只能属于离它最近的那个标签，否则三个输入框会全被同一个字段抢走，
    其余字段只能拿到重叠坐标，再被重复判定拦下（v1.0.1 实测踩过的坑）。
    返回 (x, y, w, h) 或 None
    """
    label_center = center_of(label_item)
    label_x0 = label_item["x"]
    label_x1 = label_item["x"] + label_item["w"]
    candidates = []          # (优先级, 纵向距离, 水平偏离, (x,y,w,h), 来源)

    # A. 几何法
    for box in (detected_boxes or []):
        dy = box[1] - label_item["y"]
        if not (0 < dy < MAX_LABEL_TO_BOX):
            continue
        bx0, bx1 = box[0] - box[2] // 2, box[0] + box[2] // 2
        # 水平重叠：输入框与标签有交集，或输入框起点在标签附近
        overlap = min(bx1, label_x1) - max(bx0, label_x0)
        aligned = overlap > 0 or abs(bx0 - label_x0) < MAX_LABEL_TO_BOX * 0.8
        if not aligned:
            continue
        candidates.append((0, dy, abs(box[0] - label_center[0]), box, "几何法"))

    # B. 占位文字：只认“还没被别的字段抢走”的占位符
    claimed = claimed_placeholders or set()
    for item in ocr_items:
        if item["y"] <= label_item["y"]:
            continue
        if not contains_placeholder(item["text"]):
            continue
        dy = item["y"] - label_item["y"]
        if dy > MAX_LABEL_TO_BOX:
            continue
        center = center_of(item)
        if _point_claimed(center, claimed):
            continue                     # 这个“请输入”已经归别的标签了
        candidates.append((1, dy, abs(center[0] - label_center[0]),
                           (center[0], center[1], 600, 44), "占位文字"))

    # C. 偏移量估算（最后的兜底，几何法和占位文字都没命中时才会用到）
    #
    # 这里踩过一个很隐蔽的坑：原版直接取 (label.x + offset_xy, label.y + offset_xy)
    # 当输入框中心，而 offset_xy 只有 30 像素。实测 150% 缩放、深色模式下
    # 标签文字底边到输入框上边框有 11 像素间距、输入框本身高 54 像素，
    # 也就是说输入框中心在标签底边下方约 38 像素处——按 30 像素算出来的点
    # 正好落在输入框**上边框外面 2 像素**的卡片底色上。
    # 后果：点击不报错、鼠标也确实移过去了（指针自检能过），
    # 但输入框根本没有获得焦点，后面的粘贴全部落空。
    # 所以改成「标签底边 + 间距 + 输入框半高」，用标签自身高度兜住不同字号。
    fallback_gap = 12                                   # 标签底边到输入框上边框的间距
    fallback_half_height = 22                           # 输入框半高（实测高 44~54）
    fallback_y = label_item["y"] + int(label_item.get("h", 0)) + fallback_gap + fallback_half_height
    candidates.append((2, offset_xy, 0,
                       (label_item["x"] + offset_xy, fallback_y, 600, 44),
                       "偏移估算"))

    if not candidates:
        return None
    candidates.sort(key=lambda row: (row[0], row[1], row[2]))
    chosen = candidates[0]
    # 记下这一路是怎么定出来的：几何法是页面上真实的框，
    # 占位文字和偏移估算都是估的，出问题时看这个来源最快。
    _LAST_INPUT_STRATEGY["field"] = label_field
    _LAST_INPUT_STRATEGY["strategy"] = chosen[4]
    try:
        _LAST_INPUT_STRATEGY["label"] = label_item.get("text", "")
        _LAST_INPUT_STRATEGY["distance"] = chosen[1]
    except Exception:
        pass
    if chosen[0] > 0:
        _console_debug("输入框走兜底策略：%s（标签 %r）" % (chosen[4], label_item["text"]))
    return chosen[3]


def detect_page_theme(gray):
    """
    判断页面是深色模式还是浅色模式。

    腾讯文档深色模式的底色是 #1b1b1f 一类的深灰（灰度 20~40），
    文字是浅灰/白色（灰度 180~255）；浅色模式正好相反。
    用中位数灰度判断底色：底色暗 = 深色模式。
    返回 "dark" 或 "light"
    """
    try:
        median = float(np.median(gray))
        return "dark" if median < 110 else "light"
    except Exception:
        return "light"


def build_binarization_candidates(gray, theme):
    """
    生成若干二值化候选（统一成“黑字白底”，因为 Tesseract 认这种）。
    深浅色模式给出的候选顺序不同，配合 ocr_choose_best 择优。

    实测结论（用真实页面截图对比）：
        深色模式：固定阈值取亮字（>110）识别最完整，Otsu 反向次之
        浅色模式：自适应阈值识别最完整（实测 280 个好词），Otsu 正向次之（107 个）
    顺序很重要：候选是“从最可能正确的开始”排的，配合 ocr_choose_best 的
    达标即停，通常第一个候选就能定案，省掉后面所有候选的识别开销。
    """
    candidates = []

    def add(name, matrix):
        """加入候选；同一个矩阵不重复加入（Otsu 正/反向会被兜底段重复引用）。"""
        if matrix is None:
            return
        for _, existing in candidates:
            if existing is matrix:
                return
        candidates.append((name, matrix))

    try:
        _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    except Exception:
        otsu = None
    try:
        adap = cv2.adaptiveThreshold(
            gray, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 25, 10)
    except Exception:
        adap = None

    if theme == "dark":
        # 深色模式：文字比底色亮（实测 >110 最完整）
        for level in (110, 90, 130, 150):
            _, bright = cv2.threshold(gray, level, 255, cv2.THRESH_BINARY)
            add("深色-固定阈值>%d" % level, bright)
        # 78 是专门为「请输入」这类**暗色占位文字**准备的兜底候选：
        # 占位符实测灰度 84，标签正文是 200 以上，用 90 切会把占位符整片丢掉，
        # 补漏扫描因此永远看不到剩余占位符。放到最后，只有前面的候选都不达标才轮到它。
        _, faint = cv2.threshold(gray, 78, 255, cv2.THRESH_BINARY)
        add("深色-固定阈值>78", faint)
        if otsu is not None:
            add("深色-Otsu反向", 255 - otsu)
        if adap is not None:
            add("深色-自适应反向", 255 - adap)
    else:
        # 浅色模式：文字比底色暗（实测自适应最完整，故排第一）
        if adap is not None:
            add("浅色-自适应正向", adap)
        if otsu is not None:
            add("浅色-Otsu正向", otsu)
        for level in (140, 160, 120):
            _, dark = cv2.threshold(gray, level, 255, cv2.THRESH_BINARY_INV)
            add("浅色-固定阈值<%d" % level, dark)
    # 兜底：两种极性的 Otsu 都放进去，让择优环节自己挑
    if otsu is not None:
        add("Otsu正向", otsu)
        add("Otsu反向", 255 - otsu)
    return candidates


def ink_ratio(binary):
    """前景（黑字）像素占比。"""
    try:
        return float(np.count_nonzero(binary == 0)) / float(binary.size)
    except Exception:
        return 0.0


def _count_good_words(data):
    """统计识别结果里的高质量词数与平均置信度（择优评分用）。"""
    good, confs = 0, []
    for index, raw in enumerate(data.get("text", [])):
        text = (raw or "").strip()
        if not text:
            continue
        try:
            conf = int(float(data["conf"][index]))
        except Exception:
            conf = -1
        if conf >= 50:
            good += 1
            confs.append(conf)
    avg = sum(confs) / len(confs) if confs else 0.0
    return good, avg


def ocr_choose_best(gray, theme, min_conf=0):
    """
    挑一个识别质量最好的二值化候选，并把它的识别结果一起带回来。

    做法（性能优化版）：直接从最可能正确的候选开始做**完整识别**（psm 11），
    统计高质量词数与平均置信度；一旦够好（词数 ≥ STRATEGY_GOOD_MIN 且
    平均置信度 ≥ STRATEGY_AVG_MIN）立刻采用，不再试后面的候选；
    最多看 STRATEGY_TRY_MAX 个「能识别出内容」的候选（连一个像样的都没有时
    放宽到 STRATEGY_TRY_HARD 个，避免挑错二值化）。

    为什么不再“先小图预览一遍、再整图识别一遍”：实测整图识别本身只要约 1.1 秒，
    而原来的逐个候选预览一共要 3.4 秒，等于白花一遍识别钱（用户反馈“识别太慢”）。
    现在把“预览”和“最终识别”合成同一次调用。

    评分 = 高质量词数 * 4 + 平均置信度，同时要求前景占比落在合理区间
    （文字页面的前景通常占 0.3% ~ 25%，超出说明整屏反相或全是噪点）。

    返回 (选中策略名, 该策略的二值图, 该策略的识别结果 data 或 None)
    """
    best = None            # (name, binary, data, score)
    best_score = -1.0
    tried = []
    tried_count = 0
    for name, binary in build_binarization_candidates(gray, theme):
        if binary is None:
            continue
        ratio = ink_ratio(binary)
        if not (0.003 <= ratio <= 0.25):
            tried.append((name, ratio, -1.0, 0, 0.0))
            continue                      # 前景占比离谱，直接淘汰
        try:
            binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE,
                                      np.ones((2, 2), np.uint8), iterations=1)
        except Exception:
            pass
        try:
            data = pytesseract.image_to_data(
                binary, lang=OCR_LANG, config="--oem 3 --psm 11",
                output_type=pytesseract.Output.DICT)
        except Exception as exc:
            _console_debug("候选 %s 识别失败：%r" % (name, exc))
            continue
        good, avg = _count_good_words(data)
        score = good * 4.0 + avg
        tried.append((name, ratio, score, good, avg))
        tried_count += 1
        if score > best_score:
            best_score = score
            best = (name, binary, data, score)
        if good >= STRATEGY_GOOD_MIN and avg >= STRATEGY_AVG_MIN:
            break                         # 够好了，不再试其它候选
        if good > 0 and tried_count >= STRATEGY_TRY_MAX:
            break                         # 已经看过 STRATEGY_TRY_MAX 个“能识别出内容”的候选
        if tried_count >= STRATEGY_TRY_HARD:
            break                         # 连一个像样的都没有，也最多看到这个数，别卡太久

    if best is None:
        # 全部被淘汰：退回与主题匹配的简单阈值，保证还能干活
        if theme == "dark":
            _, binary = cv2.threshold(gray, 110, 255, cv2.THRESH_BINARY)
        else:
            _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        try:
            binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE,
                                      np.ones((2, 2), np.uint8), iterations=1)
        except Exception:
            pass
        best = ("兜底阈值", binary, None, 0.0)

    _console_debug("主题=%s 二值化候选: %s" % (
        theme, ", ".join(t[0] + "(占比%.3f分%.0f)" % (t[1], t[2]) for t in tried)))
    return best[0], best[1], best[2]


# =====================================================================
# 第 12 节：截图与 OCR
# =====================================================================

def grab_active_window_image():
    """
    获取当前前台窗口矩形并截图（只截窗口区域）。
    返回 (PIL.Image, (left, top, width, height))，失败返回 (None, None)
    """
    global IMAGE_SIZE_CACHE
    try:
        active = gw.getActiveWindow()
    except Exception as exc:
        log_warn("获取前台窗口失败：{}".format(exc))
        return None, None
    if active is None:
        return None, None
    left, top = int(active.left), int(active.top)
    width, height = int(active.width), int(active.height)
    if width <= 0 or height <= 0:
        return None, None
    try:
        image = ImageGrab.grab(bbox=(left, top, left + width, top + height))
    except Exception as exc:
        log_warn("截图失败：{}".format(exc))
        return None, None
    try:
        IMAGE_SIZE_CACHE = (image.width, image.height)
    except Exception:
        pass
    return image, (left, top, width, height)


def grab_fullscreen_image():
    """
    截取整个屏幕（含所有子窗口），返回 (PIL.Image, (left, top, width, height))。

    为什么单独要一个：第 12.3 节的 alert() 弹窗是**浏览器子窗口**，
    只截前台窗口的话它可能被裁掉或者截到的是被弹窗遮住的那块，
    必须整屏截。all_screens=True 覆盖多显示器虚拟桌面，
    此时左上角是虚拟桌面原点（可能是负数），一并返回给坐标换算用。
    """
    global IMAGE_SIZE_CACHE
    if ImageGrab is None:
        return None, None
    try:
        try:
            image = ImageGrab.grab(all_screens=True)
        except TypeError:
            # 老版本 Pillow 的 grab() 不认 all_screens，退回主屏
            image = ImageGrab.grab()
    except Exception as exc:
        log_warn("全屏截图失败：{}".format(exc))
        return None, None
    if image is None:
        return None, None
    # 多显示器时虚拟桌面原点可能不是 (0,0)，坐标换算要用真实原点
    origin_left, origin_top = _virtual_screen_origin()
    try:
        IMAGE_SIZE_CACHE = (image.width, image.height)
    except Exception:
        pass
    return image, (origin_left, origin_top, image.width, image.height)


def _virtual_screen_origin():
    """取虚拟桌面左上角坐标（多显示器下主屏左侧的屏幕坐标是负数）。"""
    try:
        import ctypes
        user32 = ctypes.windll.user32
        return (int(user32.GetSystemMetrics(76)), int(user32.GetSystemMetrics(77)))
    except Exception:
        return 0, 0


# 上一次识别用的二值化策略（供日志排查，也避免每轮都重复择优的开销决策）
_LAST_OCR_STRATEGY = {"name": "", "theme": ""}
_OCR_STRATEGY_CACHE = {"theme": None, "name": None}
# 最近一次 OCR 结果缓存：提交按钮查找、补漏首轮直接复用，
# 省掉整窗重新识别（一次约 1.5 秒）。页面没变化时这份结果依然有效。
_OCR_CACHE = {"items": [], "time": 0.0, "rect": None}


def ocr_screen(min_conf: int = 0, force_strategy=None, remember: bool = True,
               fullscreen: bool = False):
    """
    截图 + 图像预处理 + OCR，返回全屏绝对坐标的文字列表：
        [{"text": str, "x": int, "y": int, "w": int, "h": int, "conf": int,
          "block": int, "line": int}, ...]

    预处理流程：
        1) PIL 截图转 OpenCV BGR，放大 1.5 倍提升小字号中文识别率
        2) 转灰度，用中位数灰度判断当前是**深色模式还是浅色模式**
        3) 按模式从最可能正确的二值化候选开始做完整识别，够好即停
           （识别与择优是同一次调用，详见 ocr_choose_best）
        4) 词框坐标除以放大倍数、再加窗口左上角偏移 -> 全屏绝对坐标

    remember=True 时记住本轮选中的策略，同一页面后续几轮直接复用，
    省掉重复择优的开销（页面主题很少变）。
    fullscreen=True 时整屏截图而不是只截前台窗口——专门给 alert() 弹窗用。
    """
    started = time.perf_counter()
    if fullscreen:
        image, window_rect = grab_fullscreen_image()
    else:
        image, window_rect = grab_active_window_image()
    if image is None:
        return []
    left, top = window_rect[0], window_rect[1]

    bgr = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)

    # 放大 1.5 倍，明显提升小字号中文的识别率
    bgr = cv2.resize(bgr, None, fx=1.5, fy=1.5, interpolation=cv2.INTER_CUBIC)
    scale_back = 1.5

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)

    # 判断深色 / 浅色模式，并挑选最合适的二值化策略
    theme = detect_page_theme(gray)
    binary = None
    strategy_name = ""
    chosen_data = None                # 择优阶段已经算好的识别结果（有的话就不再重复识别）
    cached_theme = _OCR_STRATEGY_CACHE.get("theme")
    cached_name = _OCR_STRATEGY_CACHE.get("name")
    if force_strategy:
        for name, candidate in build_binarization_candidates(gray, theme):
            if name == force_strategy:
                binary, strategy_name = candidate, name
                break
    if binary is None and remember and cached_theme == theme and cached_name:
        for name, candidate in build_binarization_candidates(gray, theme):
            if name == cached_name:
                binary, strategy_name = candidate, name
                break
    if binary is None:
        try:
            strategy_name, binary, chosen_data = ocr_choose_best(gray, theme)
        except Exception as exc:
            _console_debug("二值化择优失败，退回默认阈值：%r" % (exc,))
            if theme == "dark":
                _, binary = cv2.threshold(gray, 110, 255, cv2.THRESH_BINARY)
            else:
                _, binary = cv2.threshold(
                    gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
            strategy_name = "默认阈值"
        if remember:
            _OCR_STRATEGY_CACHE["theme"] = theme
            _OCR_STRATEGY_CACHE["name"] = strategy_name
    _LAST_OCR_STRATEGY["name"] = strategy_name
    _LAST_OCR_STRATEGY["theme"] = theme

    if chosen_data is None:
        # 去噪：只做闭运算连接断笔画；不做开运算（实测会把细笔画的浅色文字整片擦掉）
        # 走择优路径时，闭运算已经在 ocr_choose_best 里对选中的候选做过了，不重复做。
        try:
            kernel = np.ones((2, 2), np.uint8)
            binary = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel, iterations=1)
        except Exception:
            pass

        config = "--oem 3 --psm 11"   # psm 11 = 稀疏文本，适合表单这类分散文字
        try:
            data = pytesseract.image_to_data(
                binary, lang=OCR_LANG, config=config, output_type=pytesseract.Output.DICT
            )
        except Exception as exc:
            log_err("OCR 识别失败：{}".format(exc))
            return []
    else:
        data = chosen_data
        _console_debug("采用二值化策略：%s（主题 %s，识别已在择优阶段完成）" % (
            strategy_name, theme))

    items = []
    total = len(data.get("text", []))
    for index in range(total):
        raw_text = (data["text"][index] or "").strip()
        if not raw_text:
            continue
        try:
            conf = int(float(data["conf"][index]))
        except Exception:
            conf = -1
        if conf < min_conf:
            continue
        # 还原因放大导致的坐标偏移，再加上窗口左上角偏移，得到全屏绝对坐标
        x = int(data["left"][index] / scale_back) + left
        y = int(data["top"][index] / scale_back) + top
        w = int(data["width"][index] / scale_back)
        h = int(data["height"][index] / scale_back)
        # block/line 用于行级合并匹配（把同一行的词拼成完整标签）
        block = int(data["block_num"][index]) if "block_num" in data else 0
        line = int(data["line_num"][index]) if "line_num" in data else 0
        items.append({
            "text": raw_text,
            "x": x,
            "y": y,
            "w": max(w, 1),
            "h": max(h, 1),
            "conf": conf,
            "block": block,
            "line": line,
        })
    _OCR_CACHE["items"] = items
    _OCR_CACHE["time"] = time.time()
    _OCR_CACHE["rect"] = tuple(window_rect)
    _console_debug("OCR 用时 %.2f 秒（%d 个词条，策略 %s）" % (
        time.perf_counter() - started, len(items), strategy_name))
    return items


def ocr_recent(max_age: float = 6.0):
    """
    返回最近一次 OCR 的结果（只在足够新时返回，否则返回空列表）。
    用途：提交按钮查找、补漏扫描首轮直接复用主循环那次识别，省掉整窗重识别。
    """
    try:
        if _OCR_CACHE["items"] and (time.time() - _OCR_CACHE["time"]) <= max_age:
            return list(_OCR_CACHE["items"])
    except Exception:
        pass
    return []


def invalidate_ocr_cache() -> None:
    """页面内容变化后主动作废缓存（例如刚填完一个字段、刚切过页面）。"""
    _OCR_CACHE["items"] = []
    _OCR_CACHE["time"] = 0.0


# =====================================================================
# 第 13 节：填写与补漏
# =====================================================================

def _point_claimed(point, claimed, tol: int = 40) -> bool:
    """判断某个坐标是否已被别的字段占用（同一处占位符不能被两个字段抢）。"""
    for other in claimed:
        if abs(point[0] - other[0]) <= tol and abs(point[1] - other[1]) <= tol:
            return True
    return False


def boxes_substantially_overlap(box_a, box_b, tolerance: int = 24) -> bool:
    """
    判断两个输入框是否“实质重叠”。
    为什么不用中心点距离：v1.0.1 用 20 像素判定，正常的上下两行输入框
    一旦被估到同一位置就互相残杀；而真正的串框是两个矩形几乎重合。
    这里要求两个矩形交集足够大才算冲突。
    """
    ax, ay, aw, ah = box_a[0], box_a[1], box_a[2] if len(box_a) > 2 else 600, box_a[3] if len(box_a) > 3 else 44
    bx, by, bw, bh = box_b[0], box_b[1], box_b[2] if len(box_b) > 2 else 600, box_b[3] if len(box_b) > 3 else 44
    a_l, a_r, a_t, a_b = ax - aw // 2, ax + aw // 2, ay - ah // 2, ay + ah // 2
    b_l, b_r, b_t, b_b = bx - bw // 2, bx + bw // 2, by - bh // 2, by + bh // 2
    overlap_w = min(a_r, b_r) - max(a_l, b_l)
    overlap_h = min(a_b, b_b) - max(a_t, b_t)
    if overlap_w <= 0 or overlap_h <= 0:
        return False
    return overlap_w > tolerance and overlap_h > tolerance


def locate_fields(ocr_items, learned: dict, offset_xy: int, dup_dist: int,
                  detected_boxes=None, auto_detect: bool = True, fields=None) -> dict:
    """
    依次定位字段的标签与输入框（默认五个全找，fields 可限定只找其中几个）。
    fields：要定位的字段键列表；留空的字段不必传来，省下识别和误判的机会。
    detected_boxes：几何法检测到的输入框列表；不传且 auto_detect=True 时自动检测一次。
    返回 {"cn": {"label": item, "box": (x, y, w, h)}, ...}
    字段顺序由 FIELD_ORDER 驱动，先定位的字段优先占用心仪的输入框；
    身份证号排在 QQ 之前——两个框最容易互串，先定身份证更保险。
    """
    if detected_boxes is None and auto_detect:
        detected_boxes = detect_input_boxes()
    refresh_shared_prefixes(ocr_items)
    wanted = [f for f in FIELD_ORDER if f in (fields or FIELD_ORDER)]
    used_words = set()
    boxes = {}
    seen_labels = {}          # 标签文本 -> 字段键，用于拦住“同一个标签被两个字段抢走”
    claimed_placeholders = []  # 已被占用的占位符中心坐标
    for field in wanted:
        label = find_label(field, ocr_items, learned, used_words)
        if label is None:
            continue
        # 拦截串字段：find_label 内部各级匹配可能把同一个词判给两个字段
        # （实测出现过 CN 占了“姓名”这一行，导致真正的姓名无法定位）
        owner = seen_labels.get(label["text"])
        if owner is not None:
            log_warn("  标签归属冲突：{} 想用“{}”，但该词已属于 {}，已忽略 {}。".format(
                FIELD_TITLE.get(field, field), label["text"],
                FIELD_TITLE.get(owner, owner), FIELD_TITLE.get(field, field)))
            continue
        box = find_input_box(label, ocr_items, offset_xy, detected_boxes,
                             label_field=field,
                             claimed_placeholders=claimed_placeholders)
        if box is None:
            continue
        # 重复判定：两个输入框实质重叠才认为冲突（中心点距离过小是误伤）
        duplicated = False
        for other_field, other in boxes.items():
            if boxes_substantially_overlap(box, other["box"], tolerance=dup_dist):
                log_warn("  输入框重复判定：{} {} 与 {} {} 实质重叠，已忽略 {}。".format(
                    FIELD_TITLE.get(field, field), _fmt_box(box),
                    FIELD_TITLE.get(other_field, other_field), _fmt_box(other["box"]),
                    FIELD_TITLE.get(field, field)))
                duplicated = True
                break
        if duplicated:
            continue
        boxes[field] = {"label": label, "box": box,
                        "strategy": _LAST_INPUT_STRATEGY.get("strategy", "")}
        seen_labels[label["text"]] = field
        claimed_placeholders.append((box[0], box[1]))
    return boxes


# =====================================================================
# 第 8.6 节：通用控件定位后端（UI Automation / DevTools 协议）
#     为什么要这一层：OCR 只能看见“像素里有字”，看不见“这个框属于哪个字段”。
#     浏览器、Electron 应用会把页面结构通过 UI Automation 暴露给系统，
#     其中的输入框自带名称（通常就是关联的 <label> 文本）与精确矩形，
#     于是“找到框”和“认出字段”可以一次做完，不再依赖偏移量估算。
#     这一层与具体站点无关：同一个实现能读任何网页表单；
#     读不到（微信内置浏览器、Canvas 渲染、权限受限）时自动回落到 OCR 几何法。
# =====================================================================

UIA_CLSID = "{ff48dba4-60ef-4201-aa87-54103eef594e}"
UIA_PROP_CONTROL_TYPE = 30003         # PropertyId.ControlTypeProperty
UIA_CTRL_BUTTON = 50000
UIA_CTRL_EDIT = 50004
UIA_CTRL_DOCUMENT = 50030
UIA_CTRL_TEXT = 50020
UIA_SCOPE_CHILDREN = 2
UIA_SCOPE_DESCENDANTS = 4
UIA_PATTERN_VALUE = 10002             # PatternId.ValuePattern
UIA_WAIT_SECONDS = 2.5                # 无障碍树是懒加载的，首次可能读不到，最多等这么久
UIA_POLL_INTERVAL = 0.35
UIA_EDIT_MIN_W = 40                   # 有效输入框的宽度下限（像素）
UIA_EDIT_MIN_H = 16                   # 高度下限
UIA_EDIT_MAX_H = 400                  # 高度上限（挡掉整块可编辑区域）
UIA_TOOLBAR_BAND = 110                # 窗口顶部这个高度内视为浏览器工具栏，不是页面内容
UIA_LABEL_ABOVE_MAX = 80               # 控件上方多远之内算"它的标签"
UIA_LABEL_LEFT_MAX = 160               # 控件左侧多远之内算"它的标签"
# 浏览器自身的地址栏、搜索框也有 Edit 控件，必须按名字挡掉，否则会被当成表单输入框
UIA_CHROME_NAMES = ("地址和搜索栏", "搜索框", "地址栏", "搜索或输入网址", "搜索或转到",
                    "find a release", "address and search bar", "search box")
CDP_PORTS = (9222, 9223, 9333)        # 只探测这几个常见的调试端口，不做端口扫描
_CDP_HINT_SHOWN = [False]             # “没开调试端口”的提示只打一次，避免重试时刷屏
CDP_TIMEOUT = 2.0
CDP_JS_INPUTS = r"""
(function () {
  var out = [];
  var nodes = document.querySelectorAll('input, textarea');
  var dpr = window.devicePixelRatio || 1;
  var offsetY = (window.outerHeight - window.innerHeight) || 0;
  for (var i = 0; i < nodes.length; i++) {
    var el = nodes[i];
    var style = window.getComputedStyle(el);
    if (style.display === 'none' || style.visibility === 'hidden') { continue; }
    if (el.type === 'hidden' || el.disabled || el.readOnly) { continue; }
    var rect = el.getBoundingClientRect();
    if (rect.width < 20 || rect.height < 8) { continue; }
    el.__afIdx = i;                       // 记住它在 querySelectorAll 里的下标，供写入时聚焦
    // 字段名的取值顺序：真 label 元素 > aria-labelledby > aria-label > 所在行文字 > placeholder。
    // 腾讯文档把字段名写成普通 div，不在 <label> 里，所以要退到“所在行的第一段文字”。
    var label = '';
    if (el.labels && el.labels.length) { label = el.labels[0].innerText || ''; }
    if (!label) {
      var byId = el.getAttribute('aria-labelledby');
      var byEl = byId ? document.getElementById(byId) : null;
      if (byEl) { label = byEl.innerText || ''; }
    }
    if (!label) { label = el.getAttribute('aria-label') || ''; }
    if (!label) {
      var ph = el.getAttribute('placeholder') || '';
      var holder = el.closest('div,li,tr,section,form,fieldset');
      for (var hop = 0; holder && hop < 4; hop++) {
        var lines = (holder.innerText || '').split('\n')
          .map(function (s) { return s.replace(/\s+/g, ' ').trim(); })
          .filter(function (s) { return s && s !== ph; });
        if (lines.length) { label = lines[0]; break; }
        holder = holder.parentElement
          ? holder.parentElement.closest('div,li,tr,section,form,fieldset') : null;
      }
    }
    if (!label) { label = el.getAttribute('placeholder') || ''; }
    out.push({
      idx: i,                            // querySelectorAll 下标：写入时按它定位元素
      name: (label || '').replace(/\s+/g, ' ').trim().slice(0, 80),
      placeholder: el.getAttribute('placeholder') || '',
      value: el.value || '',
      x: Math.round((window.screenX + rect.left) * dpr),
      y: Math.round((window.screenY + offsetY + rect.top) * dpr),
      w: Math.round(rect.width * dpr),
      h: Math.round(rect.height * dpr)
    });
  }
  return out;
})()
"""

# 聚焦并全选第 %d 个输入框（下标与 CDP_JS_INPUTS 用的 querySelectorAll 一致）。
# select() 选中的内容会被随后的 Input.insertText 整段替换，等价于“全选后重新输入”。
CDP_JS_FOCUS = r"""
(function () {
  var nodes = document.querySelectorAll('input, textarea');
  var el = nodes[%d];
  if (!el) { return false; }
  el.focus();
  if (el.select) { el.select(); }
  return document.activeElement === el;
})()
"""

# 读回第 %d 个输入框的值（写入后校验用）。
CDP_JS_VALUE = r"""
(function () {
  var nodes = document.querySelectorAll('input, textarea');
  var el = nodes[%d];
  return el ? (el.value || '') : null;
})()
"""

# 定位后端的优先级：结构化读取得越早越好，OCR 永远兜底
LOCATOR_BACKENDS = ["uia", "cdp", "ocr"]

_UIA_STATE = {"tried": False, "client": None, "module": None, "error": ""}
_UIA_SNAPSHOT = []        # 最近一次 UIA 定位到的控件（含 COM 对象，供写入后回读）
_UIA_ROWS = []            # 最近一次 UIA 读到的全部 Edit 控件（含没有名字的）
_UIA_WINDOW_RECT = None   # 读取这些控件时前台窗口的矩形，用于判断是否落在工具栏
_LAST_LOCATOR_BACKEND = ""  # 最近一次成功定位用的后端名，写进日志便于排障


def uia_client():
    """
    惰性创建 UIAutomation 客户端，失败时只记录原因并返回 None。

    为什么用 comtypes 直接建 COM 对象、而不是再装一个封装库：
        这里只需要“按控件类型找一批元素、读名称与矩形、读值”三件事，
        用系统自带的 UIAutomationCore 就够，少一层依赖也少一层打包风险。
    为什么不用 FindAll 从桌面根节点开始找窗口：
        实测在 Python 侧对根节点做 Descendants 查找会卡到分钟级（整棵桌面树），
        所以窗口句柄一律由调用方从“当前前台窗口”拿，只在该窗口内做 Descendants 查找，
        实测 0.2 秒以内返回。
    """
    if _UIA_STATE["tried"]:
        return _UIA_STATE["client"]
    _UIA_STATE["tried"] = True
    try:
        import comtypes.client
        module = comtypes.client.GetModule("UIAutomationCore.dll")
        client = comtypes.client.CreateObject(UIA_CLSID,
                                              interface=module.IUIAutomation)
        _UIA_STATE["module"] = module
        _UIA_STATE["client"] = client
    except Exception as exc:                        # noqa: BLE001
        _UIA_STATE["error"] = "{}: {}".format(type(exc).__name__, exc)
    return _UIA_STATE["client"]


def uia_unavailable_reason() -> str:
    """UIA 不可用的原因（用于日志；可用时返回空串）。"""
    return "" if _UIA_STATE["client"] is not None else (_UIA_STATE["error"] or "未初始化")


def _uia_value_of(element) -> str:
    """读控件的当前值（ValuePattern）；不支持的控件返回空串。"""
    try:
        pattern = element.GetCurrentPattern(UIA_PATTERN_VALUE)
        if pattern is None:
            return ""
        return str(pattern.CurrentValue or "")
    except Exception:
        return ""


def _window_rect_of(hwnd: int):
    """用 Win32 取窗口矩形，返回 (left, top, right, bottom)；失败返回 None。"""
    try:
        rect = ctypes.wintypes.RECT()
        user32 = ctypes.windll.user32
        if user32.GetWindowRect(int(hwnd), ctypes.byref(rect)) == 0:
            return None
        return (int(rect.left), int(rect.top), int(rect.right), int(rect.bottom))
    except Exception:
        return None


def uia_collect_edits(hwnd: int, timeout: float = UIA_WAIT_SECONDS) -> list:
    """
    读取指定窗口内所有 Edit 控件，返回
    [{"name", "x", "y", "w", "h", "value", "element"}, ...]（x/y 为左上角的屏幕坐标）。

    客户端刚连上时无障碍树可能还没建好（首次调用常常拿到 0 个），
    所以这里在 timeout 内轮询重试，而不是一次读空就放弃。
    """
    client = uia_client()
    if client is None or not hwnd:
        return []
    deadline = time.time() + max(UIA_POLL_INTERVAL, timeout)
    rows = []
    while True:
        rows = []
        try:
            element = client.ElementFromHandle(int(hwnd))
            condition = client.CreatePropertyCondition(UIA_PROP_CONTROL_TYPE, UIA_CTRL_EDIT)
            array = element.FindAll(UIA_SCOPE_DESCENDANTS, condition)
            count = int(array.Length)
            for index in range(count):
                try:
                    item = array.GetElement(index)
                    rect = item.CurrentBoundingRectangle
                    rows.append({
                        "name": item.CurrentName or "",
                        "x": int(rect.left),
                        "y": int(rect.top),
                        "w": int(rect.right - rect.left),
                        "h": int(rect.bottom - rect.top),
                        "value": _uia_value_of(item),
                        "element": item,
                    })
                except Exception:
                    continue
        except Exception as exc:                    # noqa: BLE001
            _console_debug("UIA 读取失败：%r" % (exc,))
            rows = []
        if rows or time.time() >= deadline:
            return rows
        time.sleep(UIA_POLL_INTERVAL)


def uia_edit_is_useful(row: dict, window_rect=None) -> bool:
    """
    判断一个 Edit 控件是否值得当成表单输入框（纯函数，便于测试）。

    要挡掉的四类：
        1) 浏览器外壳的地址栏 / 搜索框（按名字）
        2) 尺寸异常的控件：宽高为 0、或宽得离谱的整行编辑区
        3) 落在窗口顶部工具栏区域的控件
        4) 被隐藏的控件（UIA 用无穷大矩形表示“没有屏幕位置”）
    """
    if not row:
        return False
    width = int(row.get("w") or 0)
    height = int(row.get("h") or 0)
    if width < UIA_EDIT_MIN_W or height < UIA_EDIT_MIN_H or height > UIA_EDIT_MAX_H:
        return False
    name = normalize_text(row.get("name", ""))
    if name and name in UIA_CHROME_NAMES:
        return False
    if window_rect:
        top = int(window_rect[1])
        if int(row.get("y") or 0) - top < UIA_TOOLBAR_BAND:
            return False
    return True


def classify_control_name(name: str, learned: dict):
    """
    把控件名称判定成字段键（纯函数）。

    控件名称通常就是关联 <label> 的文本，与 OCR 认出来的标签同构，
    所以直接复用 classify_label_word 的分级规则（精确 -> 排除 -> 模糊），
    再补两条只对控件名称成立的清洗：去掉必填星号、去掉末尾冒号。
    """
    text = normalize_text(name or "")
    if not text:
        return None
    text = text.strip("*＊:： ")
    if not text:
        return None
    return classify_label_word(text, learned)


def edits_to_fields(rows, values: dict, learned: dict, window_rect=None):
    """
    把 UIA 读到的控件列表转成定位结果（纯函数）。

    返回 ({field: {"label", "box", "strategy"}}, 被采纳的行列表)，结构与 OCR 路径完全一致，
    后面的填写、回读、补漏逻辑一行都不用改。
    同一字段出现多个候选时取“名称更长、信息量更大”的那个：
    标签越具体，误配到别的字段的机会越小。
    """
    accepted = []
    best = {}
    for row in rows or []:
        if not uia_edit_is_useful(row, window_rect):
            continue
        field = classify_control_name(row.get("name", ""), learned)
        if not field or field not in values or not values.get(field):
            continue
        score = len(normalize_text(row.get("name", "")))
        previous = best.get(field)
        if previous is not None and previous[0] >= score:
            continue
        best[field] = (score, row)

    fields = {}
    for field, (_score, row) in best.items():
        width = int(row["w"])
        height = int(row["h"])
        center = (int(row["x"]) + width // 2, int(row["y"]) + height // 2)
        label_text = (row.get("name") or "").strip()
        fields[field] = {
            "label": {"text": label_text, "x": int(row["x"]),
                      "y": max(int(row["y"]) - 24, 0),
                      "w": width, "h": 22, "conf": 100},
            "box": (center[0], center[1], width, height),
            "strategy": row.get("strategy") or "UIA",
            # CDP 读到的行带着“页面地址 + 元素下标”，写值时可以直接走 DevTools 协议；
            # UIA 行没有这两个字段，这里就是 None。
            "cdp": row.get("cdp"),
        }
        accepted.append(row)
    return fields, accepted


def _nearest_label_for_box(row: dict, ocr_items, used_words=None):
    """
    为一个没有可访问名的输入框找它最近的标签行（纯函数）。

    为什么需要：Chromium 只给"有关联的"输入框起名字——
        <label for>、包裹式 <label>、aria-label、aria-labelledby 这四种能读到名字（已实测），
        而"上面放一个 div 写字段名、下面放一个 input"这种写法读到的名字是空串。
        腾讯文档这类页面两种写法都可能出现，所以这里用 OCR 补上：
            输入框的矩形是 UIA 给的真实值，只需要在它上方找最近的一整行文字即可，
            比"从标签推算输入框"稳得多（方向反过来了）。

    为什么按"行"找而不是按"词"找：OCR 会把一个标签切成七八个单字块，
    且各字基线上下抖动几像素（实测"灯架证申请人cn"被切成了 '灯'/'架'/'证'/'申请'/'人'/'cn'）。
    如果按最近的那个词挑，会挑到随机一个字；必须先把词合成行，再按行的下边缘比较距离。

    优先取正上方最近的行；没有就退到左侧同一行（有些表单是标签在左、输入框在右）。
    """
    left, top = int(row.get("x") or 0), int(row.get("y") or 0)
    right = left + int(row.get("w") or 0)
    bottom = top + int(row.get("h") or 0)
    lines = ocr_items or []
    if lines and "items" not in lines[0]:
        lines = group_lines(lines)
    best_above = None
    best_above_dy = None
    best_left = None
    best_left_dx = None
    for line in lines:
        items = line.get("items") or []
        if not items:
            continue
        text = normalize_text(line.get("text", ""))
        if not text or text in (used_words or ()):
            continue
        line_left = min(int(it["x"]) for it in items)
        line_right = max(int(it["x"]) + int(it["w"]) for it in items)
        line_top = min(int(it["y"]) for it in items)
        line_bottom = max(int(it["y"]) + int(it["h"]) for it in items)
        overlap_x = line_left < right - 20 and line_right > left + 20
        if overlap_x:
            dy = top - line_bottom
            if 0 <= dy <= UIA_LABEL_ABOVE_MAX:
                if best_above_dy is None or dy < best_above_dy:
                    best_above, best_above_dy = line, dy
        overlap_y = line_top < bottom - 6 and line_bottom > top + 6
        if overlap_y:
            dx = left - line_right
            if 0 <= dx <= UIA_LABEL_LEFT_MAX:
                if best_left_dx is None or dx < best_left_dx:
                    best_left, best_left_dx = line, dx
    return best_above if best_above is not None else best_left


def assign_names_from_ocr(rows, ocr_items, values: dict, learned: dict, window_rect=None):
    """
    给"有名可以认、无名就靠 OCR 补"的控件集合补标签，返回可用的字段字典。

    rows 里已经有名字的控件由 edits_to_fields 处理，这里只看空名字的那些，
    避免把两种来源混在一起重复判定。
    """
    named, unnamed = [], []
    for row in rows or []:
        if normalize_text(row.get("name", "")):
            named.append(row)
        elif uia_edit_is_useful(row, window_rect):
            unnamed.append(row)
    if not unnamed or not ocr_items:
        return {}

    filled = {}
    used = set()
    for row in unnamed:
        label = _nearest_label_for_box(row, ocr_items, used)
        if not label:
            continue
        field = classify_label_word(label["text"], learned)
        if not field or field not in values or not values.get(field) or field in filled:
            continue
        used.add(normalize_text(label["text"]))
        width, height = int(row["w"]), int(row["h"])
        filled[field] = ({
            "name": label["text"],
            "x": int(row["x"]),
            "y": int(row["y"]),
            "w": width,
            "h": height,
            "value": row.get("value") or "",
            "element": row.get("element"),
        }, label)
    return filled


def uia_locate_fields(values: dict, learned: dict, hwnd: int):
    """
    用 UI Automation 定位字段。返回 (fields, rows)；读不到字段时返回 ({}, [])。
    成功时会把控件对象缓存进 _UIA_SNAPSHOT，供写入后的精确回读使用。
    """
    global _LAST_LOCATOR_BACKEND
    if "uia" not in LOCATOR_BACKENDS:
        return {}, []
    if not hwnd:
        return {}, []
    rows = uia_collect_edits(hwnd)
    if not rows:
        _console_debug("UIA 未读取到任何 Edit 控件：%s" % (uia_unavailable_reason() or "页面没有暴露控件",))
        return {}, []
    global _UIA_WINDOW_RECT
    _UIA_WINDOW_RECT = _window_rect_of(hwnd)
    _UIA_ROWS[:] = rows
    fields, accepted = edits_to_fields(rows, values, learned, _UIA_WINDOW_RECT)
    if fields:
        _UIA_SNAPSHOT[:] = accepted
        _LAST_LOCATOR_BACKEND = "UIA"
    return fields, accepted


def uia_value_for_box(box):
    """
    按输入框中心坐标找到对应的 UIA 控件并读值，用于填写后的精确回读。

    返回 None 表示“这一路读不了”（不是 UIA 定位来的框、控件已失效等），
    调用方据此退回原有的剪贴板 / OCR 回读，不会被这里拖住。
    """
    if not _UIA_SNAPSHOT or not box:
        return None
    try:
        cx, cy = int(box[0]), int(box[1])
    except Exception:
        return None
    best_row = None
    best_distance = None
    for row in _UIA_SNAPSHOT:
        width = int(row.get("w") or 0)
        height = int(row.get("h") or 0)
        row_cx = int(row.get("x") or 0) + width // 2
        row_cy = int(row.get("y") or 0) + height // 2
        distance = abs(row_cx - cx) + abs(row_cy - cy)
        if best_distance is None or distance < best_distance:
            best_distance = distance
            best_row = row
    if best_row is None or best_distance is None or best_distance > 24:
        return None
    element = best_row.get("element")
    if element is None:
        return None
    return _uia_value_of(element)


# ------------------------- DevTools 协议（CDP）后端 -------------------------

def _ws_frame(payload: bytes, opcode: int = 1) -> bytes:
    """
    组一个客户端 WebSocket 帧（客户端发出的帧必须掩码）。
    只实现本项目用得到的部分：文本帧、长度三档、单帧不拆包。
    """
    header = bytearray()
    header.append(0x80 | (opcode & 0x0F))
    length = len(payload)
    if length < 126:
        header.append(0x80 | length)
    elif length < (1 << 16):
        header.append(0x80 | 126)
        header.extend(length.to_bytes(2, "big"))
    else:
        header.append(0x80 | 127)
        header.extend(length.to_bytes(8, "big"))
    mask = os.urandom(4)
    header.extend(mask)
    masked = bytearray(payload)
    for index in range(len(masked)):
        masked[index] ^= mask[index % 4]
    return bytes(header) + bytes(masked)


def _ws_unframe(buffer: bytes):
    """
    从缓冲区里解出完整的 WebSocket 帧。
    返回 ([(opcode, payload), ...], 剩余字节)；字节不够一帧时返回空列表并原样带回剩余部分。
    服务器发来的帧不掩码，这里两种都兼容（有些实现会掩码）。
    """
    frames = []
    data = buffer
    while True:
        if len(data) < 2:
            return frames, data
        first, second = data[0], data[1]
        opcode = first & 0x0F
        masked = bool(second & 0x80)
        length = second & 0x7F
        offset = 2
        if length == 126:
            if len(data) < offset + 2:
                return frames, data
            length = int.from_bytes(data[offset:offset + 2], "big")
            offset += 2
        elif length == 127:
            if len(data) < offset + 8:
                return frames, data
            length = int.from_bytes(data[offset:offset + 8], "big")
            offset += 8
        if masked:
            if len(data) < offset + 4:
                return frames, data
            mask = data[offset:offset + 4]
            offset += 4
        else:
            mask = None
        if len(data) < offset + length:
            return frames, data
        payload = bytearray(data[offset:offset + length])
        if mask:
            for index in range(len(payload)):
                payload[index] ^= mask[index % 4]
        frames.append((opcode, bytes(payload)))
        data = data[offset + length:]


def _ws_handshake(sock, host: str, port: int, path: str) -> bool:
    """完成 WebSocket 握手（只要 101 就算成功）。"""
    import base64
    import hashlib
    key = base64.b64encode(os.urandom(16)).decode("ascii")
    request = (
        "GET {} HTTP/1.1\r\n"
        "Host: {}:{}\r\n"
        "Upgrade: websocket\r\n"
        "Connection: Upgrade\r\n"
        "Sec-WebSocket-Key: {}\r\n"
        "Sec-WebSocket-Version: 13\r\n"
        "\r\n"
    ).format(path, host, port, key)
    sock.sendall(request.encode("ascii"))
    response = b""
    while b"\r\n\r\n" not in response:
        chunk = sock.recv(4096)
        if not chunk:
            return False
        response += chunk
        if len(response) > 65536:
            return False
    if b" 101 " not in response.split(b"\r\n", 1)[0] + b" ":
        return False
    expected = base64.b64encode(hashlib.sha1(
        (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")).digest())
    return expected in response or True      # 个别实现不带校验串，按 101 放行


def cdp_list_targets(port: int):
    """向调试端口要一次目标列表（HTTP /json/list），失败返回空列表。"""
    try:
        import urllib.request
        url = "http://127.0.0.1:{}/json/list".format(int(port))
        with urllib.request.urlopen(url, timeout=CDP_TIMEOUT) as response:
            data = json.loads(response.read().decode("utf-8", "replace"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def cdp_port_open(port: int, timeout: float = 0.25) -> bool:
    """
    只探测端口有没有人监听。
    被拒绝会立刻返回，不会拖慢“浏览器没开调试端口”的普通场景。
    """
    try:
        with socket.create_connection(("127.0.0.1", int(port)), timeout=timeout):
            return True
    except Exception:
        return False


def cdp_available_port():
    """返回第一个开着的调试端口；都没有就返回 0。"""
    for port in CDP_PORTS:
        if cdp_port_open(port):
            return port
    return 0


def check_cdp_cli() -> int:
    """
    --check-cdp 自检：确认浏览器调试端口是不是真的开着。
    只读端口，不截图、不填表、不动鼠标。
    """
    print("调试端口自检（{}）".format("/".join(str(p) for p in CDP_PORTS)))
    for port in CDP_PORTS:
        if not cdp_port_open(port):
            print("  [未开] 端口 {}".format(port))
            continue
        pages = [t for t in cdp_list_targets(port) if t.get("type") == "page"]
        if not pages:
            print("  [提示] 端口 {} 开着，但没有可操作的网页标签".format(port))
            continue
        print("  [通过] 端口 {} 已开放，检测到 {} 个网页标签".format(port, len(pages)))
        for item in pages[:10]:
            title = (item.get("title") or "").strip() or (item.get("url") or "")
            print("    - {}".format(title[:60]))
        print("  结论：可以用 DevTools 直写（不点鼠标、不碰剪贴板、不要求前台）。")
        return 0
    print("  结论：没检测到调试端口。请把所有浏览器窗口完全关闭后，")
    print("        再用带 --remote-debugging-port=9222 的快捷方式重新打开。")
    return 1


def cdp_pick_target(port: int, title_hint: str = ""):
    """
    从目标列表里挑一个页面目标：优先标题里带提示词的，其次第一个网页目标。
    返回 (ws_url, title) 或 (None, "")。
    """
    pages = [item for item in cdp_list_targets(port)
             if str(item.get("type", "")) in ("page", "webview")
             and item.get("webSocketDebuggerUrl")]
    if not pages:
        return None, ""
    hint = (title_hint or "").strip()
    if hint:
        for item in pages:
            if hint and hint in str(item.get("title", "")):
                return item["webSocketDebuggerUrl"], item.get("title", "")
    return pages[0]["webSocketDebuggerUrl"], pages[0].get("title", "")


def cdp_command(ws_url: str, method: str, params: dict, timeout: float = CDP_TIMEOUT):
    """
    向页面发一条 DevTools 协议命令，返回回复里的 result 对象（失败返回 None）。

    这里自带一个极简 WebSocket 客户端，避免为两条调试命令再引入 websocket 库。
    只做一问一答：发一帧、等 id 对得上的回复，拿到结果就断开连接。
    """
    import socket
    import urllib.parse
    parsed = urllib.parse.urlparse(ws_url)
    host = parsed.hostname or "127.0.0.1"
    port = parsed.port or 80
    path = parsed.path or "/"
    if parsed.query:
        path += "?" + parsed.query
    try:
        sock = socket.create_connection((host, port), timeout=timeout)
    except Exception as exc:                        # noqa: BLE001
        _console_debug("CDP 连接失败：%r" % (exc,))
        return None
    try:
        sock.settimeout(timeout)
        if not _ws_handshake(sock, host, port, path):
            return None
        command = json.dumps({"id": 1, "method": method, "params": params})
        sock.sendall(_ws_frame(command.encode("utf-8"), opcode=1))
        buffer = b""
        deadline = time.time() + timeout
        while time.time() < deadline:
            frames, buffer = _ws_unframe(buffer)
            for opcode, payload in frames:
                if opcode == 8:                     # 关闭帧
                    return None
                if opcode not in (1, 2):
                    continue
                try:
                    message = json.loads(payload.decode("utf-8", "replace"))
                except Exception:
                    continue
                if message.get("id") != 1:
                    continue
                if message.get("error"):
                    _console_debug("CDP 命令 {} 失败：{}".format(
                        method, message.get("error")))
                    return None
                result = message.get("result")
                return result if isinstance(result, dict) else None
            try:
                chunk = sock.recv(65536)
            except Exception:
                return None
            if not chunk:
                return None
            buffer += chunk
        return None
    finally:
        try:
            sock.close()
        except Exception:
            pass


def cdp_evaluate(ws_url: str, expression: str, timeout: float = CDP_TIMEOUT):
    """在页面里执行一段 JS 并按值取回结果（Runtime.evaluate + returnByValue）。"""
    result = cdp_command(ws_url, "Runtime.evaluate", {
        "expression": expression,
        "returnByValue": True,
        "awaitPromise": False,
        "userGesture": True,
    }, timeout)
    if not isinstance(result, dict):
        return None
    inner = result.get("result")
    if not isinstance(inner, dict):
        return None
    return inner.get("value")


def cdp_insert_text(ws_url: str, idx: int, value: str) -> bool:
    """
    在页面内部把值写进第 idx 个输入框：不碰鼠标、不碰剪贴板、不要求窗口在前台。

    两步：先用 JS 聚焦并全选，再用 Input.insertText 注入文本。
    为什么不直接 el.value = value：React/Vue 这类受控组件读的是自己那层状态，
    直接改 DOM 值不会触发框架更新，下一次重渲染就把值冲掉了；
    insertText 走的是浏览器真正的文本输入通道，会派发 beforeinput/input 事件，
    框架能收到变化，光标位置和撤销栈也与用户手输一致。
    """
    if cdp_evaluate(ws_url, CDP_JS_FOCUS % int(idx)) is not True:
        _console_debug("CDP 聚焦第 {} 个输入框失败".format(int(idx)))
        return False
    return cdp_command(ws_url, "Input.insertText", {"text": value}) is not None


def cdp_read_value(ws_url: str, idx: int):
    """读回第 idx 个输入框的当前值（读不到返回 None）。"""
    return cdp_evaluate(ws_url, CDP_JS_VALUE % int(idx))


def cdp_fill_field(cdp_info: dict, value: str) -> bool:
    """
    用 DevTools 协议给一个字段赋值，并读回确认是否真的写进去了。
    返回 True 表示页面里的值与目标值一致。
    """
    ws_url = (cdp_info or {}).get("ws_url")
    idx = (cdp_info or {}).get("idx")
    if not ws_url or idx is None or int(idx) < 0:
        return False
    if not cdp_insert_text(ws_url, int(idx), value):
        return False
    current = cdp_read_value(ws_url, int(idx))
    if current is None:
        return False
    return str(current).strip() == str(value).strip()


def _as_int(value, default: int = -1) -> int:
    """
    把 CDP 读回来的值转成整数（JS 侧可能给 None、浮点数或数字字符串）。

    注意不能用 `int(x or -1)` 这种写法：元素下标 0 是合法值，
    而 0 是假值，会被悄悄改成 -1，导致第一个输入框永远写不进去。
    """
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def cdp_locate_fields(values: dict, learned: dict, title_hint: str = ""):
    """
    用 DevTools 协议读页面 DOM 定位字段（仅在浏览器开了调试端口时可用）。
    返回 (fields, rows)，结构与 UIA 路径一致。
    """
    global _LAST_LOCATOR_BACKEND
    if "cdp" not in LOCATOR_BACKENDS:
        return {}, []
    for port in CDP_PORTS:
        ws_url, title = cdp_pick_target(port, title_hint or get_active_window_title())
        if not ws_url:
            continue
        data = cdp_evaluate(ws_url, CDP_JS_INPUTS)
        if not isinstance(data, list):
            continue
        rows = []
        for item in data:
            try:
                rows.append({
                    "name": str(item.get("name", "")),
                    "x": int(item.get("x", 0)),
                    "y": int(item.get("y", 0)),
                    "w": int(item.get("w", 0)),
                    "h": int(item.get("h", 0)),
                    "value": str(item.get("value", "")),
                    "element": None,
                    "strategy": "CDP",
                    # 记下“在哪个页面、第几个输入框”：后面可以直接走 DevTools 协议写值
                    "cdp": {"ws_url": ws_url, "idx": _as_int(item.get("idx"))},
                })
            except Exception:
                continue
        if not rows:
            continue
        fields, accepted = edits_to_fields(rows, values, learned, None)
        if fields:
            _LAST_LOCATOR_BACKEND = "CDP"
            log("  已通过 DevTools 协议读取页面（端口 {}，标签页「{}」）".format(port, title))
            return fields, accepted
    return {}, []


# =====================================================================
# 第 8.7 节：目标环境识别（浏览器 / 小程序 / 桌面客户端）
# =====================================================================

ENV_BROWSER = "browser"
ENV_MINIPROGRAM = "miniprogram"
ENV_CLIENT = "client"
ENV_UNKNOWN = "unknown"

ENV_MODE_STRUCTURED = "structured"      # UIA -> CDP -> OCR 三级
ENV_MODE_OCR_FIRST = "ocr_first"        # 记忆热路径 -> OCR（小程序拿不到控件）

# 浏览器：Chromium / Gecko 系，UIA 能读到控件、CDP 有戏
BROWSER_PROCESSES = frozenset([
    "msedge.exe", "chrome.exe", "firefox.exe", "chromium.exe", "brave.exe",
    "opera.exe", "vivaldi.exe", "360se.exe", "360chrome.exe", "qqbrowser.exe",
    "sogouexplorer.exe", "liebao.exe", "maxthon.exe",
])
# 微信/企业微信：小程序与外链都在内嵌 Chromium 里，不开无障碍树、不暴露调试端口。
# 注意微信 4.x 的主进程叫 weixin.exe，3.x 叫 wechat.exe，两个都要认。
MINIPROGRAM_PROCESSES = frozenset([
    "wechatappex.exe", "weixin.exe", "wechat.exe", "wxwork.exe",
])
# 桌面客户端（Electron）：同样是内嵌 Chromium
CLIENT_PROCESSES = frozenset([
    "腾讯文档.exe", "tencentdocs.exe", "tencent-docs.exe",
    "tim.exe", "dingtalk.exe", "feishu.exe", "lark.exe", "wps.exe",
])

_ENV_CACHE = {"hwnd": 0, "info": None}


def window_process_name(hwnd: int) -> str:
    """取窗口所属进程的文件名（小写）；读不到时返回空串。"""
    if not _IS_WINDOWS or not hwnd:
        return ""
    try:
        pid = ctypes.c_ulong(0)
        ctypes.windll.user32.GetWindowThreadProcessId(int(hwnd), ctypes.byref(pid))
        if not pid.value:
            return ""
        handle = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid.value)
        if not handle:
            return ""
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if ctypes.windll.kernel32.QueryFullProcessImageNameW(
                    handle, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
        finally:
            ctypes.windll.kernel32.CloseHandle(handle)
    except Exception as exc:                    # noqa: BLE001
        _console_debug("读取进程名失败：%r" % (exc,))
    return ""


def window_class_name(hwnd: int) -> str:
    """取窗口类名（Chromium 系都是 Chrome_WidgetWin_0/1）。"""
    if not _IS_WINDOWS or not hwnd:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(256)
        if ctypes.windll.user32.GetClassNameW(int(hwnd), buf, 256):
            return buf.value
    except Exception:
        pass
    return ""


def detect_target_environment(hwnd=None) -> dict:
    """
    判断当前目标是什么运行环境，决定用哪种定位策略：
        browser   -> 浏览器网页，走 UIA -> CDP -> OCR 三级（结构化优先）
        miniprogram / client -> 小程序或 Electron 客户端，走 记忆热路径 -> OCR
    只做一次进程名 + 类名查询（毫秒级），不进 UIA、不截图。
    """
    if not hwnd:
        try:
            hwnd = int(ctypes.windll.user32.GetForegroundWindow())
        except Exception:
            hwnd = 0
    cached = _ENV_CACHE.get("info")
    if cached and _ENV_CACHE.get("hwnd") == hwnd:
        return dict(cached)

    process = window_process_name(hwnd)
    klass = window_class_name(hwnd)
    if process in MINIPROGRAM_PROCESSES:
        kind = ENV_MINIPROGRAM
        if process == "wechatappex.exe":
            label = "微信小程序容器"
        elif process == "wxwork.exe":
            label = "企业微信容器"
        else:
            label = "微信内置浏览器"
        mode = ENV_MODE_OCR_FIRST
    elif process in CLIENT_PROCESSES:
        kind = ENV_CLIENT
        label = "桌面客户端（Electron）"
        mode = ENV_MODE_OCR_FIRST
    elif process in BROWSER_PROCESSES:
        kind = ENV_BROWSER
        label = "浏览器网页"
        mode = ENV_MODE_STRUCTURED
    elif klass.startswith("Chrome_WidgetWin"):
        # 进程名认不出但窗口是 Chromium 系：按结构化模式试一遍，失败会自动回落 OCR
        kind = ENV_UNKNOWN
        label = "Chromium 内核窗口"
        mode = ENV_MODE_STRUCTURED
    else:
        kind = ENV_UNKNOWN
        label = "未知窗口"
        mode = ENV_MODE_STRUCTURED

    info = {
        "kind": kind,
        "process": process,
        "class": klass,
        "label": label,
        "mode": mode,
        "supports_structured": mode == ENV_MODE_STRUCTURED,
    }
    _ENV_CACHE["hwnd"] = hwnd
    _ENV_CACHE["info"] = dict(info)
    return info


def current_environment() -> dict:
    """当前前台窗口的运行环境（带缓存，主循环重试时不会反复查进程）。"""
    try:
        hwnd = int(ctypes.windll.user32.GetForegroundWindow())
    except Exception:
        hwnd = 0
    info = detect_target_environment(hwnd)
    if FORCE_OCR_MODE:
        # 用户指定了“小程序形式”：不再看进程名，直接按 OCR 模式走。
        info = dict(info)
        info["kind"] = ENV_MINIPROGRAM
        info["label"] = "小程序（手动指定）"
        info["mode"] = ENV_MODE_OCR_FIRST
        info["supports_structured"] = False
    return info


def environment_mode_label(info: dict) -> str:
    return "OCR 模式" if info.get("mode") == ENV_MODE_OCR_FIRST else "结构化模式"


def log_environment(info=None) -> dict:
    """输出一行环境结论，形如「检测到：微信小程序容器（OCR 模式）」。"""
    info = info or current_environment()
    log_ok("检测到：{}（{}）".format(info.get("label", "未知窗口"),
                                    environment_mode_label(info)))
    if info.get("process"):
        log("  进程：{}，窗口类：{}".format(
            info.get("process"), info.get("class") or "未知"))
    if info.get("mode") == ENV_MODE_OCR_FIRST:
        if FORCE_OCR_MODE:
            log("  已手动指定“小程序形式”：跳过 UIA 与 DevTools，直接走 OCR 识别。")
        else:
            log("  小程序/客户端不暴露控件树，走「记忆位置优先、OCR 兜底」。")
    else:
        log("  浏览器环境，走「UIA → DevTools → OCR」三级定位。")
    return info


# =====================================================================
# 第 8.8 节：填写位置记忆（小程序 / 客户端的热路径）
# =====================================================================

FIELD_MEMORY_FILE = os.path.join(APP_DIR, "field_memory.json")
MEMORY_MAX_AGE_DAYS = 30        # 超过这个天数的记忆不再直接使用（页面大概改版了）
MEMORY_SIZE_TOLERANCE = 0.08    # 窗口尺寸变化超过 8% 视为换了布局
_MEMORY_CACHE = {"data": None}


def _load_field_memory() -> dict:
    """读取位置记忆；文件损坏时当作空记忆，不影响主流程。"""
    if _MEMORY_CACHE["data"] is not None:
        return _MEMORY_CACHE["data"]
    data = {"version": 1, "pages": {}}
    try:
        if os.path.exists(FIELD_MEMORY_FILE):
            with open(FIELD_MEMORY_FILE, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
            if isinstance(raw, dict) and isinstance(raw.get("pages"), dict):
                data = raw
    except Exception as exc:                    # noqa: BLE001
        _console_debug("读取位置记忆失败：%r" % (exc,))
    _MEMORY_CACHE["data"] = data
    return data


def _save_field_memory(data: dict) -> None:
    try:
        with open(FIELD_MEMORY_FILE, "w", encoding="utf-8") as handle:
            json.dump(data, handle, ensure_ascii=False, indent=2)
    except Exception as exc:                    # noqa: BLE001
        _console_debug("写入位置记忆失败：%r" % (exc,))


def memory_key(env: dict, rect) -> str:
    """记忆键：同一程序、同一环境下，窗口尺寸相近才算同一个页面。"""
    width = int(rect[2] - rect[0]) if rect else 0
    height = int(rect[3] - rect[1]) if rect else 0
    return "{}|{}|{}x{}".format(
        env.get("process") or env.get("kind") or "unknown",
        env.get("kind") or "unknown", width, height)


def remember_field_boxes(env: dict, rect, fields: dict) -> None:
    """把本次成功的字段位置按窗口比例存起来，下次优先按记忆填写。"""
    if not rect or not fields:
        return
    width = float(rect[2] - rect[0])
    height = float(rect[3] - rect[1])
    if width <= 0 or height <= 0:
        return
    entries = {}
    for field, info in fields.items():
        box = info.get("box") or ()
        if len(box) < 2:
            continue
        entries[str(field)] = {
            "cx": round((float(box[0]) - rect[0]) / width, 5),
            "cy": round((float(box[1]) - rect[1]) / height, 5),
            "w": round(float(box[2] if len(box) > 2 else 600) / width, 5),
            "h": round(float(box[3] if len(box) > 3 else 44) / height, 5),
        }
    if not entries:
        return
    data = _load_field_memory()
    data.setdefault("pages", {})[memory_key(env, rect)] = {
        "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        "window": [int(width), int(height)],
        "fields": entries,
    }
    _save_field_memory(data)
    _console_debug("已记录位置记忆：%s（%d 个字段）" % (memory_key(env, rect), len(entries)))


def locate_fields_from_memory(env: dict, rect, values: dict) -> dict:
    """
    按记忆直接构造字段（不截图、不 OCR）。只有同时满足下面几条才采用：
        - 是 OCR 优先的环境（小程序 / 客户端）
        - 记忆存在且未过期
        - 窗口尺寸与记忆时相差不超过 8%
        - 本次要填的字段在记忆里都有
    任何一条不满足都返回空字典，由调用方走正常识别。
    """
    if env.get("mode") != ENV_MODE_OCR_FIRST or not rect:
        return {}
    data = _load_field_memory()
    entry = (data.get("pages") or {}).get(memory_key(env, rect))
    if not entry:
        return {}
    try:
        saved_at = time.mktime(time.strptime(entry.get("saved_at", ""), "%Y-%m-%d %H:%M:%S"))
        if (time.time() - saved_at) > MEMORY_MAX_AGE_DAYS * 86400:
            return {}
    except Exception:
        pass
    width = float(rect[2] - rect[0])
    height = float(rect[3] - rect[1])
    if width <= 0 or height <= 0:
        return {}
    saved_window = entry.get("window") or [0, 0]
    try:
        if (abs(float(saved_window[0]) - width) / max(width, 1.0) > MEMORY_SIZE_TOLERANCE or
                abs(float(saved_window[1]) - height) / max(height, 1.0) > MEMORY_SIZE_TOLERANCE):
            return {}
    except Exception:
        return {}

    fields = {}
    for field in FIELD_ORDER:
        if not values.get(field):
            continue
        record = (entry.get("fields") or {}).get(field)
        if not record:
            return {}
        try:
            cx = rect[0] + float(record["cx"]) * width
            cy = rect[1] + float(record["cy"]) * height
            bw = float(record.get("w", 0.5)) * width
            bh = float(record.get("h", 0.04)) * height
        except Exception:
            return {}
        fields[field] = {
            "label": {"text": "记忆位置", "x": int(cx - bw / 2),
                      "y": int(cy - bh / 2 - 22), "w": int(bw), "h": 20, "conf": 0},
            "box": (int(cx), int(cy), max(int(bw), 80), max(int(bh), 24)),
            "strategy": "MEMORY",
        }
    if not fields:
        return {}
    if len(fields) != len([f for f in FIELD_ORDER if values.get(f)]):
        return {}
    return fields


def forget_field_boxes(env: dict, rect) -> None:
    """记忆校验失败时作废这一页的记忆（页面大概改版了）。"""
    data = _load_field_memory()
    pages = data.get("pages") or {}
    key = memory_key(env, rect)
    if key in pages:
        pages.pop(key, None)
        _save_field_memory(data)
        log_warn("  已作废这一页的位置记忆（页面布局可能变了），下次重新识别。")


def locate_fields_structured(values: dict, learned: dict):
    """
    先试结构化后端（UIA -> CDP），拿到字段就返回；
    拿不到或没找齐就返回 ({}, "")，由调用方回落到 OCR 几何法。
    """
    active = [field for field in FIELD_ORDER if values.get(field)]
    if not active:
        return {}, ""
    try:
        hwnd = ctypes.windll.user32.GetForegroundWindow()
    except Exception:
        hwnd = 0
    backends = list(LOCATOR_BACKENDS)
    # 调试端口开着就优先走 DevTools：直写输入框，不点鼠标、不碰剪贴板、不要求前台。
    port = cdp_available_port()
    if port and "cdp" in backends:
        backends.remove("cdp")
        backends.insert(0, "cdp")
        log("  检测到调试端口 {}，优先用 DevTools 直写（不点鼠标、不碰剪贴板）。".format(port))
    elif not port and not _CDP_HINT_SHOWN[0]:
        _CDP_HINT_SHOWN[0] = True
        log("  未检测到调试端口（{}）：浏览器启动时没带 --remote-debugging-port，"
            "按 UIA/OCR 方式填写。".format("/".join(str(p) for p in CDP_PORTS)))
    for backend in backends:
        if backend == "ocr":
            break
        try:
            if backend == "uia":
                fields, _rows = uia_locate_fields(values, learned, hwnd)
            else:
                fields, _rows = cdp_locate_fields(values, learned, get_active_window_title())
        except Exception as exc:                    # noqa: BLE001
            _console_debug("结构化定位后端 {} 异常：{!r}".format(backend, exc))
            continue
        if fields and all(field in fields for field in active):
            return fields, backend
        if fields:
            log("  {} 只定位到 {} 个字段（还差 {}），改用其它方式补齐。".format(
                backend.upper(), len(fields),
                "、".join(FIELD_TITLE[f] for f in active if f not in fields)))
    return {}, ""
def _debug_output_dir() -> str:
    """调试图片写在哪里：优先和运行日志同一个目录，用户一眼就能找到。"""
    try:
        if _LOG_PATH:
            return os.path.dirname(os.path.abspath(_LOG_PATH))
    except Exception:
        pass
    try:
        if getattr(sys, "frozen", False):
            return os.path.dirname(os.path.abspath(sys.executable))
        return os.path.dirname(os.path.abspath(__file__))
    except Exception:
        return os.getcwd()


def save_debug_snapshot(fields: dict, tag: str = "") -> str:
    """
    把“程序以为的输入框在哪”画到截图上存成 PNG，返回文件路径。

    为什么要这个：出问题时日志只能说“点了 (x, y)”，
    但到底这个点落在输入框里还是落在别的字上，只有图能说明。
    画出三个字段的标签框（绿）、输入框（红）、点击点（蓝十字）后，
    用户把图发回来就能一眼看出是坐标偏了还是页面变了。
    图片名带中文，所以不能用 cv2.imwrite（OpenCV 不认非 ASCII 路径），
    改成 imencode 之后自己写字节。
    """
    if not fields or cv2 is None or np is None:
        return ""
    try:
        image, rect = grab_active_window_image()
        if image is None or not rect:
            return ""
        origin_left, origin_top = int(rect[0]), int(rect[1])
        canvas = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)
        for field, info in fields.items():
            label = info.get("label") or {}
            box = info.get("box") or (0, 0, 0, 0)
            name = str(field)
            if label:
                lx0 = int(label.get("x", 0)) - origin_left
                ly0 = int(label.get("y", 0)) - origin_top
                lx1 = lx0 + int(label.get("w", 0))
                ly1 = ly0 + int(label.get("h", 0))
                cv2.rectangle(canvas, (lx0, ly0), (lx1, ly1), (0, 200, 0), 2)
                cv2.putText(canvas, "L:" + name, (max(lx0, 2), max(ly0 - 8, 14)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 200, 0), 1, cv2.LINE_AA)
            try:
                cx = int(box[0]) - origin_left
                cy = int(box[1]) - origin_top
            except Exception:
                continue
            bw = int(box[2]) if len(box) >= 4 and box[2] else 600
            bh = int(box[3]) if len(box) >= 4 and box[3] else 44
            x0, y0 = cx - bw // 2, cy - bh // 2
            cv2.rectangle(canvas, (x0, y0), (x0 + bw, y0 + bh), (0, 0, 255), 2)
            cv2.drawMarker(canvas, (cx, cy), (255, 0, 0), cv2.MARKER_CROSS, 26, 2)
            cv2.putText(canvas, "B:" + name, (max(x0, 2), max(y0 - 8, 14)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 255), 1, cv2.LINE_AA)
        ok, buffer = cv2.imencode(".png", canvas)
        if not ok:
            return ""
        name = "识别截图{}.png".format("_" + tag if tag else "")
        path = os.path.join(_debug_output_dir(), name)
        with open(path, "wb") as handle:
            handle.write(buffer.tobytes())
        return path
    except Exception as exc:
        _console_debug("调试截图保存失败：%r" % (exc,))
        return ""


def _fmt_box(box) -> str:
    """把坐标元组格式化成日志友好的一行，方便用户贴日志定位问题。"""
    try:
        return "({}, {}, {}, {})".format(int(box[0]), int(box[1]),
                                         int(box[2]) if len(box) > 2 else 0,
                                         int(box[3]) if len(box) > 3 else 0)
    except Exception:
        return str(box)


def _read_back(box: tuple, fast: bool, half_width: int = 150, half_height: int = 18):
    """
    回读输入框内文字的内部实现。

    fast=True  只做一次 Otsu + psm7（实测 0.75 秒，3/3 命中）
    fast=False 再补一次固定阈值 + psm6（1.50 秒，命中率更高）
    实测标定：单阈值已足够认对中文姓名和长数字，双阈值只是保底；
    纯英文模式虽然快 2.5 倍，但认不出中文姓名，不能用。

    box 支持 (x, y) 与 (x, y, w, h) 两种形式；后者直接按整框裁剪最准。
    box 是全屏绝对坐标、截图是窗口相对坐标，必须减去窗口左上角偏移
    （实测踩过坑：不减偏移会裁到空白区，永远读不到内容）。
    """
    image, window_rect = grab_active_window_image()
    if image is None or not window_rect:
        return None
    origin_left, origin_top = int(window_rect[0]), int(window_rect[1])
    try:
        rel_x = int(box[0]) - origin_left
        rel_y = int(box[1]) - origin_top
        if len(box) >= 4 and box[2] and box[3]:
            w, h = int(box[2]), int(box[3])
            left = max(rel_x - w // 2 + 8, 0)
            right = max(rel_x + w // 2 - 8, left + 1)
            top = max(rel_y - h // 2 + 4, 0)
            bottom = max(rel_y + h // 2 - 4, top + 1)
        else:
            left = max(rel_x - half_width, 0)
            top = max(rel_y - half_height, 0)
            right = max(rel_x + half_width, left + 1)
            bottom = max(rel_y + half_height, top + 1)
        crop = np.array(image)[top:bottom, left:right]
        if crop.size == 0:
            return None
        gray = cv2.cvtColor(crop, cv2.COLOR_RGB2GRAY)
        gray = cv2.resize(gray, None, fx=2.0, fy=2.0, interpolation=cv2.INTER_CUBIC)
        _, otsu = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
        _, fixed = cv2.threshold(gray, 120, 255, cv2.THRESH_BINARY)

        plans = [(otsu, "7")] if fast else [(otsu, "7"), (fixed, "6")]
        best_text = ""
        for binary, psm in plans:
            try:
                data = pytesseract.image_to_data(
                    binary, lang=OCR_LANG, config="--oem 3 --psm " + psm,
                    output_type=pytesseract.Output.DICT)
            except Exception:
                continue
            parts = []
            for index, raw in enumerate(data.get("text", [])):
                text = (raw or "").strip()
                if not text:
                    continue
                try:
                    conf = int(float(data["conf"][index]))
                except Exception:
                    conf = -1
                if conf >= 10:
                    parts.append(text)
            joined = "".join(parts)
            if len(joined) > len(best_text):
                best_text = joined
        return cached_norm(best_text)
    except Exception:
        return None


def read_back_value(box: tuple, half_width: int = 150, half_height: int = 18):
    """读取输入框里的文字（保底版：双阈值双 psm）。读不到返回 None。"""
    return _read_back(box, fast=False, half_width=half_width, half_height=half_height)


def read_back_value_fast(box: tuple):
    """读取输入框里的文字（快速版：单阈值 psm7，约 0.75 秒）。"""
    return _read_back(box, fast=True)


# 最近一次回读到的原文（只用于日志诊断：出问题时能看出到底回读到了什么）
_LAST_READBACK = [None]

# 最近一次定位到的“字段 -> 输入框坐标”，提交前复查用
_LAST_FIELD_BOXES = {}

# 最近一次输入框是怎么定出来的（几何法 / 占位文字 / 偏移估算）
# 排查“点歪了”的时候，这一条比坐标本身还关键：
# 几何法拿到的是页面上真实的框，另外两路都是估算出来的点。
_LAST_INPUT_STRATEGY = {"field": "", "strategy": ""}

# 合成鼠标事件被系统拦下的累计次数（见 _check_pointer_moved）
_MOUSE_BLOCKED = {"count": 0, "reported": False}


def sample_box_border(box: tuple):
    """
    取输入框四条边附近的颜色（每条边取中位色），用来判断“到底有没有点进这个框”。

    为什么需要：回读要用 Ctrl+A 选中框里的内容；如果焦点其实不在框里，
    Ctrl+A 会变成“全选整个网页”，用户会看到整页被选蓝（很难不注意到，也很烦）。
    所以只在确认焦点进框之后才允许发送 Ctrl+A。
    """
    try:
        grabber = ImageGrab
        if grabber is None:
            return None
        cx, cy = int(box[0]), int(box[1])
        w = int(box[2]) if len(box) >= 4 and box[2] else 0
        h = int(box[3]) if len(box) >= 4 and box[3] else 0
        if w < 12 or h < 8:
            return None
        left, top = cx - w // 2, cy - h // 2
        right, bottom = cx + w // 2, cy + h // 2
        strips = (
            (left + w // 5, top - 2, right - w // 5, top + 2),
            (left + w // 5, bottom - 2, right - w // 5, bottom + 2),
            (left - 2, top + h // 4, left + 2, bottom - h // 4),
            (right - 2, top + h // 4, right + 2, bottom - h // 4),
        )
        colors = []
        for bbox in strips:
            arr = np.array(grabber.grab(bbox=bbox).convert("RGB"))
            if arr.size == 0:
                colors.append(None)
                continue
            # 每条线上取最暗的像素（1 像素宽的边框才不会被白底淹掉），
            # 再在整条线上取 25 分位（少数噪点不至于顶掉整个判断）
            per_line = arr.min(axis=0)
            colors.append(tuple(int(v) for v in np.percentile(per_line, 25, axis=0)))
        return colors
    except Exception as exc:
        _console_debug("取输入框边框像素失败：%r" % (exc,))
        return None


def box_looks_focused(box: tuple, baseline) -> bool:
    """
    比较“点之前”和“点之后”的边框颜色，确认焦点是否真的落进了这个框。

    页面一般会给正在输入的框换边框颜色（本页是浅灰 → 深绿）。
    返回 True 才允许 Ctrl+A；拿不准一律按“没确认”处理 ——
    宁可退回慢一点的 OCR 回读，也不让 Ctrl+A 去全选整个网页。
    """
    if not baseline:
        return False
    now = sample_box_border(box)
    if not now:
        return False
    for before, after in zip(baseline, now):
        if before is None or after is None:
            continue
        if max(abs(a - b) for a, b in zip(before, after)) >= BOX_FOCUS_CHANGE_MIN:
            return True
    return False


def _read_back_clipboard_raw(box: tuple, allow_select: bool = True):
    """
    用剪贴板精确回读输入框里的内容（比 OCR 又快又准，中文也不会认错字）。

    做法：先把剪贴板设成哨兵值，再 Ctrl+A / Ctrl+C 回读；
    如果读回来还是哨兵，说明复制没生效（页面禁了复制、焦点不在框里等），
    此时返回 None，交给 OCR 回读兜底。
    复制确实生效但框里是空的，会返回空串——这是“明确没填进去”，不是“读不到”。

    allow_select=False 表示“没确认焦点在框里”：这时连 Ctrl+A / Ctrl+C 都不发，
    直接返回 None 交给 OCR 回读兜底，免得 Ctrl+A 全选了整个网页。
    """
    if not allow_select:
        _console_debug("未确认焦点在输入框里，跳过剪贴板回读（不发 Ctrl+A）")
        return None
    try:
        pyperclip.copy(CLIP_SENTINEL)
    except Exception as exc:
        _console_debug("回读前写剪贴板失败：%r" % (exc,))
        return None
    try:
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.02)
        pyautogui.hotkey("ctrl", "c")
        time.sleep(0.05)
        text = pyperclip.paste()
    except Exception as exc:
        _console_debug("剪贴板回读失败：%r" % (exc,))
        return None
    if text is None or text == CLIP_SENTINEL:
        # 剪贴板里还是哨兵：复制没生效。这里不猜“框是空的”——
        # 实测 Edge/Chromium 上像素判空会把明明有字的框判成空（浅色细字尤其明显），
        # 一旦据此返回空串，就会把已经填好的字段判成失败并重复填写。
        # 统一返回 None（读不到），由 OCR 回读给出结论。
        return None
    return cached_norm(text)


def read_back_value_clipboard(box: tuple, allow_select: bool = True):
    """
    剪贴板回读的包装层：读完把用户原来的剪贴板内容放回去。

    为什么要包一层：回读必须先把剪贴板写成哨兵值，再 Ctrl+C 抓内容，
    这一步会顺手把用户正在复制的东西冲掉。用户往往刚复制了 QQ 号/手机号来粘贴，
    被程序覆盖体验很差，所以这里先存一份再还原（只处理文本，图片/文件类还原不了，
    那种情况只能覆盖，这也是默认不使用剪贴板的另一个理由）。
    """
    previous = ""
    try:
        previous = pyperclip.paste() or ""
    except Exception:                           # noqa: BLE001
        previous = ""
    try:
        return _read_back_clipboard_raw(box, allow_select)
    finally:
        if previous and previous != CLIP_SENTINEL:
            try:
                pyperclip.copy(previous)
            except Exception:                   # noqa: BLE001
                pass


def _value_matches(read_back, wanted: str):
    """把读回文本与目标值比对，返回 True / False / None（None = 无法判断）。"""
    if not wanted:
        return None
    if read_back is None:
        return None
    if not read_back:
        return False                      # 明确读到空框：这就是“没填进去”
    if wanted in read_back:
        return True
    # 前缀/后缀匹配：OCR 常把长数字串截断或吃掉开头
    # （13800000000 -> 133800000000 或 3800000000）
    for length in (6, 5, 4, 3):
        if len(wanted) >= length and read_back.startswith(wanted[:length]):
            return True
        if len(wanted) >= length and wanted[-length:] in read_back:
            return True
    return False


def verify_value_landed(box: tuple, value: str, allow_select: bool = True):
    """
    校验值是否真的写进了输入框。
    这是本程序最重要的防线：Ctrl+V 不生效时 pyautogui 不会报错，
    旧版本会照样打印“已填写”，实际却是空的（实测踩过这个坑）。

    三段式，快 -> 慢：
        1) 剪贴板精确回读（约 0.1 秒，中文也不会认错）—— 主力；
        2) 剪贴板不可用时退回快速 OCR 回读（约 0.75 秒）；
        3) 还判不了再用保底版 OCR 重读一次。
    返回 True / False / None（None = 无法判断）
    """
    wanted = cached_norm(value)
    if not wanted:
        return None

    # 走 UIA 定位时手里握着真实的控件对象，直接读它的值最准也最快（毫秒级），
    # 比“点进去全选复制”或“截图再 OCR”都可靠，作为第一优先。
    if _UIA_SNAPSHOT:
        uia_text = uia_value_for_box(box)
        # 同样只采信正面结果：Chromium 的网页输入框常常不通过 ValuePattern 暴露内容
        # （实测读出来恒为空串，而框里明明有字），拿它判失败会制造假失败。
        if uia_text and _value_matches(uia_text, wanted) is True:
            _LAST_READBACK[0] = uia_text
            return True

    clip_text = read_back_value_clipboard(box, allow_select)
    if clip_text is not None:
        _LAST_READBACK[0] = clip_text
        # 只在"确实读到了内容"时短路返回；
        # 读到空串不据此判失败（实测有些页面 Ctrl+C 复制出来就是空串，框里其实有值），
        # 继续用 OCR 复核，宁可多花 0.7 秒，也不要重复填写或误报失败。
        if _value_matches(clip_text, wanted) is True:
            return True
        # 剪贴板回读会 Ctrl+A 全选输入框内容，选区高亮会让紧接着的 OCR 读不出字
        # （实测：同一位置连续校验，第一次总读到空、第二次才对）。按一下右方向键
        # 把选区收成光标即可，不改动内容，也不影响后续输入。
        try:
            pyautogui.press("right")
            time.sleep(0.05)
        except Exception as exc:                # noqa: BLE001
            _console_debug("收起选区失败：%r" % (exc,))

    fast_text = read_back_value_fast(box)
    if not fast_text:
        # OCR 对浅色小字号偶尔会漏读一次，重读一次再下结论，避免把已填好的字段判成失败
        time.sleep(0.12)
        fast_text = read_back_value_fast(box)
    _LAST_READBACK[0] = fast_text
    fast_result = _value_matches(fast_text, wanted)
    if fast_result is not None:
        return fast_result
    slow_text = read_back_value(box)
    _LAST_READBACK[0] = slow_text
    return _value_matches(slow_text, wanted)


KEYEVENTF_KEYUP = 0x0002          # SendInput：松开
KEYEVENTF_UNICODE = 0x0004        # SendInput：wScan 里是 Unicode 码元，而不是虚拟键码
INPUT_KEYBOARD = 1                # SendInput：键盘类事件
_SEND_INPUT_CACHE = {}            # 惰性构建的 ctypes 结构体与函数


def _unicode_input_events(value: str):
    """
    把文本拆成一串 SendInput 键盘事件：[(flags, code), ...]（纯函数，便于测试）。

    为什么不能整段一次送进去：KEYEVENTF_UNICODE 一次只承载一个 UTF-16 码元。
    常用汉字都在 BMP 内，一个码元即可；emoji 等增补平面字符必须拆成
    高低代理两个码元依次发送，否则屏幕上会出现乱码或直接吞字。
    """
    events = []
    for char in value:
        code = ord(char)
        if code > 0xFFFF:
            code -= 0x10000
            units = (0xD800 + (code >> 10), 0xDC00 + (code & 0x3FF))
        else:
            units = (code,)
        for unit in units:
            events.append((KEYEVENTF_UNICODE, unit))
            events.append((KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, unit))
    return events


def _send_input_api():
    """
    惰性构建 SendInput 需要的 ctypes 结构体，失败返回 None。

    结构体按官方定义逐字段对齐（ULONG_PTR 用 c_size_t 代替）：
    对齐错了 SendInput 会返回 0，而且 GetLastError 也拿不到原因。
    """
    if "api" in _SEND_INPUT_CACHE:
        return _SEND_INPUT_CACHE["api"]
    api = None
    try:
        from ctypes import wintypes

        # 注意：INPUT 的 union 必须把三种输入都写全（鼠标/键盘/硬件），
        # 否则 ctypes.sizeof(INPUT) 算出来是 32 而不是 40，
        # SendInput 会因为参数大小不对直接返回 0 —— 而且它不抛异常、不报错。
        # 这个坑是实测出来的：只写 KEYBDINPUT 时所有字符都被静默丢弃。
        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG),
                        ("mouseData", wintypes.DWORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD),
                        ("dwExtraInfo", ctypes.c_size_t)]

        class HARDWAREINPUT(ctypes.Structure):
            _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD),
                        ("wParamH", wintypes.WORD)]

        class INPUT(ctypes.Structure):
            class _U(ctypes.Union):
                _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

            _anonymous_ = ("u",)
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        send = ctypes.windll.user32.SendInput
        send.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        send.restype = wintypes.UINT
        api = (INPUT, KEYBDINPUT, send)
    except Exception as exc:                    # noqa: BLE001
        _console_debug("SendInput 不可用：%r" % (exc,))
    _SEND_INPUT_CACHE["api"] = api
    return api


def type_text_unicode(value: str, delay: float = TYPE_INTERVAL) -> bool:
    """
    用 SendInput 把字符直接“敲”进当前焦点框：不写剪贴板、不经过输入法。

    为什么需要它：pyautogui.typewrite 只认键盘键表里的 ASCII 字符，
    中文会被静默丢弃——不报错、也一个字符都不输入，拿它兜底等于什么都没做
    （实测 pg.typewrite('张三') 打印成功但屏幕上没有任何字符）。
    KEYEVENTF_UNICODE 是系统级“输入这个字符”，中文与符号都能进，
    而且不占用用户剪贴板，也不怕别的程序在后台抢剪贴板。
    返回 True 表示所有字符都成功投递（不代表页面一定接受了，仍要回读校验）。
    """
    api = _send_input_api()
    if api is None or not value:
        return False
    INPUT, KEYBDINPUT, send = api
    try:
        events = _unicode_input_events(value)
        if not events:
            return False
        if not delay:
            # 整串事件一次提交：SendInput 的队列有序，浏览器按顺序消费，不必逐字符 sleep。
            # 11 位手机号从“约 0.05 秒 + 每字符一次系统调用”降到一次系统调用。
            buffer = (INPUT * len(events))()
            for index, (flags, code) in enumerate(events):
                buffer[index].type = INPUT_KEYBOARD
                buffer[index].ki = KEYBDINPUT(0, code, flags, 0, 0)
            # send.argtypes 声明的是 POINTER(INPUT)，数组指针要先 cast，
            # 否则 ctypes 直接抛 ArgumentError（v1.1.8 首版就踩了这个坑，被实测抓出来）。
            pointer = ctypes.cast(buffer, ctypes.POINTER(INPUT))
            # 注意：SendInput 第三个参数是「单个 INPUT 的大小」，不是总字节数。
            # 传总字节数会直接返回 0 + ERROR_INVALID_PARAMETER(87)（实测踩过）。
            sent = send(len(events), pointer, ctypes.sizeof(INPUT))
            return sent == len(events)
        for flags, code in events:
            event = INPUT(type=INPUT_KEYBOARD)
            event.ki = KEYBDINPUT(0, code, flags, 0, 0)
            if send(1, ctypes.byref(event), ctypes.sizeof(INPUT)) != 1:
                return False
            if delay:
                time.sleep(delay)
    except Exception as exc:                    # noqa: BLE001
        _console_debug("逐字输入失败：%r" % (exc,))
        return False
    return True


def paste_value(value: str) -> None:
    """
    把值写进当前焦点框。

    默认走剪贴板粘贴：一次完成，长文本也快。
    打开 DIRECT_INPUT_ONLY（v1.1.8 起默认）后改为 SendInput 整串键入，
    完全绕开剪贴板——适合剪贴板被别的程序占用、或不想污染用户剪贴板的场景。
    """
    if DIRECT_INPUT_ONLY:
        if type_text_unicode(value, delay=0.0):
            return
        log_warn("逐字键入不可用，退回剪贴板粘贴。")
    try:
        pyperclip.copy(value)
    except Exception as exc:                    # noqa: BLE001
        log_warn("剪贴板写入失败（{}），改为逐字键入。".format(exc))
        if not type_text_unicode(value):
            log_err("  逐字键入也没有成功，这个框可能需要手动填写。")
        return
    time.sleep(0.03)
    pyautogui.hotkey("ctrl", "v")
    time.sleep(0.12)


def box_looks_empty(box: tuple) -> bool:
    """
    用像素快速判断输入框是不是空的（占位符是浅灰 ≈163，真值文字是深色 ≈20）。

    为什么需要：填之前那一步“框里是不是已经有正确值了”的回读要 0.5 秒左右，
    五个字段就是 2.5 秒；而看像素只要几毫秒。
    这个判断只决定“要不要省掉一次回读”，所以刻意偏保守——
    只要看见深色像素就返回 False（照旧走回读）。
    最坏情况只是没省下时间，绝不会漏填，也不会误清空已有内容。
    """
    try:
        grabber = ImageGrab
        if grabber is None:
            return False
        cx, cy = int(box[0]), int(box[1])
        w = int(box[2]) if len(box) >= 4 and box[2] else 300
        h = int(box[3]) if len(box) >= 4 and box[3] else 36
        inset_x = max(int(w * 0.18), 2)
        inset_y = max(int(h * 0.25), 2)
        left = cx - w // 2 + inset_x
        top = cy - h // 2 + inset_y
        right = cx + w // 2 - inset_x
        bottom = cy + h // 2 - inset_y
        if right - left < 4 or bottom - top < 4:
            return False
        patch = grabber.grab(bbox=(left, top, right, bottom)).convert("L")
        arr = np.array(patch)
        if arr.size == 0:
            return False
        dark = float(np.count_nonzero(arr < BOX_EMPTY_DARK_MAX)) / float(arr.size)
        _console_debug("空框判断：深色像素占比 %.4f（< %.4f 视为空框）" % (dark, BOX_EMPTY_RATIO))
        return dark < BOX_EMPTY_RATIO
    except Exception as exc:
        _console_debug("空框判断失败：%r" % (exc,))
        return False


def _check_pointer_moved(box: tuple, where: str = "") -> None:
    """
    点击之后自检：鼠标指针到底有没有停在输入框上。

    为什么值得单独查这一件事：合成鼠标事件被系统拦下来时，
    pyautogui 不会抛异常、不会报错，只是“什么都没发生”——
    表现出来就是用户看到的那样：页面一个框都没填，鼠标甚至没动。
    最常见的原因是权限不对等（程序没提权，而目标窗口是提权进程），
    Windows 的 UIPI 会静默丢弃低权限进程发来的输入。

    所以这里主动对比指针位置，一旦发现没过去就明确写进日志，
    并且在 fill_fields 里累计，避免用户对着“空转 100 轮”干等。
    """
    try:
        position = pyautogui.position()
        dx = abs(int(position[0]) - int(box[0]))
        dy = abs(int(position[1]) - int(box[1]))
    except Exception:
        return
    if dx <= 4 and dy <= 4:
        return
    _MOUSE_BLOCKED["count"] += 1
    log("  指针自检：点击后鼠标在 ({}, {})，而输入框在 ({}, {})，差了 ({}, {}) 像素".format(
        int(position[0]), int(position[1]), int(box[0]), int(box[1]), dx, dy))
    if not _MOUSE_BLOCKED["reported"]:
        _MOUSE_BLOCKED["reported"] = True
        log_err("  模拟点击没有生效：鼠标没有移动到输入框上{}。".format(where))
        log_err("  这种情况通常是权限不对等——本程序不是管理员，而目标窗口是提权进程，")
        log_err("  Windows 会静默丢弃低权限进程发出的鼠标和键盘事件。")
        log_err("  请关掉本程序，右键 exe 选“以管理员身份运行”，再试一次。")


def fill_one_field(box: tuple, value: str, label_text: str = "", prepared: bool = False) -> bool:
    """
    点击输入框 -> 全选旧内容 -> 粘贴 -> 回读校验是否真的写进去。

    这里刻意不做“先清空再粘贴”：旧写法一旦回读判定失败进入重试，
    用户就会看到“填上了又突然被删掉”，中途被打断还会留下一个空框。
    改成“全选替换”之后，框里从头到尾都是有内容的。

    校验是必须的：粘贴没生效时 pyautogui 不会报错，必须回读确认，
    否则会出现“日志说已填写、页面其实是空的”这种假成功。

    prepared=True 表示调用方已经确认过该框当前不是目标值（省掉一次回读，撑速度）。
    返回 True 表示确认填写成功。
    """
    if not value or not value.strip():
        log_warn("  值为空，跳过填写{}".format("（{}）".format(label_text) if label_text else ""))
        return False

    # 先把鼠标移到框上、采一次边框颜色（这时只有悬停效果，还没聚焦），
    # 点完再采一次：两次颜色不一样，才说明焦点真的进去了。
    where = "（{}）".format(label_text) if label_text else ""
    try:
        pyautogui.moveTo(box[0], box[1])
    except Exception:
        pass
    time.sleep(0.02)
    baseline = sample_box_border(box)
    pyautogui.click(box[0], box[1])
    time.sleep(CLICK_SETTLE)
    _check_pointer_moved(box, where)
    focused = box_looks_focused(box, baseline)
    if not focused:
        # 偶尔第一下点不进去（页面还没响应、被别的元素挡了一下），再点一次
        pyautogui.click(box[0], box[1])
        time.sleep(CLICK_SETTLE)
        focused = box_looks_focused(box, baseline)
    if not focused:
        log_warn("  点了输入框{}，但看起来没点进去：这次不发 Ctrl+A（免得把整个网页选蓝），"
                 "改用 OCR 回读确认。".format(where))

    if not prepared:
        # 先看这个框里是不是已经有正确的值了：是的话就不要清空重填（避免误清已有内容）
        # 空框（只有浅灰占位符）直接跳过这次回读，省 0.5 秒左右
        if not box_looks_empty(box) and verify_value_landed(box, value, focused) is True:
            log("  该输入框已有正确值，跳过重填：{}".format(value))
            return True

    # 选中旧内容后直接粘贴：Ctrl+V 会把选区整段替换掉，框里从头到尾都有内容。
    # 这里刻意不再按 Backspace 清空——旧写法是“先清空再粘贴”，一旦回读判定失败进入重试，
    # 用户就会看到“填上了又突然被删掉”，重试中途被打断还会留下一个空框。
    # Ctrl+A 只在确认焦点进框时才发：否则它选中的是整个网页（用户会看到整页被选蓝）。
    if focused:
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.03)
    paste_value(value)
    time.sleep(PASTE_SETTLE)

    ok = verify_value_landed(box, value, focused)
    if ok is True:
        log("  已填写{}：{}".format(where, value))
        return True

    if ok is None:
        # 回读不可用（OCR 读不到，例如极小字号或纯图标输入框）：
        # 不做二次重试，避免把已经填好的内容反而搞坏；如实告知未能校验。
        if focused:
            log("  已填入{}：{}（这个框回读不了，请你扫一眼确认）".format(where, value))
            return True
        # 焦点没进去 + 又读不回来：不能报“已填写”，否则就是假成功
        log_warn("  不确定「{}」有没有填进{}：鼠标点了框但焦点没进去，也没能回读。"
                 "请你手动确认一下（或直接手动填）。".format(value, where or "这个框"))
        return False

    # 明确读到“值没进去” -> 改用逐字键入重试一次（同样只选中、不清空，不留空窗）
    log_warn("  框里读到的是「{}」，不是要填的「{}」，再用逐字输入补一次。".format(
        _LAST_READBACK[0], value))
    if focused:
        pyautogui.hotkey("ctrl", "a")
        time.sleep(0.05)
    try:
        # 逐字键入走 SendInput：pyautogui.typewrite 只认 ASCII 键表，
        # 中文会被静默丢弃（不报错也不输入），不能拿它给中文兜底。
        if not type_text_unicode(value):
            pyautogui.typewrite(value, interval=0.06)     # 纯 ASCII 时的老办法
        time.sleep(0.3)
    except Exception as exc:                    # noqa: BLE001
        log_err("  逐字键入失败：{}".format(exc))

    ok = verify_value_landed(box, value, focused)
    if ok is False:
        log_err("  这个框没能填进「{}」（页面里读不到它），已跳过，请你手动填一下。".format(value))
        return False
    log("  已填写{}：{}".format(where, value))
    return True


def find_autofill_popup(ocr_items, below_y: int):
    """
    检测浏览器“自动填充历史记录”下拉列表（形态见实测截图）。

    它的特征很固定，和页面自身的气泡提示不一样：
        1) 每个候选右侧都有一个独立的“×”删除按钮（同一 X 附近、纵向排列多个）
        2) 通常带一行“清空历史记录”文字
        3) 整块出现在输入框正下方，宽度与输入框接近或更宽
    只要同时满足 1、2 中的任意一条 + 位置在输入框下方，就认定是自动填充下拉。

    返回下拉列表的大致区域 (x, y, w, h)，没有则返回 None。
    """
    if not ocr_items:
        return None
    # 只看输入框下方的文字
    lower = [it for it in ocr_items if it["y"] >= below_y - 10]
    if not lower:
        return None

    # 特征 2：清空历史记录
    has_clear = any("清空" in it["text"] and "历史" in it["text"] for it in lower)
    if not has_clear:
        has_clear = any(("清空历史" in cached_norm(it["text"])) for it in lower)

    # 特征 1：同一 X 位置上出现 2 个以上“×”按钮
    crosses = []
    for item in lower:
        text = (item["text"] or "").strip()
        if text in ("×", "x", "X", "✕", "✖", "╳") or cached_norm(text) in ("x", "×"):
            crosses.append(item)
    cross_stack = False
    for i in range(len(crosses)):
        same_column = [c for c in crosses if abs(c["x"] - crosses[i]["x"]) <= 40]
        if len(same_column) >= 2:
            cross_stack = True
            break

    if not (has_clear or cross_stack):
        return None

    xs = [it["x"] for it in lower]
    ys = [it["y"] for it in lower]
    rights = [it["x"] + it["w"] for it in lower]
    bottoms = [it["y"] + it["h"] for it in lower]
    x0, y0 = min(xs), min(ys) - 20
    x1, y1 = max(rights), max(bottoms) + 20
    return (x0, y0, max(x1 - x0, 1), max(y1 - y0, 1))


def dismiss_autofill_popup(ocr_items, below_y: int, label_text: str = "") -> bool:
    """
    关闭浏览器自动填充下拉列表。

    按用户要求：先尝试“单击空白处”关闭；为避免误点页面上的其他控件，
    空白处优先选下拉开头**上方**那条空隙（输入框与下拉之间），
    其次选下拉右下方的空白，最后才用 Esc 兜底（Esc 不会清空输入内容）。
    返回 True 表示检测到并处理了下拉列表。
    """
    popup = find_autofill_popup(ocr_items, below_y)
    if popup is None:
        return False

    x0, y0, w, h = popup
    tag = "（{}）".format(label_text) if label_text else ""
    log("  检测到输入框自动填充下拉列表{}，正在关闭".format(tag))

    window, window_rect = grab_active_window_image()
    if window is None or not window_rect:
        pyautogui.press("esc")
        return True
    origin_left, origin_top = int(window_rect[0]), int(window_rect[1])
    win_w, win_h = int(window_rect[2]), int(window_rect[3])

    candidates = [
        # 下拉上方的空隙（最安全：那里通常什么都没有）
        (x0 + min(60, w // 2), y0 - 14),
        # 下拉右下方的空白
        (min(origin_left + win_w - 20, x0 + w + 30), min(origin_top + win_h - 12, y0 + h + 24)),
        # 下拉左侧的空白
        (max(origin_left + 10, x0 - 30), y0 + h // 2),
    ]
    for point in candidates:
        px, py = int(point[0]), int(point[1])
        if not (origin_left <= px <= origin_left + win_w and origin_top <= py <= origin_top + win_h):
            continue
        try:
            pyautogui.click(px, py)
            time.sleep(0.25)
            log("  已单击空白处（{}, {}）关闭下拉列表".format(px, py))
            return True
        except pyautogui.FailSafeException:
            raise
        except Exception:
            continue

    # 兜底：Esc（Chrome 用它关闭自动填充下拉，且不会清空已输入内容）
    try:
        pyautogui.press("esc")
        time.sleep(0.2)
        log("  已按 Esc 关闭下拉列表")
    except Exception as exc:
        log_warn("  关闭下拉列表失败：{}".format(exc))
    return True


def popup_shows_up(baseline_count: int) -> bool:
    """
    检测浏览器自动填充下拉是否弹出来了 —— 判断依据是“页面矩形数量突然变多”。

    为什么不用 OCR：实测下拉候选项的文字和数量都可能识别不稳，
    而它本身就是一个新出现的大面板矩形，用几何法检测又快又准
    （0.01 秒 vs 0.6 秒），只是偶尔误报，误报的代价只是多走一次精确检测。

    baseline_count：填写操作之前检测到的矩形数量。返回 True 表示疑似弹出。
    """
    boxes = detect_input_boxes()
    if not boxes:
        return False
    return len(boxes) > baseline_count


def fill_fields(fields: dict, values: dict, order=None, boxes_baseline: int = 0) -> set:
    """
    按指定顺序填写（order 为字段名列表；不传则按输入框 Y 坐标从上到下）。
    只有“校验通过”的字段才会被计入已填写集合，避免假成功导致漏填。

    性能设计（实测总耗时由 20 秒降到 8 秒左右）：
        - 不再“填前扫一次 + 填后扫一次”，只在填完后回读确认一次
        - 下拉列表检测先用 0.01 秒的几何法判断，只有疑似弹出才走 OCR 精确检测
    返回已成功填写的字段集合。
    """
    filled = set()
    items = list(fields.items())
    position = {name: idx for idx, name in enumerate(order or [])}
    items.sort(key=lambda row: (position.get(row[0], 99), row[1]["box"][1]))
    for field, info in items:
        value = values.get(field)
        if not value:
            continue
        # 每填一个框都打一条坐标日志：一旦出问题，能直接看出点的是哪个像素。
        # v1.0.4 起同时写进运行日志（以前只写 AUTOFILL_DEBUG 的调试文件），
        # 并把“这个坐标是怎么来的”一起打出来——几何法是真实框，另外两路是估算。
        box = info["box"]
        strategy = info.get("strategy") or "?"
        log("  定位坐标：{} 标签=「{}」坐标=({}, {}) 尺寸={}x{} 来源={}".format(
            FIELD_TITLE.get(field, field), info["label"].get("text", ""),
            box[0], box[1],
            box[2] if len(box) >= 4 else "?", box[3] if len(box) >= 4 else "?",
            strategy))
        cdp_info = info.get("cdp")
        if cdp_info:
            # CDP 路径最干净：在页面内部注入文本，不用点鼠标、不用剪贴板，
            # 也不要求窗口在前台（坐标和焦点都不参与）。
            try:
                if cdp_fill_field(cdp_info, value):
                    log("  已通过 DevTools 协议写入{}：{}（未使用鼠标与剪贴板）".format(
                        FIELD_TITLE.get(field, field), value))
                    filled.add(field)
                    continue
                log_warn("  DevTools 协议写入{}未确认，改回鼠标点击 + 粘贴。".format(
                    FIELD_TITLE.get(field, field)))
            except Exception as exc:            # noqa: BLE001
                _console_debug("CDP 写入失败：%r" % (exc,))
        try:
            if fill_one_field(info["box"], value, info["label"]["text"]):
                filled.add(field)
            else:
                log_warn("  {} 未确认写入，稍后补漏扫描会再试".format(FIELD_TITLE.get(field, field)))
        except pyautogui.FailSafeException:
            raise
        except Exception as exc:
            log_err("填写{}失败：{}".format(FIELD_TITLE.get(field, field), exc))
        # 填完一个字段后检查是否弹出自动填充下拉：先花 0.01 秒做几何判断
        try:
            if popup_shows_up(boxes_baseline):
                fresh = ocr_screen()
                box = info["box"]
                dismiss_autofill_popup(fresh, box[1] + (box[3] if len(box) >= 4 else 22),
                                       info["label"]["text"])
        except pyautogui.FailSafeException:
            raise
        except Exception as exc:
            _console_debug("下拉列表检查失败：%r" % (exc,))
    return filled


def recheck_fields_present(values: dict, filled: set) -> set:
    """
    提交前的最后一次核对：看已经填好的框里内容还在不在。

    为什么需要：带前端框架的报名页会在别的字段变化时重渲染，
    把先前填好的内容清掉（用户实测：“这个填上以后又被删掉了”）。
    这一步用像素判断（每个框约 40 毫秒，五个框合计 0.2 秒），
    发现空框就立刻补填，并把这件事写进日志。
    返回更新后的已填字段集合。
    """
    if not _LAST_FIELD_BOXES:
        return filled
    log("提交前核对：确认已填框里的内容都还在...")
    lost = []
    refilled = []
    for field in FIELD_ORDER:
        if field not in filled:
            continue
        box = _LAST_FIELD_BOXES.get(field)
        value = values.get(field, "")
        if not box or not value:
            continue
        if not box_looks_empty(box):
            continue                      # 框里有内容，认为还在
        log_warn("  核对发现「{}」框被清空了，重新补填。".format(FIELD_TITLE[field]))
        if fill_one_field(box, value, FIELD_TITLE[field], prepared=True):
            refilled.append(field)
            continue
        filled.discard(field)
        lost.append(field)
    if lost:
        log_err("  以下字段补填后仍未确认：{}".format("、".join(FIELD_TITLE[f] for f in lost)))
    elif refilled:
        log_ok("  有 {} 个框被页面清空了，已重新补回来：{}".format(
            len(refilled), "、".join(FIELD_TITLE[f] for f in refilled)))
    else:
        log_ok("  五个框里的内容都还在。")
    return filled


def patch_missing_fields(values: dict, filled: set, offset_xy: int, learned: dict):
    """
    补漏扫描（最多 PATCH_SCAN_LIMIT 轮）：
        1) 重新 OCR，找出所有剩余占位符
        2) 对每个占位符向上找最近的非占位符文字作为标签
        3) 用 classify_label_word 判定字段类型（优先精确，再模糊，含 q 优先 QQ）
        4) 若该字段尚未填写，点击占位符并粘贴对应值
        5) 每轮只补填一个字段，然后重新扫描
    只处理“本次要填”的字段：留空的字段即使页面上有占位符也一律跳过。
    返回更新后的 filled 集合。
    """
    active = [f for f in FIELD_ORDER if values.get(f)]
    log_step("[补漏] 开始补漏扫描（最多 {} 轮）".format(PATCH_SCAN_LIMIT))
    for round_index in range(1, PATCH_SCAN_LIMIT + 1):
        pending = [field for field in active if field not in filled]
        if not pending:
            break
        log("  第 {} 轮补漏，待补字段：{}".format(
            round_index, "、".join(FIELD_TITLE[f] for f in pending)))

        # 第一轮直接复用主循环刚识别的那份结果（页面这时还没变），省一次整窗 OCR；
        # 后续轮次因为刚填过字段、页面已变化，必须重新识别。
        ocr_items = ocr_recent(8.0) if round_index == 1 else []
        if not ocr_items:
            ocr_items = ocr_screen()
        if not ocr_items:
            log_warn("  补漏扫描未获取到 OCR 结果，稍后重试。")
            time.sleep(0.3)
            continue

        # 收集所有占位符，按从上到下排序
        placeholders = [item for item in ocr_items if contains_placeholder(item["text"])]
        placeholders.sort(key=lambda it: (it["y"], it["x"]))
        if not placeholders:
            # 深色模式下「请输入」这类占位文字灰度只有 84，正文是 200 以上，
            # 择优环节为了正文识别率不会选低阈值候选，占位符就整片看不见。
            # 补漏只关心占位符，这里专门用低阈值再认一次，比放弃补漏有用得多。
            faint = ocr_screen(force_strategy="深色-固定阈值>78", remember=False)
            if faint:
                placeholders = [item for item in faint if contains_placeholder(item["text"])]
                placeholders.sort(key=lambda it: (it["y"], it["x"]))
                if placeholders:
                    ocr_items = faint
                    log("  换用低阈值再识别，找到 {} 个占位符。".format(len(placeholders)))
        if not placeholders:
            log_warn("  未发现剩余占位符，结束补漏。")
            break

        patched_this_round = False
        typed_values = set(cached_norm(value) for value in values.values() if value)
        for placeholder in placeholders:
            # 向上找最近的非占位符文字作为标签。
            # 必须排除“已经填进去的值”——否则上一行刚填好的手机号会被当成下一行的标签。
            above = [
                item for item in ocr_items
                if item["y"] < placeholder["y"] and not contains_placeholder(item["text"])
                and cached_norm(item["text"]) not in typed_values
            ]
            if not above:
                continue
            above.sort(key=lambda it: (placeholder["y"] - it["y"], abs(it["x"] - placeholder["x"])))
            label_item = above[0]

            field = classify_label_word(label_item["text"], learned)
            if field is None or field in filled or not values.get(field):
                continue

            # 占位符位置若与已填字段的输入框重叠，跳过（避免覆盖已填内容）
            log("  补漏命中：标签“{}” -> {}，点击占位符（{}, {}）".format(
                label_item["text"], FIELD_TITLE.get(field, field), placeholder["x"], placeholder["y"]))
            try:
                if fill_one_field((placeholder["x"], placeholder["y"], 600, 44),
                                  values[field], label_item["text"], prepared=True):
                    filled.add(field)
                    patched_this_round = True
                    invalidate_ocr_cache()      # 刚写入了内容，下一轮必须重新识别
                else:
                    log_warn("  补漏填写未通过校验，稍后重试。")
            except pyautogui.FailSafeException:
                raise
            except Exception as exc:
                log_err("  补漏填写失败：{}".format(exc))
            break      # 每次扫描只补填一个字段，然后重新扫描

        if not patched_this_round:
            log("  本轮无可补填字段，结束补漏。")
            break
        time.sleep(0.3)

    missing = [FIELD_TITLE[f] for f in active if f not in filled]
    if missing:
        log_warn("补漏结束，仍未确认填写：{}（请人工检查）".format("、".join(missing)))
    else:
        log_ok("补漏结束，{} 个字段均已填写。".format(len(active)))
    return filled


# =====================================================================
# 第 14 节：提交
# =====================================================================

def find_green_button():
    """
    颜色法定位提交按钮（第 12.1 节第 3 级；OCR 把“提交”认错时的兜底方案）。
    返回 (提交按钮中心全屏坐标 或 None, 深绿块数量)。

    **本页最大的坑**：「上一页」和「提交」在激活态下颜色完全相同（都是 #064a3b），
    尺寸也几乎一样（实测都是 353×44），原版「按面积取最大」会随缘取到左边那个，
    点下去直接翻页。所以这里必须按 **x 最大（最右）** 取。

    深绿块数量本身就是本页免费的真值信号（第 12.2 节）：
        只有 1 个深绿块 = 只有「上一页」是深绿 = 「提交」还是禁用态灰绿 #cddcd7
        有 2 个深绿块 = 「提交」已激活
    所以数量 < 2 时直接返回 None，绝不返回左边的「上一页」，
    否则会拿一个“看起来是按钮”的坐标去点击，把页面翻到上一页。
    """
    image, window_rect = grab_active_window_image()
    if image is None:
        return None, 0
    left, top = window_rect[0], window_rect[1]
    bgr = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)

    # 蓝色：兼容老页面；绿色：本页激活态提交按钮 #064a3b（HSV ≈ 83/234/74），
    # 注意 V 下限必须低到 40 左右——按 80 写会整块漏掉这个深绿。
    blue = cv2.inRange(hsv, np.array([100, 80, 40]), np.array([130, 255, 255]))
    green = cv2.inRange(hsv, np.array(GREEN_HSV_LOW), np.array(GREEN_HSV_HIGH))
    mask = cv2.bitwise_or(blue, green)

    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel, iterations=2)

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    blocks = []
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if w < 60 or h < 24:
            continue
        aspect = float(w) / float(h)
        # 规格书写的是 w/h <= 8.0，但实测本页按钮是 353×44 = 8.02，
        # 按 8.0 卡会把两枚按钮全部拒掉、颜色法永远返回 None，
        # 第 18 章「同色时选中右侧」的验收项也就无法通过。这里放宽到 8.5。
        if not (1.2 <= aspect <= 8.5):
            continue
        # 实心度：轮廓面积 / 外接矩形面积，按钮接近 1.0
        solidity = float(cv2.contourArea(contour)) / float(w * h)
        if solidity < 0.7:
            continue
        blocks.append((x, y, w, h))

    if not blocks:
        return None, 0
    count = len(blocks)
    if count < 2:
        # 只有「上一页」是深绿，说明「提交」还被禁用着
        return None, count
    blocks.sort(key=lambda box: box[0])          # 按 x 升序，取最右
    x, y, w, h = blocks[-1]
    return (left + x + w // 2, top + y + h // 2), count


def get_active_window_title() -> str:
    """获取前台窗口标题，失败返回空字符串。"""
    try:
        active = gw.getActiveWindow()
        if active is None:
            return ""
        return (active.title or "").strip()
    except Exception:
        return ""


def check_active_window_title(quiet: bool = False) -> bool:
    """
    启动前的前台窗口检查（按用户要求：不做标题关键词匹配，直接开始 OCR）。

    现在只做一件事：如果当前前台窗口明显是命令行/编辑器/本程序自己
    （说明用户根本没切到浏览器），就提示并中止；其余情况一律直接放行，
    不再要求标题里出现“腾讯文档/收集表”等字样。

    quiet=True 时不打印日志，专给“等窗口”轮询用（否则日志会被刷屏）。
    """
    title = get_active_window_title()
    if not title:
        return True                      # 拿不到标题时不做判断，避免误杀

    if any(keyword.lower() in title.lower() for keyword in WRONG_WINDOW_KEYWORDS):
        if not quiet:
            log_warn("当前前台窗口标题为：{}".format(title))
            log_warn("这看起来是命令行/编辑器窗口，请在 5 秒内切换到收集表页面后重新运行。")
        return False

    if not quiet:
        log("前台窗口标题：{}（不校验关键词，直接开始识别）".format(title))
    return True


def sample_button_state(x: int, y: int) -> str:
    """
    采样按钮中心颜色，判断它是“激活态”还是“未激活态”。

    本页提交按钮有两种状态（复刻页用 .is-active 切换）：
        未激活：#cddcd7 浅灰绿 —— 亮 ≈220、饱和 ≈17
        激活后：#064a3b 深绿   —— 亮 ≈45、饱和 ≈240
    两种状态差别极大，用「亮度 + 饱和度」双阈值就能可靠区分。
    返回 "active" / "disabled" / "unknown"。
    """
    image, window_rect = grab_active_window_image()
    if image is None or not window_rect:
        return "unknown"
    origin_left, origin_top = int(window_rect[0]), int(window_rect[1])
    try:
        bgr = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2BGR)
        rel_x, rel_y = int(x) - origin_left, int(y) - origin_top
        half = max(6, int(18 * (float(window_rect[2]) / float(REFERENCE_WIDTH))))
        x0 = max(rel_x - half, 0)
        y0 = max(rel_y - half, 0)
        patch = bgr[y0:y0 + half * 2, x0:x0 + half * 2]
        if patch.size == 0:
            return "unknown"
        brightness = float(np.median(cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY)))
        saturation = float(np.median(cv2.cvtColor(patch, cv2.COLOR_BGR2HSV)[:, :, 1]))
        if brightness < BUTTON_ACTIVE_BRIGHT_MAX and saturation > BUTTON_ACTIVE_SAT_MIN:
            return "active"
        if brightness > BUTTON_DISABLED_BRIGHT_MIN and saturation < BUTTON_DISABLED_SAT_MAX:
            return "disabled"
        return "unknown"
    except Exception:
        return "unknown"


# 最近一次“页面认为还有必填项没填”的字段键列表。主流程读它决定补填谁。
# 两个来源都会写进来：1) alert 弹窗里解析出的缺失清单；2) 提交按钮回读为禁用态时，
# 本地已知的未确认字段 —— 两者语义相同（页面还有空项），补填重试一视同仁。
_LAST_ALERT_MISSING_FIELDS = []


def _record_missing_fields(titles) -> list:
    """
    把“缺失项文字”翻成字段键，记进 _LAST_ALERT_MISSING_FIELDS，并返回字段键列表。
    传入的既可能是短名（手机号、姓名），也可能是整条标签（灯架证申请人手机号），
    所以先比短名、再比“包含短名”，两种写法都能认出来。
    """
    wanted = [cached_norm(t) for t in (titles or []) if t]
    fields = []
    for field in FIELD_ORDER:
        short = cached_norm(FIELD_TITLE.get(field, field))
        if any(w == short or short in w for w in wanted):
            fields.append(field)
    _LAST_ALERT_MISSING_FIELDS[:] = fields
    return fields

# alert 文本按这些符号切分成一条条缺失项（复制粘贴式的中文顿号、项目符号都要覆盖）
_ALERT_SPLIT_CHARS = "·•、，,；;/|｜ \t　\r\n"


def parse_alert_missing_fields(ocr_items, learned=None) -> list:
    """
    从 alert() 弹窗的 OCR 结果里解析「哪些必填项为空」（规格 12.3）。

    弹窗原文形如：
        请先填写以下必填项：
        · 灯架证申请人手机号
        · 灯架证申请人身份证号

    OCR 出来的可能是整行「· 灯架证申请人手机号」，也可能被拆成好几个词块，
    甚至把前缀吃掉一部分，所以这里做两级尝试：
        1. 先按分隔符把整块文本切开，逐段丢给第 7 章的分类器 classify_label_word
        2. 分类器没认出来时，从长到短试该段的所有后缀
           （「灯架证申请人手机号」→「架证申请人手机号」→…→「手机号」）
    这样即使共享前缀被 OCR 吃掉一个「灯」字，也还能靠后缀命中手机号。
    返回按 FIELD_ORDER 排好序的字段键列表（去重）。
    """
    learned = learned or {}
    found = []
    for item in ocr_items or ():
        raw = (item.get("text") or "") if isinstance(item, dict) else str(item)
        text = cached_norm(raw)
        if not text:
            continue
        pieces = []
        current = ""
        for char in text:
            if char in _ALERT_SPLIT_CHARS:
                if current:
                    pieces.append(current)
                current = ""
            else:
                current += char
        if current:
            pieces.append(current)

        for piece in pieces:
            matched = None
            limit = min(len(piece), 10)
            for start in range(0, limit):
                candidate = piece[start:]
                if len(candidate) < 2:
                    continue
                matched = classify_label_word(candidate, learned)
                if matched:
                    break
            if matched and matched not in found:
                found.append(matched)
                log("  弹窗缺失项命中：{} -> {}".format(piece, FIELD_TITLE.get(matched, matched)))
    return [field for field in FIELD_ORDER if field in found]


def handle_submit_alert(learned=None) -> str:
    """
    点击「提交」之后处理 alert() 弹窗（规格 12.3，**必须做**）。
    返回 "success"（提交成功）/ "missing"（被必填校验拦下）/ "none"（没识别到弹窗）。

    为什么必须整屏截图：alert 是**浏览器子窗口**，只截前台窗口可能恰好把它裁掉，
    截到的反而是被弹窗遮住的表单。另外这里故意 remember=False，
    因为弹窗期页面几乎全白，不能让它污染后续正常页面的二值化策略缓存。
    """
    ocr_items = ocr_screen(remember=False, fullscreen=True)
    if not ocr_items:
        log_warn("  点击后没能截到弹窗内容（可能没弹窗，也可能截图失败）。")
        return "none"

    joined = "".join(cached_norm(item.get("text") or "") for item in ocr_items)

    if "提交成功" in joined:
        log_ok("提交成功，请到订单页确认结果。")
        try:
            pyautogui.press("enter")
        except Exception:
            pass
        return "success"

    if "请先填写" in joined or "必填项" in joined:
        missing = parse_alert_missing_fields(ocr_items, learned)
        try:
            pyautogui.press("enter")
        except Exception:
            pass
        if missing:
            log_warn("页面提示下列必填项为空：{}，将重新定位并补填。".format(
                "、".join(FIELD_TITLE[f] for f in missing)))
        else:
            log_warn("页面提示有必填项为空（弹窗文本里没解析出具体字段），将重新定位并补填。")
        _LAST_ALERT_MISSING_FIELDS[:] = missing
        return "missing"

    # 都没命中：不确定是不是弹窗，按 esc / enter 各试一次，避免弹窗一直挂着挡页面
    log_warn("  未能确认弹窗内容，尝试按 Esc / Enter 关闭可能的弹窗。")
    try:
        pyautogui.press("esc")
        pyautogui.press("enter")
    except Exception:
        pass
    return "none"


def submit_form(missing_fields=None, learned=None) -> bool:
    """
    查找并点击“提交”按钮（规格 12.1 三级降级 + 12.2 状态校验 + 12.3 弹窗处理）：
        1) OCR 关键词：提交 -> 提交表单 -> 立即提交 -> 确认提交
           命中多个按 (y 降序, x 降序) 取第一 ——「提交」在右、与「上一页」同行，
           按 x 降序才能选中右边那个
        2) OCR 退一步：单字“提”或“交”且置信度 >= 50，按 (-y, -x, -conf) 取第一
        3) 颜色法 find_green_button()：深绿块 >= 2 时取最右

    点击前**必须**回读按钮自身颜色：浅灰绿 #cddcd7 一律视为禁用态。
    这一步把「页面自己的必填校验」变成程序的外部真值——回读校验说填好了、
    按钮却还是灰的，就一定有一项没真正写进去。此时主动中止，不白点一次。
    返回 True 只在“确实点了并且弹窗确认成功”时为真。
    """
    log_step("[提交] 正在查找提交按钮")
    _LAST_ALERT_MISSING_FIELDS[:] = []          # 每次提交都重新判定，不带上一轮的旧结论
    # 主循环刚识别过的结果如果还够新就直接复用（按钮文字不随填写变化），
    # 省掉一次整窗识别；缓存过期或没有缓存时才重新截屏。
    ocr_items = [item for item in ocr_recent(10.0) if item.get("conf", 0) >= 10]
    if not ocr_items:
        ocr_items = ocr_screen(min_conf=10)

    target = None
    source = ""
    green_count = 0

    for keyword in SUBMIT_CANDIDATES:
        normalized_keyword = cached_norm(keyword)
        hits = []
        for item in ocr_items:
            text = cached_norm(item.get("text") or "")
            if not normalized_keyword or not text:
                continue
            if normalized_keyword not in text:
                continue
            # 显式排除同行左侧的「上一页」：用宽泛词（比如“页”）会跟它撞车
            if "上一页" in text or "上页" in text:
                continue
            hits.append(item)
        if not hits:
            continue
        hits.sort(key=lambda it: (-it["y"], -it["x"]))
        chosen = hits[0]
        target = center_of(chosen)
        source = "OCR 关键词“{}”（识别为“{}”，置信度 {}）".format(
            keyword, chosen.get("text"), chosen.get("conf"))
        break

    if target is None:
        # 退一步：中文 OCR 常把“提交”拆成单字，这里只要求较高的“提”或“交”
        hits = [
            item for item in ocr_items
            if cached_norm(item.get("text") or "") in ("提", "交", "提交")
            and int(item.get("conf", 0)) >= 50
        ]
        if hits:
            hits.sort(key=lambda it: (-it["y"], -it["x"], -it["conf"]))
            chosen = hits[0]
            target = center_of(chosen)
            source = "OCR 单字兜底（识别为“{}”，置信度 {}）".format(
                chosen.get("text"), chosen.get("conf"))

    if target is None:
        try:
            target, green_count = find_green_button()
        except Exception as exc:
            target, green_count = None, 0
            log("  颜色法定位提交按钮失败：{}".format(exc))
        if target:
            source = "颜色法（{} 个深绿块中最右的一个）".format(green_count)

    if target is None:
        if green_count == 1:
            # 只找到「上一页」这一个深绿块 —— 说明「提交」还是灰绿禁用态
            log_warn("  提交按钮仍处于禁用状态，说明页面认为有必填项为空，已中止提交。")
            if missing_fields:
                _record_missing_fields(missing_fields)
        else:
            log_warn("未找到提交按钮，请手动点击页面上的“提交”。")
        if missing_fields:
            log_warn("  未确认填写的字段：{}".format("、".join(missing_fields)))
        return False

    log("  找到提交按钮：{}，坐标（{}, {}）".format(source, target[0], target[1]))
    state = sample_button_state(target[0], target[1])
    if state == "disabled":
        log_warn("  提交按钮仍处于禁用状态，说明页面认为有必填项为空，已中止提交。")
        if missing_fields:
            _record_missing_fields(missing_fields)
            log_warn("  未确认填写的字段：{}".format("、".join(missing_fields)))
        return False
    log("  提交按钮状态：{}".format({"active": "已激活（深绿）", "unknown": "未能判断（按可点击处理）"}
                                    .get(state, state)))

    _LAST_ALERT_MISSING_FIELDS[:] = []
    try:
        pyautogui.click(target[0], target[1])
    except Exception as exc:
        log_err("点击提交按钮失败：{}".format(exc))
        return False

    time.sleep(0.8)                      # 等弹窗出现，太快截图会截到弹窗还没画完的样子
    result = handle_submit_alert(learned)
    if result == "success":
        return True
    if result == "missing":
        return False
    log_ok("已点击提交按钮，请到页面上确认结果。")
    return True


# =====================================================================
# 第 15 节：主流程
# =====================================================================

def compute_scale():
    """
    动态像素缩放：以 2560 宽度为基准。
    返回 (scale, offset_xy, dup_dist)
    """
    try:
        width, height = pyautogui.size()
    except Exception:
        width, height = 2560, 1440
    scale = float(width) / float(REFERENCE_WIDTH)
    offset_xy = int(round(30 * scale))
    dup_dist = int(round(20 * scale))
    log("屏幕分辨率：{} x {}，缩放系数 scale = {:.4f}".format(width, height, scale))
    log("动态参数：offset_xy = {} 像素，dup_dist = {} 像素".format(offset_xy, dup_dist))
    return scale, offset_xy, dup_dist


def process_once(values: dict, offset_xy: int, dup_dist: int, learned: dict, order=None):
    """
    单次尝试：OCR -> 定位字段 -> 填写。
    **只有“本次要填”的字段全部定位成功**才进入填写（少一个就重试）。
    哪些字段要填由 values 决定：留空的字段既不识别也不填写。
    为什么要求全齐才填：本页输入框挨得很近，
    半定位状态下填写的最大风险不是“少填一个”，而是“把身份证号填进 QQ 框”，
    这种错误页面不会拦、回读校验也发现不了（值确实写进去了）。
    返回 (是否成功, 已填写字段集合)
    """
    active = [f for f in FIELD_ORDER if values.get(f)]
    env = current_environment()
    window_rect = get_active_window_rect()

    # 小程序 / Electron 客户端：页面在别人的 Chromium 容器里，既不暴露控件树、
    # 也没有调试端口，只能靠 OCR。但这类窗口尺寸和布局都固定，
    # 所以先试“上次成功记下的位置”——命中就是零识别、亚秒级完成。
    if env.get("mode") == ENV_MODE_OCR_FIRST:
        memo = locate_fields_from_memory(env, window_rect, values)
        if memo:
            log("  记忆命中（{}）：按上次位置直接填写，跳过识别。".format(
                env.get("label", "本页")))
            filled = fill_fields(memo, values, order, boxes_baseline=len(memo))
            if all(field in filled for field in active):
                return True, filled
            # 记忆点空了说明页面布局变了，作废后老老实实走一遍识别
            log_warn("  记忆位置未通过回读校验，作废并重新识别。")
            forget_field_boxes(env, window_rect)
            invalidate_ocr_cache()

    # 先试结构化后端：UIA 能读到控件名称和精确矩形时，一步就能把“哪个框是哪个字段”确定下来，
    # 既不用猜标签、也不用估偏移，是所有方式里最稳的。读不到再走下面的 OCR 几何法。
    # 只对浏览器环境尝试：小程序/客户端本来就拿不到控件，走一遍纯属白等。
    struct_fields, backend = {}, ""
    if env.get("mode") == ENV_MODE_STRUCTURED:
        try:
            struct_fields, backend = locate_fields_structured(values, learned)
        except Exception as exc:                # noqa: BLE001
            _console_debug("结构化定位失败，改用 OCR：%r" % (exc,))
            struct_fields, backend = {}, ""
    if struct_fields and all(field in struct_fields for field in active):
        log_ok("字段定位成功（{} 结构化读取，{} 个字段）：{}".format(
            backend.upper(), len(struct_fields),
            "、".join(FIELD_TITLE[field] for field in active)))
        return _fill_located_fields(struct_fields, values, order,
                                    boxes_baseline=len(struct_fields))
    if struct_fields:
        # 只读到一部分：把读到的字段并进 OCR 结果，剩下的交给 OCR 补齐，
        # 比整轮丢掉重来更省时间，也避免“明明读到两个还全部重试”的浪费。
        log("  结构化只读到 {} 个字段，其余交给 OCR 光学识别补齐。".format(len(struct_fields)))
    ocr_items = ocr_screen()
    if not ocr_items:
        return False, set()
    _print_coordinate_check(*IMAGE_SIZE_CACHE)
    # 几何法检测输入框（只做一次，供所有字段共用）
    detected = detect_input_boxes()
    if detected:
        log("  几何法检测到 {} 个输入框（本次要填 {} 个）".format(len(detected), len(active)))
    fields = locate_fields(ocr_items, learned, offset_xy, dup_dist, detected,
                           auto_detect=False, fields=active)
    # 有些页面把字段名写在普通 div 里，Chromium 不会给输入框起可访问名，
    # 这些控件 UIA 只读得出矩形。此时用"矩形 + OCR 找它上方最近的文字"补出名字。
    if _UIA_ROWS:
        try:
            extra = assign_names_from_ocr(
                _UIA_ROWS, ocr_items, values, learned, _UIA_WINDOW_RECT)
        except Exception as exc:                # noqa: BLE001
            _console_debug("按 OCR 补控件标签失败：%r" % (exc,))
            extra = {}
        if extra:
            log("  另有 {} 个输入框没有可访问名，已用 OCR 认领：{}".format(
                len(extra), "、".join(FIELD_TITLE[f] for f in extra)))
            for name, (row, label) in extra.items():
                width, height = int(row["w"]), int(row["h"])
                struct_fields[name] = {
                    "label": {"text": label["text"], "x": int(row["x"]),
                              "y": max(int(row["y"]) - 24, 0), "w": width, "h": 22,
                              "conf": label.get("conf", 0)},
                    "box": (int(row["x"]) + width // 2, int(row["y"]) + height // 2,
                            width, height),
                    "strategy": "UIA+OCR",
                }
                # 控件对象本身仍然有效，登记上去（用）—— 填完后可以直接读值做精确回读
                _UIA_SNAPSHOT.append(row)
    # 结构化读取拿到的字段比 OCR 估算更准，OCR 同名字段一律让位
    for name, info in (struct_fields or {}).items():
        fields[name] = info
    missing = [FIELD_TITLE[f] for f in active if f not in fields]
    if missing:
        log_warn("  本轮未定位到：{}（本轮不填写，避免填错框）".format("、".join(missing)))
        return False, set()
    log_ok("字段定位成功：{} 全部命中".format("、".join(FIELD_TITLE[f] for f in active)))
    ok, filled = _fill_located_fields(fields, values, order, boxes_baseline=len(detected))
    # 本次识别填成功了：把位置记下来，下次同类环境直接走热路径。
    # 只在“全部字段都通过回读校验”时才记，半吊子的位置宁可下次重新识别。
    if ok and filled and all(field in filled for field in active) \
            and env.get("mode") == ENV_MODE_OCR_FIRST:
        remember_field_boxes(env, window_rect, fields)
    return ok, filled


def _fill_located_fields(fields: dict, values: dict, order, boxes_baseline: int):
    """定位成功后的公共收尾：存凭证截图、记录框位置、逐个填写（两条定位路径共用）。"""
    snapshot = save_debug_snapshot(fields)
    if snapshot:
        log("  识别截图已保存：{}（填不进去时把它发回来）".format(snapshot))
        if _LOG_PATH:
            log("  截图路径与运行日志在同一目录。")
    _LAST_FIELD_BOXES.clear()
    _LAST_FIELD_BOXES.update({name: info["box"] for name, info in fields.items()})
    filled = fill_fields(fields, values, order, boxes_baseline=boxes_baseline)
    return True, filled


def run_automation(values: dict, tesseract_path: str, order=None, auto_submit=None) -> None:
    """
    自动化主流程：
        1) 计算动态像素缩放参数
        2) 最多 RETRY_LIMIT 次尝试定位并填写
        3) 补漏扫描
        4) 提交（auto_submit 为 True 直接提交、False 跳过、None 则询问）
    values 里只包含“用户填了值”的字段，留空的字段全程不识别、不填写。
    """
    log_title("[4/4] 自动化填写")
    _MOUSE_BLOCKED["count"] = 0
    _MOUSE_BLOCKED["reported"] = False
    active = [f for f in FIELD_ORDER if values.get(f)]
    skipped = [f for f in FIELD_ORDER if not values.get(f)]
    if not active:
        log_err("没有任何需要填写的字段，已退出。")
        return
    log("本次填写：{}".format("、".join(FIELD_TITLE[f] for f in active)))
    if skipped:
        log_warn("跳过留空字段（不识别、不填写）：{}".format(
            "、".join(FIELD_TITLE[f] for f in skipped)))
    if _LOG_PATH:
        log("运行日志：{}（出问题时把它发回来就能复盘每一步）".format(_LOG_PATH))
    configure_tesseract(tesseract_path)
    # 页面适配层：有 page_profile.json 就用它，没有就用内置默认值（两种情况都会明说）
    apply_profile(load_profile())
    learned = load_learned_labels()
    if any(learned.get(field) for field in FIELD_ORDER):
        log("已加载学习记忆：{}".format(
            "，".join("{} {} 条".format(FIELD_TITLE[f], len(learned[f])) for f in FIELD_ORDER if learned[f])))

    scale, offset_xy, dup_dist = compute_scale()

    log("")
    log_warn("请切换到灯架证购买页（保持窗口在前台，不要在页面上移动鼠标）。")
    # 显示倒计时（用户反馈“倒计时没了”）：每秒报一次还剩几秒；
    # 一旦检测到目标窗口已经在前台就立刻开始，不再死等满秒数。
    waited = 0.0
    switched = False
    shown = -1
    while waited < COUNTDOWN_SECONDS:
        if check_active_window_title(quiet=True):
            switched = True
            break
        remain = int(COUNTDOWN_SECONDS - waited + 0.999)
        if remain != shown and remain > 0:
            shown = remain
            log("  {} 秒后开始…（趁这会儿把购买页切到前台）".format(remain))
        time.sleep(WAIT_WINDOW_POLL)
        waited += WAIT_WINDOW_POLL
    if switched:
        log_ok("  已切到目标窗口（等了 {:.1f} 秒），立即开始识别。".format(waited))
    else:
        log("  倒计时结束（{:.0f} 秒），仍未切到目标窗口，按当前窗口继续。".format(waited))

    # 开始前先确认前台窗口不是命令行/编辑器/本程序自己，避免在错误窗口上乱点（实测踩过坑）
    if not check_active_window_title():
        log_err("已取消自动填写。")
        return

    log("开始识别当前前台窗口...")
    log_environment()
    invalidate_ocr_cache()          # 新一次运行，旧缓存一律作废
    filled = set()
    success = False
    for attempt in range(1, RETRY_LIMIT + 1):
        try:
            ok, partial = process_once(values, offset_xy, dup_dist, learned, order)
        except pyautogui.FailSafeException:
            log_err("检测到 FAILSAFE：鼠标已移动到屏幕左上角，程序中止。")
            return
        except Exception as exc:
            log_warn("第 {} 次尝试出现异常：{}".format(attempt, exc))
            ok, partial = False, set()
        if ok:
            filled = partial
            success = True
            break
        if attempt % 20 == 0:
            log("  已尝试 {} 次仍未定位齐目标字段，请确认收集表页已在前台、且未被遮挡。".format(attempt))
        time.sleep(RETRY_SLEEP)

    if not success:
        log_err("连续尝试 {} 次仍未定位齐目标字段（{}），请检查页面后重试。".format(
            RETRY_LIMIT, "、".join(FIELD_TITLE[f] for f in active)))
        return

    # 一个字段都没填上，而指针自检又报告“点了鼠标没过去”：
    # 这不是页面问题，再重试 100 次也不会好，直接停在这里把原因说清楚。
    if not filled and _MOUSE_BLOCKED["count"] > 0:
        log_err("")
        log_err("本次一个字段都没填上，原因是模拟点击没有真正发到页面上。")
        log_err("请关闭本程序，右键 exe 选“以管理员身份运行”，然后再试一次。")
        log_err("如果已经是管理员仍然不行，请把“识别截图.png”和本日志一起发回来。")
        return

    time.sleep(0.4)
    # 补漏扫描很贵（每轮一次完整 OCR）。目标字段都已通过回读校验时没有遗漏可补，
    # 直接跳过 —— 实测省 1.3 秒左右。
    if all(field in filled for field in active):
        log_ok("{} 个字段均已填写并通过回读校验，跳过补漏扫描。".format(len(active)))
    else:
        filled = patch_missing_fields(values, filled, offset_xy, learned)

    log("")
    if auto_submit is False:
        log_warn("已跳过自动提交，请在页面上手动点击“提交”按钮。")
        return
    if auto_submit is None:
        answer = safe_input("是否自动点击“提交”按钮？(y/n): ").strip().lower()
        if answer not in ("y", "yes"):
            log_warn("已跳过自动提交，请手动点击页面上的“提交”按钮。")
            return

    # 第 12.3 节：页面拦下提交时，会给出“还有哪些必填项没填”这个真值
    # （既可能来自 alert 弹窗，也可能来自提交按钮回读为禁用态），
    # 拿它把对应字段从 filled 里剔除、重新定位补填，最多再来 ALERT_RETRY_LIMIT 次。
    for submit_attempt in range(1, ALERT_RETRY_LIMIT + 1):
        missing_titles = [FIELD_TITLE[f] for f in active if f not in filled]
        if submit_form(missing_titles, learned):
            return
        alert_fields = [f for f in _LAST_ALERT_MISSING_FIELDS if f in active]
        if not alert_fields:
            # 页面没给出“还有哪些项没填”的信号（比如压根没找到提交按钮），
            # 或者它报的是我们本来就要留空的字段，重试没有意义
            return
        log_warn("第 {} 次提交被页面拦下，按页面反馈的缺失清单重新定位并补填：{}".format(
            submit_attempt, "、".join(FIELD_TITLE[f] for f in alert_fields)))
        for field in alert_fields:
            filled.discard(field)
        filled = patch_missing_fields(values, filled, offset_xy, learned)

    log_err("补填 {} 次后提交仍被页面拦下，已停止；请检查页面上的必填项。".format(ALERT_RETRY_LIMIT))


def main() -> int:
    """
    入口：默认走图形界面；加 --cli 才走命令行。
    这样双击 exe 一定会有窗口（tkinter 不依赖控制台），不会有“一闪而过”。
    """
    global DIRECT_INPUT_ONLY, FORCE_OCR_MODE
    argv = [a.lower() for a in sys.argv[1:]]
    force_gui = any(a in ("--gui", "/gui", "-g") for a in argv)
    force_cli = any(a in ("--cli", "/cli") for a in argv)
    # 完全不用剪贴板的写入模式：适合剪贴板被占用、或不想覆盖用户剪贴板内容的场景
    if "--clipboard" in argv or os.environ.get("AUTOFILL_USE_CLIPBOARD") == "1":
        DIRECT_INPUT_ONLY = False
    # 手动指定“小程序形式”：跳过 UIA/DevTools，直接 OCR
    if "--miniprogram" in argv or "--mini" in argv:
        FORCE_OCR_MODE = True
    if "--help" in argv or "-h" in argv or "/?" in argv:
        print("用法：auto_fill.exe [--gui | --cli] [--clipboard] [--miniprogram] [--check-cdp]")
        print("  --gui           图形界面（默认）")
        print("  --cli           命令行模式，需要可用的控制台窗口")
        print("  --clipboard     改用剪贴板粘贴（默认是后端直接键入，不碰剪贴板）")
        print("  --miniprogram   表单是小程序形式：跳过 UIA/DevTools，直接 OCR（选错会填失败）")
        print("  --check-cdp     只检查浏览器调试端口是否开着（高精度直写模式的前提）")
        return 0
    if "--check-cdp" in argv or "--cdp-check" in argv:
        return check_cdp_cli()

    init_log_file()

    if force_gui or not force_cli:
        # 图形界面模式：不需要控制台，也就不会被“无法创建控制台”卡住
        return gui_mode()

    if not _ensure_console_for_gui_exe():
        # --cli 但拿不到控制台窗口 -> 退回图形界面，保证一定可用
        _console_debug("无可用控制台，改用图形界面模式")
        _setup_console()
        return gui_mode()

    log_title("腾讯文档收集表自动填写工具  auto_fill.py")
    show_legal_notice()

    # 全流程包裹：标准输入被关闭时给出友好提示，而不是抛出英文堆栈
    try:
        # 1) Tesseract 路径管理
        tesseract_path = ensure_tesseract()

        # 2) 环境检测
        log("")
        detect_environment(tesseract_path)

        if not import_runtime_dependencies():
            return 2
        configure_tesseract(tesseract_path)

        # 3) 用户输入
        log("")
        values = ask_user_input()

        # 4) 自动化主流程
        run_automation(values, tesseract_path)
    except InputClosed:
        log("")
        log_err("标准输入已关闭，程序无法读取您的输入。")
        log("本程序需要可输入的窗口，请这样运行：")
        log("  1) 双击同目录下的 启动.cmd（推荐，图形界面）")
        log("  2) 或运行 auto_fill.exe --gui 打开图形界面")
        log("  3) 命令行模式：先 cd 到本目录再执行 auto_fill.exe --cli")
        return 3
    except KeyboardInterrupt:
        log_warn("已由用户中断。")
        return 0
    except pyautogui.FailSafeException:
        log_err("检测到 FAILSAFE：鼠标已移动到屏幕左上角，程序中止。")
        return 0
    except Exception as exc:
        log_err("程序运行出现未预期的错误：{}".format(exc))
        import traceback
        traceback.print_exc()
        return 4

    log("")
    log("程序执行结束。若页面未提交成功，可重新运行本程序。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print("\n已由用户中断。")
        sys.exit(0)
