# 打包说明

两种打包方式，**推荐目录版**。

## 前置条件

```powershell
pip install -r requirements.txt
```

本机需要 Python 3.10+，打包机的位数（32/64）决定产物位数，一般用 64 位。

## 方式 A：目录版（推荐）

```powershell
pyinstaller auto_fill.spec --noconfirm
```

- 产物：`dist\自动填表\自动填表.exe` + 同目录的 `_internal\`
- 分发：**整个 `自动填表` 文件夹压缩成一个 zip**，不能只拷 exe
- 体积：约 200 MB（压缩后约 77 MB）
- 启动：0.5 秒左右，不依赖临时目录

`auto_fill.spec` 里已经写好：

| 配置 | 作用 |
|---|---|
| `--windowed`（`console=False`） | 隐藏控制台窗口 |
| `datas=[('assets','assets')]` | 把界面立绘一起打进去 |
| `hiddenimports` + `collect_submodules('pygetwindow')` | 防止 pyautogui/pygetwindow 的平台分支被裁掉 |
| `excludes` | 排除 pandas / matplotlib / IPython 等用不到的间接依赖 |
| `upx=False` | 不压缩，避免杀软误报 |
| `icon=['auto_fill.ico']` | 程序图标 |

改名字只改 spec 里的 `APP_NAME`。

## 方式 B：单文件版

```powershell
pyinstaller --noconfirm --clean --onefile --windowed `
  --name "腾讯文档自动填写工具" `
  --icon "auto_fill.ico" `
  --add-data "assets;assets" `
  --exclude-module pandas --exclude-module matplotlib `
  --hidden-import "PIL._tkinter_finder" `
  auto_fill.py
```

- 产物：`dist\腾讯文档自动填写工具.exe`，约 77 MB，单文件即可分发
- 启动：每次先把内容解压到 `%TEMP%`，冷启动慢，且**临时目录写入受限时会直接启动失败**

## 排错

| 现象 | 原因 | 处理 |
|---|---|---|
| 双击闪退、只有一句 `Failed to execute script` | onefile 解压失败 | 换目录版；或 `pyinstaller ... --console` 重打一版看完整报错 |
| `[PYI-xxxx:ERROR] Could not create temporary directory!` | 临时目录不可写 | 换目录版，或给 `%TEMP%` 放行 |
| 界面没有立绘 | `assets` 没打进去 | 确认 `--add-data "assets;assets"`，路径分隔符在 Windows 上是分号 |
| 启动报 `No module named 'pygetwindow._pygetwindow_win'` | 平台分支被裁 | 加 `--collect-submodules pygetwindow` |
| 杀软报毒 | PyInstaller 引导程序特征 | 关闭 UPX、提交误报、或直接给源码 |
| 打开后扫描不到界面文字 | 目标机没装 Tesseract | 装 Tesseract 并勾选 `Chinese Simplified` |
| 日志说“定位成功”，但鼠标没动、一个框都没填上 | 进程处于低完整性级别（沙箱、受限账户、部分安全软件），Windows 会静默丢弃它发出的鼠标键盘事件 | 换普通账户运行；或右键 exe 选“以管理员身份运行”。同一份源码用 `python auto_fill.py` 能填、打包后的 exe 不能填，基本都是这一条 |

## 发布压缩包

打包完成后：

```powershell
Compress-Archive -Path "dist\自动填表" -DestinationPath "自动填表_v1.0.0_win64.zip" -Force
```

仓库另有 [`tools/build_release.py`](../tools/build_release.py) 可一并生成说明文件。

## 目标机器需要什么

| 项目 | 是否必须 | 说明 |
|---|---|---|
| Windows 10 / 11 | 必须 | 程序依赖 Win32 截图与窗口 API |
| Tesseract OCR | 必须 | 默认找 `C:\Program Files\Tesseract-OCR\tesseract.exe`，也可首次运行时手动指定 |
| `chi_sim` 语言包 | 必须 | Tesseract 安装时勾选 `Chinese Simplified` |
| Python | **不需要** | exe 已自带运行时 |
| .NET / VC++ 运行库 | 一般不需要 | 现代 Windows 自带 |

exe **不包含** Tesseract，因为语言包体积大且需要独立更新。