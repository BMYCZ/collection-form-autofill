# 收集表自动填写工具

自动识别在线**收集表 / 问卷**页面里的输入项，把 QQ 号、姓名/CN、手机号、身份证号等固定信息一次填好。面向 Windows 10/11，既可以用界面跑，也可以用命令行跑。

> 作者：Mufeng_BG4LCN ｜ 微信：BG4LCN ｜ QQ：1796824384 ｜ 邮箱：hanyijiabmycz@outlook.com ｜ Telegram：BG4CLN
> 写这个小工具是为了练习 Windows 自动化（窗口识别、OCR、UI Automation、输入注入），顺带解决一个日常填表的麻烦。
> 仅供学习交流，禁止商业用途；使用须遵守中华人民共和国法律法规。

---

## 目录

- [它能做什么](#它能做什么)
- [工作原理一览](#工作原理一览)
- [五分钟装好（小白路线）](#五分钟装好小白路线)
- [懒得动手？把这段话发给 DeepSeek](#懒得动手把这段话发给-deepseek)
- [手动安装依赖](#手动安装依赖)
- [配置详解](#配置详解)
  - [Tesseract OCR 与中文语言包](#tesseract-ocr-与中文语言包)
  - [浏览器调试端口（后端输入 / DevTools 直写）](#浏览器调试端口后端输入--devtools-直写)
  - [settings.json 与记忆文件](#settingsjson-与记忆文件)
  - [显示、权限与杀软](#显示权限与杀软)
- [快速开始](#快速开始)
- [运行环境识别](#运行环境识别)
- [输入框定位原理](#输入框定位原理)
- [写入方式：不碰鼠标与剪贴板](#写入方式不碰鼠标与剪贴板)
- [命令行参数](#命令行参数)
- [运行日志怎么看](#运行日志怎么看)
- [常见问题](#常见问题)
- [已知限制](#已知限制)
- [目录结构](#目录结构)
- [开发与测试](#开发与测试)
- [作者与联系方式](#作者与联系方式)
- [免责声明](#免责声明)
- [侵权处理](#侵权处理)
- [许可](#许可)

---

## 它能做什么

- **一次填完**：QQ 号、姓名/CN、手机号（必填三项）+ 身份证号/真实姓名（有就填）。
- **认得出页面**：自动判断当前窗口是普通浏览器、小程序里打开的网页，还是原生应用窗口。
- **会学**：模糊匹配到的标签会记进 `learned_labels.txt`，下次直接当精确标签用。
- **会补漏**：填完先回读校验，缺哪项补哪项，最多补 3 轮。
- **不打扰**：全程不点鼠标、不碰剪贴板（默认模式），窗口不会跳来跳去。
- **有界面**：浅色卡片界面，运行日志按结果上色，出错一眼能看见。

## 工作原理一览

![工作流程原理图](docs/workflow.png)

一句话概括：先看清目标窗口是什么，再用三套手段逐级定位到输入框，把文字直接送进系统输入队列，写完回读确认，缺的补上，最后点提交。

### 全流程演示

**浏览器网页场景**：DevTools 直写，全程不移动鼠标、不碰剪贴板。

![浏览器网页场景演示](docs/demo-web.gif)

完整视频：[demo-web.mp4](https://github.com/BMYCZ/collection-form-autofill/releases/download/v1.2.1/demo-web.mp4)

**小程序场景**：没有结构化接口可用，走截图识别 + 逐字段填入。

![小程序场景演示](docs/demo-miniprogram.gif)

完整视频：[demo-miniprogram.mp4](https://github.com/BMYCZ/collection-form-autofill/releases/download/v1.2.1/demo-miniprogram.mp4)

## 五分钟装好（小白路线）

按顺序做完这五步就能用，全程约 5–10 分钟（下载慢的话另算）。

**第 1 步：装 Python**

1. 打开 <https://www.python.org/downloads/windows/>，下载 **Python 3.10 或更高** 的 Windows 64 位安装包。
2. 双击安装，**第一屏底部务必勾上 `Add python.exe to PATH`**，再点 `Install Now`。
3. 装完在开始菜单搜 `PowerShell` 打开，输入下面这行回车，能打印出版本号就算成功：
   ```powershell
   python --version
   ```

**第 2 步：装程序依赖**

把程序解压到任意目录（路径建议全英文，例如 `D:\Tools\auto_fill`），在该目录空白处按住 `Shift` 右键 →「在此处打开 PowerShell 窗口」，粘贴执行：

```powershell
python -m pip install --upgrade pip
python -m pip install pyautogui pytesseract opencv-python numpy pyperclip pygetwindow Pillow
```

看到 `Successfully installed ...` 就成功了。如果下载卡住，换国内源：

```powershell
python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple pyautogui pytesseract opencv-python numpy pyperclip pygetwindow Pillow
```

**第 3 步：装 Tesseract OCR（必须，带中文包）**

1. 打开 <https://github.com/UB-Mannheim/tesseract/wiki>，下载 `tesseract-ocr-w64-setup-5.x.x.exe`。
2. 安装时：
   - 安装路径保持默认 `C:\Program Files\Tesseract-OCR`（程序会自动找这里）；
   - 在 "Additional language data (download)" 里**勾上 Chinese (Simplified)**，这步不勾就没有中文识别能力。
3. 验证：新开一个 PowerShell，执行：

   ```powershell
   & "C:\Program Files\Tesseract-OCR\tesseract.exe" --list-langs
   ```

   输出里必须有 `chi_sim`。没有的话重新运行安装包，补装语言包，或按 [Tesseract OCR 与中文语言包](#tesseract-ocr-与中文语言包) 手动放语言文件。

**第 4 步：跑起来**

- 有界面：双击 `收集表自动填写工具.exe`（或 `python auto_fill.py`）。
- 首次启动会先做环境自检，运行日志里**红字**就是必须先解决的问题，按提示补装即可。

**第 5 步：填表**

填入 QQ 号、姓名/CN、手机号 → 点「开始填写」→ **3 秒内把收集表窗口切到前台** → 等它自己填完并点提交。

> 只想用「后端输入（不碰鼠标、不碰剪贴板）」的，再按 [浏览器调试端口](#浏览器调试端口后端输入--devtools-直写) 配一次浏览器快捷方式即可（不配也能用，会自动退回截图识别）。

## 懒得动手？把这段话发给 DeepSeek

复制下面整段，发给任意能操作你电脑的 DeepSeek（或把我这份 README 一起给它），让它替你配环境：

```text
你是我的 Windows 自动化环境配置助手，请在我的电脑上把「收集表自动填写工具」的运行环境配好。
我的系统是 Windows 10/11（64 位）。

请按顺序完成，每完成一步用一句话报告结果，遇到错误先说原因再修：

1. 检查是否已安装 Python 3.10+：
   运行 python --version；若没有或版本过低，用 winget 安装：
   winget install --id Python.Python.3.12 -e --accept-package-agreements --accept-source-agreements
   装完确认 python 与 pip 都能在 PATH 里直接调用。

2. 安装依赖（在程序所在目录执行）：
   python -m pip install --upgrade pip
   python -m pip install pyautogui pytesseract opencv-python numpy pyperclip pygetwindow Pillow
   若下载超时自动改清华源重试。

3. 安装 Tesseract OCR 5.x（64 位），要求：
   a. 优先用 winget：winget install --id UB-Mannheim.TesseractOCR -e --accept-package-agreements --accept-source-agreements
   b. 若 winget 不可用，从 https://github.com/UB-Mannheim/tesseract/wiki 下载 w64 安装包，
      静默安装到 C:\Program Files\Tesseract-OCR（/S 参数），必须包含中文简体语言包。
   c. 装完运行 & "C:\Program Files\Tesseract-OCR\tesseract.exe" --list-langs，确认输出含 chi_sim；
      若缺 chi_sim，从 https://github.com/tesseract-ocr/tessdata_fast/raw/main/chi_sim.traineddata
      下载到 C:\Program Files\Tesseract-OCR\tessdata\ 后再验证一次。
   d. 把 C:\Program Files\Tesseract-OCR 追加进用户 PATH（setx PATH "..." 时不要覆盖已有值，
      先读出当前用户 PATH 再拼接），并验证新开的终端里能直接执行 tesseract --version。

4. 给 Microsoft Edge 建一个带调试端口的快捷方式，放在桌面，名字叫「收集表专用浏览器」：
   目标："C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --remote-debugging-port=9222 --user-data-dir="%LOCALAPPDATA%\autofill-profile"
   注意参数写在引号外面。然后完全退出所有 Edge 进程，再用这个快捷方式启动，
   访问 http://127.0.0.1:9222/json/version ，能返回 JSON 且含 "Browser":"Edg/ 即为成功。

5. 在程序目录运行：收集表自动填写工具.exe --check-cdp
   把完整输出贴给我；如果提示端口未开放，回到第 4 步检查参数位置与 Edge 是否真的全部退出。

6. 最后运行一次 收集表自动填写工具.exe，确认运行日志里环境自检全部为通过（无红字），
   然后给我一段总结：装了什么、装在哪、验证结果、还有哪些需要我手动处理的。
```

## 手动安装依赖

### Python 与库

| 需求 | 最低版本 | 说明 |
|---|---|---|
| Windows | 10 / 11（64 位） | 依赖 `user32`、SendInput、UI Automation |
| Python | 3.10 | 3.12 亦可；需 64 位 |
| pyautogui | 0.9.54 | 键鼠控制 |
| pytesseract | 0.3.13 | OCR 调用封装 |
| opencv-python | 4.8 | 图像预处理与识别 |
| numpy | 1.24 | 图像数组运算 |
| pyperclip | 1.8 | 剪贴板读写（仅兜底通道用） |
| pygetwindow | 0.0.9 | 取活动窗口坐标 |
| Pillow | 10.0 | 截图与图像对象 |

一次性安装：

```powershell
python -m pip install pyautogui pytesseract opencv-python numpy pyperclip pygetwindow Pillow
```

只做打包时才需要：

```powershell
python -m pip install pyinstaller pyflakes
```

### 常见安装报错

| 现象 | 原因与处理 |
|---|---|
| `'python' 不是内部或外部命令` | 安装时没勾 PATH。重装并勾上，或用完整路径 `C:\Users\<你>\AppData\Local\Programs\Python\Python312\python.exe` |
| `pip` 下载卡住 / `ReadTimeoutError` | 换清华源（见上）或加 `--default-timeout=120` |
| `Could not build wheels for opencv-python` | 用了 32 位 Python 或版本过老，装 64 位 Python 3.10+ |
| `OSError: [WinError 193] %1 不是有效的 Win32 应用程序` | 混装了 32/64 位 Python，全部卸掉重装 64 位 |

## 配置详解

### Tesseract OCR 与中文语言包

**默认查找顺序**：程序目录的 `tesseract_path.txt` → `C:\Program Files\Tesseract-OCR\tesseract.exe` → PATH 里的 `tesseract`。

**手动指定路径**（装在别处时）：直接编辑程序目录下的 `tesseract_path.txt`，写一行完整路径，例如：

```text
D:\Program Files\Tesseract-OCR\tesseract.exe
```

也可以在程序启动提示里选择「手动输入路径」，它会自动写回这个文件。

**校验语言包**：

```powershell
& "C:\Program Files\Tesseract-OCR\tesseract.exe" --list-langs
```

必须包含 `chi_sim`（简体中文）、`eng`（英文）。缺 `chi_sim` 时，手动下载语言文件最省事：

```powershell
$dst = "C:\Program Files\Tesseract-OCR\tessdata"
Invoke-WebRequest "https://github.com/tesseract-ocr/tessdata_fast/raw/main/chi_sim.traineddata" -OutFile "$dst\chi_sim.traineddata"
```

> 装到 `Program Files` 下需要管理员权限，PowerShell 请用管理员身份打开。

**加入 PATH**（可选，方便命令行直接用 `tesseract`）：

```powershell
$old = [Environment]::GetEnvironmentVariable("Path", "User")
if ($old -notlike "*Tesseract-OCR*") {
    [Environment]::SetEnvironmentVariable("Path", "$old;C:\Program Files\Tesseract-OCR", "User")
}
```

### 浏览器调试端口（后端输入 / DevTools 直写）

程序的默认写入方式已经是**后端直接键入**，不开调试端口也能填。开调试端口的意义是让定位从"截图识别"升级成"读页面 DOM"，字段名、输入框位置全部精确，页面缩放和配色都不再影响。

**做法一（推荐）：独立 profile 快捷方式**

1. 桌面右键 → 新建 → 快捷方式。
2. 目标填：

   ```text
   "C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe" --remote-debugging-port=9222 --user-data-dir="%LOCALAPPDATA%\autofill-profile"
   ```

   参数必须写在引号**外面**；Chrome 用户把路径换成 `C:\Program Files\Google\Chrome\Application\chrome.exe`。
3. 用这个快捷方式启动浏览器，登录一次收集表所在站点（这个 profile 是独立的，登录态需要重建一次，之后长期有效）。

**做法二：给现有快捷方式加参数**

改「目标」尾部追加 `--remote-debugging-port=9222`。注意：**Edge 已经开着时参数会被忽略**，必须先在任务管理器里结束所有 `msedge.exe` 再启动。

**自检**：

```powershell
收集表自动填写工具.exe --check-cdp
```

看到「端口 9222 已开放，检测到 N 个网页标签」即成功；也可以直接浏览器访问 <http://127.0.0.1:9222/json/version>，返回含 `"Browser":"Edg/` 的 JSON 即可。

**端口不通的三类原因**：浏览器启动后才加参数（必须启动时带）、旧实例没退干净（参数被忽略）、参数写进了"起始位置"或引号内部。

### settings.json 与记忆文件

程序目录下这几份文件都是可读可手改的纯文本：

| 文件 | 格式 | 作用 |
|---|---|---|
| `settings.json` | JSON | 记住界面勾选框：`{"miniprogram": false, "direct_input": true}`。`direct_input` 对应「后端直接键入」，`miniprogram` 对应「小程序形式」 |
| `learned_labels.txt` | 每行 `字段类型<TAB>标签词` | 模糊匹配学到的标签。可手工追加，例如 `phone	联系方式`，字段类型支持 `qq` / `name` / `phone` / `realname` / `idcard` |
| `tesseract_path.txt` | 一行路径 | 记住 Tesseract 位置 |
| `运行日志.txt` | 文本 | 最近一次运行的完整日志，反馈问题时直接附它 |

`settings.json` 写错了不影响启动（读不到就用默认值），删掉会自动重建。

### 显示、权限与杀软

- **显示缩放**：100% 最稳；125%/150% 会按比例换算，一般能用但识别率略降。不想改缩放可把浏览器窗口调大一些。
- **主题**：页面浅色/深色都支持，程序会自己判断并选二值化参数。
- **管理员权限**：目标窗口是管理员程序（如某些客户端）时需要；普通浏览器不需要。
- **杀软拦截**：若键鼠注入无效，把程序目录加入 Defender/360/火绒的信任列表再试。
- **输入法**：填写前切到英文输入状态，避免中文输入法把数字变成候选词。

## 快速开始

1. 双击运行 `收集表自动填写工具.exe`。
2. 填入 QQ 号、姓名/CN、手机号，点「开始填写」，然后**迅速把收集表窗口切到前台**。
3. 程序自动定位输入框、填入、校验、补漏，最后点「提交」。

首次运行如果检测不到 OCR 或运行环境有问题，界面底部日志里会逐条标红说明。

## 运行环境识别

启动后先认清"自己正对着什么窗口"，再决定用哪条定位链路：

| 环境 | 判定依据 | 定位策略 |
|---|---|---|
| 浏览器网页 | 进程名含 `msedge` / `chrome` / `firefox` / `360se` / `QQBrowser` 等 | 结构化定位优先，不中再走截图 |
| 小程序内网页 | 进程名 `weixin` / `WeChat`，且活动窗口是网页类窗口 | 强制 OCR 几何法 |
| 原生窗口（如桌面版客户端） | 其余可见窗口 | 强制 OCR 几何法 |

界面上的「即将填写的表单是小程序形式」勾选框可以手动覆盖判断结果——小程序往往不带浏览器进程名，自动识别不准时用它。

> 附加提醒：点下「开始填写」后，**尽快把收集表切到前台**。程序有 3 秒倒计时，期间窗口被别的程序抢走会直接失败。

## 输入框定位原理

三级瀑布，前一级拿不到就用下一级：

1. **结构化定位（UIA）**：直接问 Windows 要当前窗口里的输入框控件，控件名一般就是标签文字，矩形就是真实屏幕位置。
2. **DevTools 直读（CDP）**：浏览器开着调试端口时，读页面 DOM 的标签与元素矩形。端口只探测 `9222` / `9223` / `9333`，不做端口扫描。
3. **OCR 几何法（兜底）**：截图 → 预处理（按页面深浅色自适应二值化，多套参数竞速取最佳）→ 找标签文字 → 在标签下方找输入框矩形。没有框线时按「标签右下偏移量」估算。

标签匹配三级：**候选别名精确匹配 → 特征关键词模糊匹配 → 冲突规避**（含 `q` 的词优先给 QQ；一个词只能被一个字段占用；附近有"隐私信息/核实"字样的手机号候选优先）。模糊匹配成功的新词会追加进 `learned_labels.txt`。

## 写入方式：不碰鼠标与剪贴板

默认走 **SendInput 后端直接键入**：识别到输入框后，光标直达目标框，把整串文字送进系统输入队列。不移动鼠标、不点空、不复制粘贴，也不需要窗口在固定位置；写入后的回读校验同样不碰剪贴板。

两个勾选框：

- **全程不碰剪贴板**：只影响"写入"这一步（强制文本通道）。不开时，个别控件不接受模拟按键会退回剪贴板粘贴。
- **即将填写的表单是小程序形式**：只影响"定位"链路（强制跳过 UIA 与 DevTools，直接截图识别）。

## 命令行参数

```text
--cli                 只跑命令行，不打开界面
--gui                 打开界面（默认）
--no-clipboard        全程不碰剪贴板（等同勾选框）
--miniprogram         按小程序形式处理（强制 OCR 几何法）
--check-cdp           只探测浏览器调试端口，不截图、不填表
--debug               抓不到字段时保存截图到临时目录
--qq / --name / --phone / --realname / --idcard   直接指定字段值
--delay N             开始前等待秒数（默认 3）
```

## 运行日志怎么看

启动时会先跑一遍运行环境自检，逐项给结论：

- **绿色**：检查项通过
- **琥珀色**：能跑但建议处理（未以管理员运行、显示缩放非 100%、剪贴板不可用）
- **红色**：阻塞性问题（缺 Python 依赖、找不到 Tesseract、缺 `chi_sim`、后端输入接口不可用），照着提示修即可

填写过程中的日志会写明每一步用了哪条链路，例如：

```text
检测到调试端口 9222，优先用 DevTools 直写（不点鼠标、不碰剪贴板）。
定位到字段: ['cn', 'phone', 'realname', 'idcard', 'qq']
写入 cn（后端直接键入，未使用鼠标与剪贴板）
页面回读：全部 OK
```

## 常见问题

**Q：提示"没有找到活动窗口"？**
A：点「开始填写」后要主动把浏览器切到前台；屏幕锁屏、远程桌面断开也会导致截图与键鼠注入失败。

**Q：填错字段 / 串行（姓名写进手机号）？**
A：说明当前页面标签字样超出内置别名表。把日志里"标签=xxx"那段发出来，加进别名表即可；也可以先勾「小程序形式」强制走 OCR 几何法。

**Q：为什么没有走 DevTools 直写？**
A：调试端口必须在浏览器**启动时**用 `--remote-debugging-port=9222` 打开，且该浏览器之前的实例要全部退出，否则新参数会被忽略。配好之后用 `--check-cdp` 自检，步骤见 [浏览器调试端口](#浏览器调试端口后端输入--devtools-直写)。

**Q：OCR 识别慢？**
A：默认只用窗口区域、按需缩放，单次约 1 秒。把浏览器窗口调大不会更慢；页面加载完再点开始可以少一轮重试。

**Q：`python` 能跑但双击 exe 没反应？**
A：exe 是窗口程序，没有控制台输出；看同目录的 `运行日志.txt`，或者用 `--cli` 在命令行里跑一遍看报错。

## 已知限制

- 只适配 **Windows**（依赖 `user32` / SendInput / UI Automation）。
- 页面结构频繁变化的表单需要维护标签别名；纯 Canvas 绘制的表单只能靠坐标估算。
- 中文验证码、滑块验证、需要登录态跳转的页面不在处理范围内。
- DevTools 直写要求浏览器启动参数配合；未开启时自动退回 OCR 几何法，功能不受影响。
- 不处理页面内的富文本编辑器与下拉选择框。

## 目录结构

```text
收集表自动填写工具/
├── auto_fill.py            主程序（含 GUI、OCR、定位、写入、校验）
├── auto_fill.spec          PyInstaller 打包配置
├── auto_fill.ico           程序图标
├── tests/test_core.py      单元测试（101 项）
├── docs/技术说明.md         架构与定位算法说明
├── CHANGELOG.md            版本记录
├── LICENSE                 许可证
└── README.md
```

## 开发与测试

```powershell
python tests\test_core.py                 # 单元测试，全部用替身，不会真的操作你的桌面
python -m pyflakes auto_fill.py           # 语法/未用变量检查
python -m PyInstaller auto_fill.spec --noconfirm --clean
```

打包后成品在 `dist\收集表自动填写工具\`，整体拷走即可运行；目标机按 [手动安装依赖](#手动安装依赖) 装好 Python 依赖与 Tesseract 即可。

## 发布命名约定

以后所有压缩包、文件夹都用这套名字，不再出现平台名称：

| 对象 | 命名 |
|---|---|
| 成品目录 | dist\收集表自动填写工具\ |
| 压缩包 | 收集表自动填写工具-v<版本>-win64.zip（例如 收集表自动填写工具-v1.2.1-win64.zip） |
| 解压后目录 | 收集表自动填写工具\（与压缩包内层目录同名，不带版本号） |
| 程序文件 | 收集表自动填写工具.exe |

版本号只出现在压缩包名里；程序目录、窗口标题、exe 文件名一律只用「收集表自动填写工具」，方便用户升级时直接覆盖旧目录。

## 作者与联系方式

| 渠道 | 联系方式 |
|---|---|
| 作者 | Mufeng_BG4LCN |
| 微信 | BG4LCN |
| QQ | 1796824384 |
| 邮箱 | <hanyijiabmycz@outlook.com> |
| Telegram | BG4CLN |

- 使用问题、环境配置、页面适配需求，欢迎通过以上任一渠道联系。
- 提交问题时请附上「运行日志」和「页面截图」，能省掉大量来回确认。

## 免责声明

1. **用途限定**：本项目仅用于学习、研究与个人效率实践，不得用于任何商业用途、付费代填、批量刷表或其他营利性活动；如需商用，请另行取得作者书面许可。
2. **合法性**：使用者须自行确保使用行为符合《中华人民共和国网络安全法》《中华人民共和国个人信息保护法》《中华人民共和国数据安全法》及其他适用法律法规，不得用于冒用他人身份、伪造信息、绕过平台风控或任何违法用途。
3. **责任自负**：程序按「现状」提供，不保证识别结果 100% 正确、不保证适配所有页面结构。因使用本程序产生的填写错误、信息误填、账号受限、数据丢失或其他任何直接、间接后果，均由使用者自行承担，作者不承担任何责任。
4. **授权与同意**：填写他人信息前，须已取得信息主体的明确授权；向收集方提交的信息须真实、准确、合法。
5. **无担保**：作者不对程序的可用性、稳定性、安全性作任何明示或默示担保，也不承诺提供长期维护。

## 侵权处理

- 本项目为原创工具，不包含任何第三方平台（腾讯等）的源代码、图标或受版权保护的素材。
- 若本项目内容（代码、文档、截图、演示视频）意外侵犯了你的合法权益，请通过 [作者与联系方式](#作者与联系方式) 中的任一渠道说明情况，**无需事先发送律师函**。
- 收到有效通知后，作者会在第一时间核实，并删除或修改相关内容；必要时可整体下架本项目。
- 本项目不承担任何平台的使用条款责任，使用前请自行确认目标平台的服务协议。

## 许可

见 [LICENSE](LICENSE)。仅供学习交流，禁止商业用途。