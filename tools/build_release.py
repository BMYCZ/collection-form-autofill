# -*- coding: utf-8 -*-
"""生成发布件：启动脚本 + 使用说明 + zip 压缩包"""
import os
import shutil
import zipfile

REL = os.path.join(ROOT, "release")
SRC_ICON = os.path.join(ROOT, "auto_fill.ico")
DESKTOP = os.path.join(os.environ["USERPROFILE"], "Desktop")

# ---------------------------------------------------------------- 启动脚本
LAUNCHER = """@echo off
title 腾讯文档收集表自动填写工具
cd /d "%~dp0"
set "SW=%~1"

if /i "%SW%"=="cli" goto CLI

if not exist "auto_fill_gui.exe" goto NOGUI
echo 正在以图形界面启动...
start "" "auto_fill_gui.exe"
exit /b 0

:NOGUI
if not exist "auto_fill.exe" goto MISSING
echo 未找到图形界面版，改用命令行版启动...
echo.
"auto_fill.exe" --cli
echo.
pause
exit /b 0

:CLI
if not exist "auto_fill.exe" goto MISSING
echo 命令行模式（需要 Tesseract 已安装）
echo.
"auto_fill.exe" --cli
set RC=%ERRORLEVEL%
echo.
if not "%RC%"=="0" echo [提示] 程序退出码 = %RC%
echo 程序已结束，按任意键关闭本窗口...
pause >nul
exit /b 0

:MISSING
echo.
echo   [错误] 当前目录下没有找到 auto_fill.exe / auto_fill_gui.exe
echo   当前目录：%CD%
echo   请把本文件和 exe 放在同一个文件夹里。
echo.
pause
exit /b 1
"""

# ---------------------------------------------------------------- 使用说明
README = """================================================================
腾讯文档收集表自动填写工具  使用说明
作者：沐风BG4LCN        QQ：1796824384
仅供学习交流使用，禁止用于任何商业活动；使用须遵守中华人民共和国法律。
================================================================

【一、两种程序，按需选择】
  auto_fill_gui.exe   图形界面版（推荐）。双击即弹出窗口，不需要控制台，
                      不会出现“窗口一闪而过”的问题。
  启动.cmd            双击 = 打开图形界面版。
  启动.cmd cli        双击不了就开个命令行窗口，用命令行模式运行。
  auto_fill.exe       命令行版。默认也是图形界面，
                      加 --cli 才走命令行：auto_fill.exe --cli

  图形界面模式下：填好 QQ号 / 姓名CN / 手机号 -> 点“开始自动填写” ->
  5 秒倒计时内切到收集表页面 -> 程序自动识别、填写、校验。

【二、运行前必须安装】
  1. Tesseract OCR（OCR 识别引擎，exe 内不含此引擎，必须单独安装）
     下载：https://github.com/UB-Mannheim/tesseract/wiki
     安装时务必展开 Additional language data，勾选 Chinese (Simplified)，
     否则无法识别中文，程序会报“缺少 chi_sim”。
  2. 简体中文语言包 chi_sim
     若安装时忘记勾选：把 chi_sim.traineddata 放到
     C:\\Program Files\\Tesseract-OCR\\tessdata\\ 目录下即可。
  3. 屏幕缩放建议调整为 100%（设置 - 系统 - 显示 - 缩放）。

【三、深色模式 / 浅色模式都支持】
  腾讯文档的深色模式和浅色模式，文字与底色的明暗关系是相反的，
  程序会自动判别当前页面属于哪种模式，并从多组图像处理方案里挑出
  识别效果最好的那一组（已用真实深色模式截图逐项标定验证）。
  你不需要手动设置，深浅色都能正常识别。

【四、界面功能说明】
  - 填写顺序（可调整）：默认 自上而下；用“上移/下移”可改成任意顺序。
    例如某些收集表把手机号放在最上面，就可以把手机号调到第一位。
  - 自动点击“提交”：勾选后填完直接提交；不勾则填完停下来让你确认。
  - 紧急停止：随时点界面上的“紧急停止”，或把鼠标快速甩到屏幕左上角。
  - 运行日志：界面下方实时显示每一步（定位到哪个标签、写了什么值、
    回读校验是否通过），出问题看这里。
  - 界面会跟随系统缩放自动放大（125% / 150% 下都清晰不模糊）。
  - 开始识别前有 3 秒倒计时，用来切换到收集表页面。

【五、吉祥物（DeepSeek娘立绘）】
  界面左上角是四张 DeepSeek娘立绘，每 3 秒轮换一张；
  想看别的形象，用鼠标点一下她就会立刻切换。

  **立绘已经编进 exe 里了**，所以：
    - 不管你把 exe 放在哪、是不是直接从压缩包里双击运行，都能正常显示
    - 不需要额外复制图片文件

  台词会跟着程序状态变化（待机 / 干活中 / 完成 / 出问题），
  其中「CPU 过载」那句取自角色设定里的喜剧点。

  想换成你自己的图，三种方式任选：
    1. 界面上点「导入形象」按钮 -> 选一张图 -> 立刻生效，不用重启。
    2. 在本目录建一个 whale（或 mascot、形象）文件夹放图片，
       会**优先于**内置立绘显示。放多张静态图按 3 秒一张轮播；
       放 GIF 按它自己的帧速播放。
    3. 想恢复内置立绘：把 whale 文件夹里的图删掉即可。

  图片会自动美化：
    - 透明底立绘（PNG）：裁掉透明边后直接融入深色界面
    - 白底图 / 照片 / 截图：裁掉四周空白，做成竖版浅色圆角卡片
    - 拼图（一张图里好几个人物）：自动按行列切分，每个角色单独成卡
    - GIF 动图：逐帧美化后播放

【六、重要：请先解压再运行】
  不要直接在压缩包里双击 exe。Windows 会把文件解到临时目录再运行，
  结果是：程序能跑，但你放在 whale 文件夹里的自定义图会找不到，
  而且导入的形象关掉程序就没了。
  正确做法：右键压缩包 -> 解压到文件夹 -> 进文件夹再双击 启动.cmd。
  （内置立绘不受影响，即使从压缩包里运行也能正常显示。）

【七、会自动处理浏览器下拉提示】
  单击输入框时，浏览器可能弹出“自动填充历史记录”下拉列表
  （每个候选右侧有个 ×，底部有“清空历史记录”）。
  程序会自动识别这种下拉并单击空白处关闭它，不会点错内容。

【八、使用步骤】
  1. 在浏览器里打开腾讯文档收集表页面，先不要动它。
  2. 双击 启动.cmd，在界面里填好三个值。
  3. 点“开始自动填写”，5 秒倒计时内切回收集表页面，
     让浏览器窗口保持在前台，并且不要在页面上移动鼠标。
  4. 程序自动识别、填写、回读校验，界面日志会显示每一步。
  5. 程序只做四件事：截图 OCR、移动鼠标点击、Ctrl+V 粘贴、点击提交。

【九、程序会在本目录生成两个文件】
  tesseract_path.txt  记住你的 Tesseract 安装路径，下次不再询问。
  learned_labels.txt  自动学习到的表单标签。如果发现学了奇怪的词，
                      直接删除本文件即可重置记忆库。

【十、常见问题】
  1. 提示“缺少 chi_sim”
     说明中文语言包没装，见第一节第 2 条。
  2. 提示“未找到提交按钮”
     页面可能被遮挡或者按钮在屏幕外，请手动点击“提交”。
  3. 提示“屏幕缩放为 150%”
     坐标会偏移，建议改成 100% 后重新运行。
  4. 提示“这看起来是命令行/编辑器窗口”
     说明没切到浏览器。程序只拦这一种情况，其余窗口直接开始识别。
  5. 提示“填写校验失败”
     说明粘贴没进输入框，程序已自动改用逐字键入重试；
     若仍失败，页面会有 × 号或报错提示，请人工检查。
  6. 界面里点“开始”没反应
     看运行日志区的第一行报错，通常是 Tesseract 没装或路径不对。
  7. 杀毒软件报警
     PyInstaller 打包的程序容易被误报，添加信任即可；本程序源码完全公开。
  8. 首次启动很慢（3~8 秒）
     单文件 exe 需要先解压自身，属正常现象。
  9. 整体填写速度
     三个字段从开始到填完约 6~10 秒（含 3 秒倒计时）。
     其中回读校验（确认值真的写进去了）占了大头，属于必要开销。
 10. 想换鲸鱼娘形象
     见第五节，放个 gif 或 png 到 whale 文件夹即可。
================================================================
"""


def main():
    # 1) 写启动脚本（GBK 编码，cmd 需要）
    launcher_path = os.path.join(REL, "启动.cmd")
    with open(launcher_path, "w", encoding="gbk", newline="\r\n") as f:
        f.write(LAUNCHER)
    print("已生成启动脚本：%s" % launcher_path)

    # 2) 写使用说明（UTF-8 with BOM，记事本打开不乱码）
    readme_path = os.path.join(REL, "使用说明.txt")
    with open(readme_path, "w", encoding="utf-8-sig", newline="\r\n") as f:
        f.write(README)
    print("已生成使用说明：%s" % readme_path)

    # 3) 复制图标
    icon_dst = os.path.join(REL, "auto_fill.ico")
    if os.path.isfile(SRC_ICON):
        shutil.copy2(SRC_ICON, icon_dst)
        print("已复制图标：%s" % icon_dst)

    # 4) 清理运行期自动生成的文件，保证发布包干净
    for junk in ("learned_labels.txt", "tesseract_path.txt", "_autofill_run.bat"):
        p = os.path.join(REL, junk)
        if os.path.isfile(p):
            os.remove(p)
            print("已清理运行期文件：%s" % junk)

    # 5) 打 zip（要连子目录一起收，否则 whale 里的形象图会漏掉）
    zip_path = os.path.join(ROOT, "腾讯文档自动填写工具.zip")
    names = sorted(os.listdir(REL))
    packed = []
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for name in names:
            full = os.path.join(REL, name)
            if os.path.isfile(full):
                zf.write(full, arcname="腾讯文档自动填写工具/" + name)
                packed.append(name)
            elif os.path.isdir(full):
                for root, _dirs, files in os.walk(full):
                    for fn in sorted(files):
                        fp = os.path.join(root, fn)
                        rel = os.path.relpath(fp, REL).replace("\\", "/")
                        zf.write(fp, arcname="腾讯文档自动填写工具/" + rel)
                        packed.append(rel)
    print("已打包：%s （%.2f MB）" % (zip_path, os.path.getsize(zip_path) / 1024 / 1024))
    print("包内文件：%s" % ", ".join(packed))

    # 6) 在桌面创建启动脚本副本，方便双击
    desk_launcher = os.path.join(DESKTOP, "腾讯文档自动填写.cmd")
    try:
        content = LAUNCHER.replace('cd /d "%~dp0"', 'cd /d "%s"' % REL)
        with open(desk_launcher, "w", encoding="gbk", newline="\r\n") as f:
            f.write(content)
        print("已在桌面创建启动脚本：%s" % desk_launcher)
    except Exception as exc:
        print("创建桌面启动脚本失败（可忽略）：%s" % exc)


if __name__ == "__main__":
    main()
