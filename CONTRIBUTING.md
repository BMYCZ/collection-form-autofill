# 贡献指南

感谢愿意一起改进这个工具。这是一个**单文件 + 极少依赖**的小项目，改动尽量保持这个风格。

## 开始之前

```powershell
git clone <your-fork-url>
cd tencent-doc-autofill
pip install -r requirements.txt
python tests/test_core.py        # 先确认基线是通过的
python auto_fill.py              # 跑起来看看
```

需要装 Tesseract OCR + `chi_sim` 语言包，详见 [README](README.md#2-安装-tesseract-ocr必须)。

## 提 issue 前

请附上：

1. 问题现象的**截图**（打码掉个人信息）
2. `运行日志.txt` 的相关片段 —— 里面有标签定位、输入框检测、回读结果的关键行
3. Windows 版本、屏幕分辨率与缩放比例、页面是深色还是浅色

日志里的"标签定位"和"输入框重复判定"几行基本能定位 80% 的问题。

## 提交 PR

- **一个 PR 只做一件事**，别把重构和修 bug 混在一起。
- **改阈值/参数请附证据**：说明改前改后的实测结果（识别到几个框、哪几个字段定位成功）。
  这个项目的常量都是被真实故障逼出来的，凭直觉改很容易把别的场景改坏。
- **新增逻辑请补测试**：纯逻辑部分的测试放在 `tests/test_core.py`，不需要 Tesseract 和屏幕。
- **中文注释**：和现有代码保持一致。

```powershell
python tests/test_core.py
```

## 代码风格

- 单文件 `auto_fill.py` 按"第 N 节"分块，新增代码请放进对应小节，别打散。
- 对外部临时状态（鼠标焦点、剪贴板、窗口）的操作要有失败兜底，不能抛异常中断整个流程。
- 面向用户的输出一律中文、不加 emoji；日志要能让人看懂"下一步该做什么"。

## 适配新表单

如果你用它适配了别的收集表，欢迎把 `LABEL_CANDIDATES` / `FUZZY_KEYWORDS` 的补充、
以及遇到的坑整理成 PR 或 issue —— 这是这个项目最有价值的部分。
