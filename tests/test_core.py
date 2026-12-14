# -*- coding: utf-8 -*-
"""
纯逻辑单元测试 —— 不碰屏幕、不需要 Tesseract，任何机器上都能跑通。

覆盖的是这个项目最容易出错、也最值得回归的几块：
    1. 文本归一化（题号剥离、大小写、空白、全角）
    2. 精确标签匹配
    3. 标签分类（一级精确 / 二级模糊）
    4. 五个字段的标签定位（含“身份证号不能被判成 QQ”的防误判）
    5. 已占用词不能复用
    6. 输入框重复判定

运行：
    python tests/test_core.py
或者：
    pytest tests/test_core.py
"""
import ctypes
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import auto_fill as af


# --------------------------------------------------------------------------
# 测试脚手架：不依赖 pytest 也能跑，有 pytest 也能被收集
# --------------------------------------------------------------------------
_PASSED = []
_FAILED = []


def check(name, condition, detail=""):
    if condition:
        _PASSED.append(name)
        print("  [PASS] %s" % name)
    else:
        _FAILED.append(name)
        print("  [FAIL] %s%s" % (name, ("  | " + str(detail)) if detail else ""))


def item(text, x, y, w=None, h=26, conf=90, block=0, line=0):
    """按 auto_fill 的真实结构造一个 OCR 词条（键名是 x/y/w/h，不是 left/top）。"""
    return {"text": text, "x": x, "y": y,
            "w": w if w else max(len(text) * 18, 12), "h": h,
            "conf": conf, "block": block, "line": line}


def sample_form():
    """一页典型的五行表单：题号 + 标签 + 输入框占位。"""
    return [
        item("01", 40, 96, 22), item("QQ号（必填）否则无法联系", 76, 96, 300),
        item("02", 40, 196, 22), item("姓名或CN", 76, 196, 120),
        item("03", 40, 296, 22), item("手机号", 76, 296, 90),
        item("04", 40, 396, 22), item("身份证号", 76, 396, 100),
        item("请输入", 90, 136, 60), item("请输入", 90, 236, 60),
        item("请输入", 90, 336, 60), item("请输入", 90, 436, 60),
        item("提交", 800, 900, 80),
    ]


# --------------------------------------------------------------------------
# 1. 文本归一化
# --------------------------------------------------------------------------
def test_normalize_text():
    # v1.0.2 起，尾部括号说明会被剥掉，让“QQ号（必填）否则无法联系”能命中内置候选“QQ号”
    check("归一去题号与尾部说明：01 QQ号（必填）…",
          af.normalize_text("01 QQ号（必填）否则无法联系") == "qq号",
          af.normalize_text("01 QQ号（必填）否则无法联系"))
    check("归一去空白与冒号", af.normalize_text("  手机号:  ") == "手机号")
    check("归一去内部空格", af.normalize_text("QQ 号") == "qq号")
    check("归一大小写", af.normalize_text("QQ号") == af.normalize_text("qq号"))
    check("归一空串", af.normalize_text("") == "")
    # 尾部说明剥离不能误伤：值和正文要保持原样
    check("剥说明不动值", af.normalize_text("电话号码：13800000000") == "电话号码13800000000",
          af.normalize_text("电话号码：13800000000"))
    check("剥说明不动纯数字", af.normalize_text("123456") == "123456")
    check("剥说明：手机号（必填）", af.normalize_text("手机号（必填）") == "手机号")
    check("剥说明：OCR 误识括号", af.normalize_text("01 QQ号〈必填)否则联系") == "qq号",
          af.normalize_text("01 QQ号〈必填)否则联系"))


# --------------------------------------------------------------------------
# 2. 精确标签匹配
# --------------------------------------------------------------------------
def test_match_exact():
    check("精确命中 CN 候选「姓名或CN」",
          af.match_exact("姓名或CN", af.LABEL_CANDIDATES["cn"]))
    check("精确命中手机号", af.match_exact("手机号", af.LABEL_CANDIDATES["phone"]))
    check("精确命中姓名", af.match_exact("姓名", af.LABEL_CANDIDATES["realname"]))
    check("精确命中身份证号",
          af.match_exact("灯架证申请人身份证号", af.LABEL_CANDIDATES["idcard"]))
    check("不把「身份证号」当成 QQ",
          not af.match_exact("身份证号", af.LABEL_CANDIDATES["qq"]))
    check("不把「提交」当成任何标签",
          not af.match_exact("提交", af.LABEL_CANDIDATES["qq"]))


# --------------------------------------------------------------------------
# 3. 标签分类
# --------------------------------------------------------------------------
def test_classify_label_word():
    cases = [("QQ号", "qq"), ("手机号", "phone"), ("手机", "phone"),
             ("姓名", "realname"), ("身份证号", "idcard"), ("CN", "cn")]
    for word, expect in cases:
        got = af.classify_label_word(word, {})
        check("分类 %s -> %s" % (word, af.FIELD_TITLE[expect]), got == expect, got)
    check("无关词不会被分类", af.classify_label_word("提交", {}) is None)


# --------------------------------------------------------------------------
# 4. 五个字段的标签定位
# --------------------------------------------------------------------------
def test_find_label_five_fields():
    items = sample_form()
    expected = {"qq": "QQ号（必填）否则无法联系", "cn": "姓名或CN",
                "phone": "手机号", "idcard": "身份证号"}
    for field, want in expected.items():
        label = af.find_label(field, items, {}, set())
        check("定位 %s -> %s" % (af.FIELD_TITLE[field], want),
              label is not None and label["text"] == want,
              label["text"] if label else None)
    check("身份证号不会被 QQ 抢走",
          af.find_label("qq", items, {}, set())["text"] != "身份证号")


def test_used_words_not_reused():
    """cn 用了「姓名或CN」之后，realname 不能再用同一个词。"""
    items = sample_form()
    used = set()
    first = af.find_label("cn", items, {}, used)
    second = af.find_label("realname", items, {}, used)
    check("cn 先占用「姓名或CN」", first is not None and first["text"] == "姓名或CN",
          first["text"] if first else None)
    check("realname 不复用已被占用的词",
          second is None or (second["text"], second["y"]) != (first["text"], first["y"]),
          second["text"] if second else None)


# --------------------------------------------------------------------------
# 5. 输入框重复判定
# --------------------------------------------------------------------------
def test_duplicate_box_rejected():
    """不变式：留下来的任意两个输入框，中心距离必须 >= dup_dist。
    只给一个输入框时，几个字段会扑向同一位置，去重逻辑必须把多余的挡掉。"""
    items = sample_form()
    dup_dist = 20
    found = af.locate_fields(items, {}, 30, dup_dist,
                             detected_boxes=[(300, 300, 400, 50)], auto_detect=False)
    boxes = [v["box"] for v in found.values()]
    too_close = []
    for i in range(len(boxes)):
        for j in range(i + 1, len(boxes)):
            dx = boxes[i][0] - boxes[j][0]
            dy = boxes[i][1] - boxes[j][1]
            if (dx * dx + dy * dy) ** 0.5 < dup_dist:
                too_close.append((i, j))
    check("留下来的输入框两两距离 >= dup_dist", not too_close, too_close)
    check("抢同一个框时会被裁掉一部分字段", len(found) < len(af.FIELD_ORDER), len(found))


# --------------------------------------------------------------------------
# 6. 占位符与数字校验
# --------------------------------------------------------------------------
def test_helpers():
    check("「请输入」是占位符", af.contains_placeholder("请输入"))
    check("「请输入你的QQ号」是占位符", af.contains_placeholder("请输入你的QQ号"))
    check("「姓名」不是占位符", not af.contains_placeholder("姓名"))
    check("ASCII 数字判定", af.is_ascii_digits("123456"))
    check("全角数字不算 ASCII 数字", not af.is_ascii_digits("１２３"))
    check("身份证号末位 X 合法", af.is_id_card("11010119900307123X"))
    check("短号码不是身份证号", not af.is_id_card("1234567890"))

    # v1.1.2：同时含“姓名”和“CN”的标签要判成姓名（纯 CN 字段不会写“姓名”）
    learned_none = {field: [] for field in af.FIELD_ORDER}
    check("「姓名或CN」判成姓名",
          af.classify_label_word("*灯架证申请人姓名或CN", learned_none) == "realname",
          af.classify_label_word("*灯架证申请人姓名或CN", learned_none))
    check("纯 CN 标签仍判成 CN",
          af.classify_label_word("*灯架证申请人cn", learned_none) == "cn",
          af.classify_label_word("*灯架证申请人cn", learned_none))


# --------------------------------------------------------------------------
# 6b. 不经过剪贴板的写入：SendInput 事件序列 + CDP 写入凭证
# --------------------------------------------------------------------------
def test_direct_input():
    """
    逐字键入的关键是把文本拆成正确的 UTF-16 码元序列：
    中文在 BMP 内一个码元，emoji 必须拆成高低代理两个码元，否则会乱码或被吞。
    """
    events = af._unicode_input_events("A1")
    check("ASCII 字符各两次事件", len(events) == 4, len(events))
    check("先按下再抬起",
          [flag for flag, _ in events] == [af.KEYEVENTF_UNICODE,
                                           af.KEYEVENTF_UNICODE | af.KEYEVENTF_KEYUP] * 2, events)
    check("码元就是字符编号", [code for _, code in events] == [65, 65, 49, 49], events)

    events = af._unicode_input_events("张三")
    check("中文各两个事件", len(events) == 4, len(events))
    check("中文码元正确", [code for _, code in events] == [24352, 24352, 19977, 19977], events)

    events = af._unicode_input_events("😀")
    check("增补字符拆成两个码元", len(events) == 4, len(events))
    check("高低代理码元正确",
          [code for _, code in events] == [0xD83D, 0xD83D, 0xDE00, 0xDE00], events)

    check("空文本没有事件", af._unicode_input_events("") == [])

    # CDP 读到的行要带“页面地址 + 元素下标”，填写阶段才能直接走 DevTools 协议写值
    values = {"cn": "x"}
    learned = {field: [] for field in af.FIELD_ORDER}
    rows = [{"name": "灯架证申请人cn", "x": 10, "y": 300, "w": 200, "h": 30,
             "value": "", "element": None, "strategy": "CDP",
             "cdp": {"ws_url": "ws://127.0.0.1:9222/devtools/page/1", "idx": 3}}]
    fields, _accepted = af.edits_to_fields(rows, values, learned, None)
    info = fields["cn"]
    check("CDP 字段保留写入凭证", info.get("cdp", {}).get("idx") == 3, info.get("cdp"))
    check("CDP 字段策略标记正确", info.get("strategy") == "CDP", info.get("strategy"))
    check("没有 CDP 信息的行该字段为 None",
          af.edits_to_fields([{"name": "姓名", "x": 10, "y": 300, "w": 200, "h": 30,
                               "value": ""}], {"realname": "y"}, learned, None)[0]
          ["realname"].get("cdp") is None)


# --------------------------------------------------------------------------
# 7. v1.0.2 回归：QQ 号长标签 + 三个「请输入」互不抢占
# --------------------------------------------------------------------------
def test_qq_long_label_with_hint():
    """
    用户实机截图版式：标签行带“（必填）否则无法联系”，下方各有一个「请输入」。
    v1.0.1 的 bug：
        - “QQ号（必填）否则无法联系”被 is_sentence_like 当成正文，QQ 定位失败
        - 三个「请输入」不独占，CN 抢走全部占位符，手机号坐标与 CN 重叠被裁掉
    期望：三个字段都能定位，且三框坐标互不重叠。
    """
    items = [
        item("01 QQ号〈必填)否则联系", 130, 300, 260),
        item("请输入", 200, 344, 80),
        item("02 姓名或CN", 130, 420, 200),
        item("请输入", 200, 464, 80),
        item("03 手机号", 130, 540, 150),
        item("请输入", 200, 584, 80),
        item("此题涉及隐私信息，请注意核实收集者身份。", 130, 620, 400),
        item("提交", 800, 760, 80),
    ]
    found = af.locate_fields(items, {f: set() for f in af.FIELD_ORDER}, 30, 20,
                             detected_boxes=None, auto_detect=False,
                             fields=["qq", "cn", "phone"])
    check("QQ 长标签不再被当成正文", not af.is_sentence_like("01 QQ号〈必填)否则联系"))
    check("三个字段全部定位成功", set(found) == {"qq", "cn", "phone"}, sorted(found))
    ys = sorted(int(box["box"][1]) for box in found.values())
    check("三个输入框纵向互不重叠", len(ys) == 3 and ys[1] - ys[0] > 44 and ys[2] - ys[1] > 44, ys)
    check("真实正文仍被判为正文",
          af.is_sentence_like("此题涉及隐私信息，请注意核实收集者身份。"))


def test_structured_locator():
    """结构化定位（UI Automation 路径）：名称认字段、矩形算坐标、外壳控件要挡掉。"""
    values = {"cn": "x", "phone": "1", "realname": "y", "idcard": "2", "qq": "3"}
    learned = {field: [] for field in af.FIELD_ORDER}
    # 这组坐标来自 2026-12-14 在 Edge 里的实测（UIA 读出的 CurrentBoundingRectangle），
    # 保留真实数值，避免用"看起来很整"的假数据把偏移算错。
    rows = [
        {"name": "*灯架证申请人cn", "x": 730, "y": 699, "w": 1078, "h": 66, "value": ""},
        {"name": "*灯架证申请人手机号", "x": 730, "y": 885, "w": 1078, "h": 66, "value": ""},
        {"name": "*灯架证申请人姓名", "x": 730, "y": 1101, "w": 1078, "h": 66, "value": ""},
        {"name": "*灯架证申请人身份证号", "x": 730, "y": 1317, "w": 1078, "h": 66, "value": ""},
        {"name": "*灯架证申请人QQ", "x": 730, "y": 1503, "w": 1078, "h": 66, "value": ""},
        {"name": "地址和搜索栏", "x": 100, "y": 20, "w": 1200, "h": 40, "value": ""},
        {"name": "*灯架证申请人姓名", "x": 0, "y": 0, "w": 0, "h": 0, "value": ""},
    ]
    fields, accepted = af.edits_to_fields(rows, values, learned, (0, 0, 2560, 1600))
    check("五个字段全部认出", sorted(fields) == sorted(values), sorted(fields))
    check("浏览器外壳控件被挡掉", len(accepted) == 5, len(accepted))
    box = fields["qq"]["box"]
    check("QQ 框坐标取矩形中心", (box[0], box[1]) == (1269, 1536), box)
    check("QQ 框尺寸取自矩形", (box[2], box[3]) == (1078, 66), box)
    check("策略标记为 UIA", fields["qq"]["strategy"] == "UIA", fields["qq"]["strategy"])
    check("标签文本保留原名", fields["qq"]["label"]["text"] == "*灯架证申请人QQ",
          fields["qq"]["label"]["text"])

    # 同一字段出现两个候选时，取名称更长的那个（信息量更大，误配概率更低）
    dup = [
        {"name": "姓名", "x": 10, "y": 300, "w": 200, "h": 30, "value": ""},
        {"name": "*灯架证申请人姓名（必填）", "x": 10, "y": 400, "w": 200, "h": 30, "value": ""},
    ]
    fields2, _rows2 = af.edits_to_fields(dup, {"realname": "y"}, learned, (0, 0, 800, 600))
    check("同字段取更长名称", fields2["realname"]["label"]["text"].startswith("*灯架证"),
          fields2["realname"]["label"]["text"])

    check("必填星号不影响判定", af.classify_control_name("*灯架证申请人QQ", learned) == "qq")
    check("占位提示也能判成字段",
          af.classify_control_name("请输入真实姓名（与证件一致）", learned) == "realname")

    # 占位文字判定不能只看“包含”：标签里的“申请”含一个“请”字，一旦按包含判定，
    # 整行“灯架证申请人身份证号”就会被当成占位提示，行级精确匹配永远轮不到它，
    # 身份证号字段也就永远定位失败（实测踩过）。
    check("带「申请」的标签不算占位文字",
          not af.contains_placeholder("灯架证申请人身份证号"))
    check("词首提示语仍算占位文字", af.contains_placeholder("请输入真实姓名"))
    check("提示语出现在词中不算占位文字",
          not af.contains_placeholder("申请人输入信息"))

    # WebSocket 帧：组包与解包必须能对回去（CDP 后端全靠它）
    payload = ("中文".encode("utf-8")) * 40
    frames, rest = af._ws_unframe(af._ws_frame(payload, opcode=1))
    check("WebSocket 帧可解包",
          len(frames) == 1 and frames[0][0] == 1 and frames[0][1] == payload, len(frames))
    check("帧尾无残留", rest == b"", len(rest))


def test_process_once_fallback_merge():
    """结构化只读到一部分时，必须能把读到的字段并进 OCR 结果，并正常交给填写。

    这段逻辑曾经把变量名写成 `structured[...]`（未定义），而它只在“结构化读不全、
    退回 OCR 几何法”这条分支上才会执行，所以单测和完整结构化实测都没碰到；
    直到把 exe 放回真实页面跑，日志里连续出现 “name 'structured' is not defined”
    才暴露出来。这里用假后端把那条分支钉住。
    """
    names = ("locate_fields_structured", "ocr_screen", "detect_input_boxes",
             "locate_fields", "_fill_located_fields", "_UIA_ROWS", "_UIA_SNAPSHOT",
             "current_environment", "get_active_window_rect", "_UIA_WINDOW_RECT")
    saved = {name: getattr(af, name) for name in names}
    seen = {}

    # 这条分支只在“浏览器（结构化模式）”下才会走；测试里固定住环境，
    # 否则结果会随跑测试时的前台窗口变化（例如前台是小程序就整段跳过）。
    af.current_environment = lambda: {"kind": af.ENV_BROWSER, "process": "msedge.exe",
                                      "label": "浏览器网页",
                                      "mode": af.ENV_MODE_STRUCTURED}
    af.get_active_window_rect = lambda: (0, 0, 1280, 800)
    af._UIA_WINDOW_RECT = (0, 0, 1280, 800)

    def fake_struct(values, learned):
        return {"qq": {"label": {"text": "QQ号", "x": 10, "y": 10, "w": 80, "h": 26,
                                 "conf": 90},
                       "box": (100, 120, 300, 44), "strategy": "UIA"}}, "uia"

    def fake_locate(ocr_items, learned, offset_xy=30, dup_dist=20,
                    detected_boxes=None, auto_detect=False, fields=None):
        return {"realname": {"label": {"text": "姓名", "x": 10, "y": 300, "w": 80,
                                       "h": 26, "conf": 90},
                             "box": (100, 360, 300, 44), "strategy": "OCR"}}

    def fake_fill(fields, values, order, boxes_baseline=0):
        seen["fields"] = dict(fields)
        seen["baseline"] = boxes_baseline
        return True, set(fields)

    try:
        af.locate_fields_structured = fake_struct
        af.ocr_screen = lambda: [item("姓名", 10, 300, 80), item("张三", 10, 350)]
        af.detect_input_boxes = lambda debug_return=False: [
            {"x": 10, "y": 350, "w": 300, "h": 44}]
        af.locate_fields = fake_locate
        af._fill_located_fields = fake_fill
        af._UIA_ROWS = []
        af._UIA_SNAPSHOT = []
        ok, filled = af.process_once({"qq": "123456789", "realname": "张三"}, 30, 20, {})
    finally:
        for name, value in saved.items():
            setattr(af, name, value)

    check("结构化不全时退回 OCR 不抛异常", ok is True, ok)
    check("OCR 兜底时结构化字段被并入",
          seen.get("fields", {}).get("qq", {}).get("strategy") == "UIA",
          list(seen.get("fields", {})))
    check("OCR 自己定位到的字段保留", "realname" in seen.get("fields", {}),
          list(seen.get("fields", {})))
    check("boxes_baseline 用几何框数量", seen.get("baseline") == 1, seen.get("baseline"))


def test_environment_detection():
    # 环境识别会去问“前台窗口是谁”，所以测试里把两个系统查询换成假值，
    # 否则结果取决于跑测试时最前面是哪个窗口（本机就出现过时通时不通）。
    saved = (af.window_process_name, af.window_class_name, dict(af._ENV_CACHE))
    try:
        af.window_process_name = lambda hwnd: "explorer.exe"
        af.window_class_name = lambda hwnd: "CabinetWClass"
        af._ENV_CACHE.update({"hwnd": None, "info": None})
        info = af.detect_target_environment(0)
        check("环境识别：返回四要素",
              all(key in info for key in ("kind", "label", "mode", "process")), info)
        check("环境识别：未知窗口回落结构化模式",
              info["mode"] == af.ENV_MODE_STRUCTURED, info)
        af._ENV_CACHE.update({"hwnd": None, "info": None})
        af.window_process_name = lambda hwnd: "wechatappex.exe"
        info = af.detect_target_environment(0)
        check("环境识别：小程序走 OCR 模式",
              info["mode"] == af.ENV_MODE_OCR_FIRST and info["kind"] == af.ENV_MINIPROGRAM,
              info)
        af._ENV_CACHE.update({"hwnd": None, "info": None})
        af.window_process_name = lambda hwnd: "msedge.exe"
        info = af.detect_target_environment(0)
        check("环境识别：Edge 走结构化模式",
              info["mode"] == af.ENV_MODE_STRUCTURED and info["kind"] == af.ENV_BROWSER,
              info)
    finally:
        af.window_process_name, af.window_class_name = saved[0], saved[1]
        af._ENV_CACHE.clear()
        af._ENV_CACHE.update(saved[2])
    check("环境识别：OCR 模式的中文说明",
          af.environment_mode_label({"mode": af.ENV_MODE_OCR_FIRST}) == "OCR 模式")
    # 直接验证分类表：不改动系统状态，只查表
    check("环境识别：微信容器走 OCR 模式",
          "wechatappex.exe" in af.MINIPROGRAM_PROCESSES)
    check("环境识别：Edge 属于浏览器", "msedge.exe" in af.BROWSER_PROCESSES)


def test_memory_hot_path():
    import tempfile
    env = {"kind": "miniprogram", "process": "wechatappex.exe",
           "mode": "ocr_first", "label": "微信小程序容器"}
    rect = (100, 200, 1100, 900)            # 1000 x 700 的窗口
    fields = {"qq": {"box": (600, 400, 800, 40)},
              "realname": {"box": (600, 500, 800, 40)}}
    values = {"qq": "10001", "realname": "张三"}
    tmp = os.path.join(tempfile.gettempdir(), "_af_mem_test.json")
    saved_file = af.FIELD_MEMORY_FILE
    try:
        af.FIELD_MEMORY_FILE = tmp
        af._MEMORY_CACHE["data"] = None
        if os.path.exists(tmp):
            os.remove(tmp)
        af.remember_field_boxes(env, rect, fields)
        got = af.locate_fields_from_memory(env, rect, values)
        check("记忆热路径：字段全部还原", set(got) == {"qq", "realname"}, list(got))
        check("记忆热路径：坐标按比例还原",
              abs(got["qq"]["box"][0] - 600) <= 2 and abs(got["qq"]["box"][1] - 400) <= 2,
              got["qq"]["box"])
        check("记忆热路径：多要一个字段时拒绝使用",
              af.locate_fields_from_memory(env, rect, {"qq": "1", "phone": "1"}) == {})
        check("记忆热路径：窗口尺寸变化过大时拒绝",
              af.locate_fields_from_memory(env, (0, 0, 1400, 900), values) == {})
        check("记忆热路径：浏览器环境不使用记忆",
              af.locate_fields_from_memory(dict(env, mode=af.ENV_MODE_STRUCTURED),
                                           rect, values) == {})
        af.forget_field_boxes(env, rect)
        check("记忆热路径：作废后不再命中",
              af.locate_fields_from_memory(env, rect, values) == {})
    finally:
        af.FIELD_MEMORY_FILE = saved_file
        af._MEMORY_CACHE["data"] = None
        if os.path.exists(tmp):
            os.remove(tmp)


def test_locator_prefers_cdp_port():
    """调试端口开着时，结构化定位必须先走 DevTools（不点鼠标、不碰剪贴板）。"""
    import auto_fill as af

    values = {"qq": "123456789", "realname": "张三"}
    saved = (af.cdp_available_port, af.cdp_locate_fields, af.uia_locate_fields,
             af._CDP_HINT_SHOWN[0])
    order = []

    def fake_port():
        return 9222

    def fake_cdp(vals, learned, hint=""):
        order.append("cdp")
        return {"qq": {"x": 1, "y": 2, "cdp": {"ws_url": "ws", "idx": 0}},
                "realname": {"x": 3, "y": 4, "cdp": {"ws_url": "ws", "idx": 1}}}, []

    def fake_uia(vals, learned, hwnd):
        order.append("uia")
        return {}, []

    try:
        af.cdp_available_port = fake_port
        af.cdp_locate_fields = fake_cdp
        af.uia_locate_fields = fake_uia
        fields, backend = af.locate_fields_structured(values, {})
        check("调试端口开着时选 DevTools", backend == "cdp", backend)
        check("没有先走 UIA", order == ["cdp"], order)

        af.cdp_available_port = lambda: 0
        order.clear()
        af.locate_fields_structured(values, {})
        check("端口没开时回落 UIA", order[:1] == ["uia"], order)
    finally:
        (af.cdp_available_port, af.cdp_locate_fields, af.uia_locate_fields) = saved[:3]
        af._CDP_HINT_SHOWN[0] = saved[3]


def test_force_ocr_mode():
    """勾了“表单是小程序形式”就必须跳过 UIA/DevTools，直接 OCR。"""
    saved = {"FORCE_OCR_MODE": af.FORCE_OCR_MODE,
             "window_process_name": af.window_process_name,
             "window_class_name": af.window_class_name,
             "locate_fields_structured": af.locate_fields_structured,
             "ocr_screen": af.ocr_screen,
             "env_cache": dict(af._ENV_CACHE)}
    struct_calls = []
    try:
        af._ENV_CACHE.clear()
        af.window_process_name = lambda hwnd: "msedge.exe"
        af.window_class_name = lambda hwnd: "Chrome_WidgetWin_1"

        af.FORCE_OCR_MODE = False
        af._ENV_CACHE.clear()
        check("默认：浏览器走结构化模式",
              af.current_environment()["mode"] == af.ENV_MODE_STRUCTURED)

        af.FORCE_OCR_MODE = True
        info = af.current_environment()
        check("勾选小程序：强制 OCR 模式", info["mode"] == af.ENV_MODE_OCR_FIRST, info)
        check("勾选小程序：标签标明手动指定", "手动指定" in info["label"], info["label"])
        check("勾选小程序：不声明支持结构化", info["supports_structured"] is False, info)

        def fake_struct(values, learned):
            struct_calls.append(1)
            return {}, ""

        af.locate_fields_structured = fake_struct
        af.ocr_screen = lambda: []
        af.process_once({"qq": "123456789"}, 30, 20, {})
        check("勾选小程序：process_once 不调用结构化定位", struct_calls == [], struct_calls)
    finally:
        af.FORCE_OCR_MODE = saved["FORCE_OCR_MODE"]
        af.window_process_name = saved["window_process_name"]
        af.window_class_name = saved["window_class_name"]
        af.locate_fields_structured = saved["locate_fields_structured"]
        af.ocr_screen = saved["ocr_screen"]
        af._ENV_CACHE.clear()
        af._ENV_CACHE.update(saved["env_cache"])


def test_batch_typing_default():
    """
    v1.1.8：默认就是后端直接键入，而且整串一次 SendInput 提交（不再逐字符 sleep）。

    这里只替换真正调用 SendInput 的那个函数，结构体仍用程序自己构建的，
    这样“一次调用投递 N 个事件”是真的被验证到，而不是靠 mock 假装。
    """
    check("默认直接键入（不碰剪贴板）", af.DIRECT_INPUT_ONLY is True, af.DIRECT_INPUT_ONLY)
    check("字符间隔默认 0", af.TYPE_INTERVAL == 0.0, af.TYPE_INTERVAL)

    api = af._send_input_api()
    if api is None:                       # 非 Windows 或 SendInput 不可用时跳过
        print("   （SendInput 不可用，跳过批量投递验证）")
        return
    INPUT, KB, _real = api
    calls = []

    def fake_send(count, pointer, size):
        calls.append((count, size))
        return count

    af._SEND_INPUT_CACHE["api"] = (INPUT, KB, fake_send)
    try:
        ok = af.type_text_unicode("13800001111", delay=0.0)
        check("整串键入返回成功", ok is True)
        check("只调用一次 SendInput", len(calls) == 1, calls)
        check("一次投递 22 个事件（11 字符 × 按下+抬起）",
              calls and calls[0][0] == 22, calls)
        # SendInput 的 cbSize 必须是「单个 INPUT 的大小」：传总字节数会被判 ERROR_INVALID_PARAMETER
        check("cbSize 传单个 INPUT 的大小",
              calls and calls[0][1] == ctypes.sizeof(INPUT), (calls, ctypes.sizeof(INPUT)))

        calls.clear()
        af.type_text_unicode("张三", delay=0.5)
        check("指定延时时退回逐字符投递", len(calls) == 4, calls)
    finally:
        af._SEND_INPUT_CACHE["api"] = api


def main():
    print("=" * 60)
    print("auto_fill 纯逻辑单元测试")
    print("=" * 60)
    for func in (test_normalize_text, test_match_exact, test_classify_label_word,
                 test_find_label_five_fields, test_used_words_not_reused,
                 test_duplicate_box_rejected, test_helpers, test_direct_input,
                 test_qq_long_label_with_hint, test_structured_locator,
                 test_process_once_fallback_merge, test_environment_detection,
                 test_memory_hot_path, test_locator_prefers_cdp_port, test_force_ocr_mode,
                 test_batch_typing_default):
        print("\n-- %s" % func.__name__)
        func()
    print("\n" + "=" * 60)
    print("通过 %d 项，失败 %d 项" % (len(_PASSED), len(_FAILED)))
    if _FAILED:
        print("失败项：" + "、".join(_FAILED))
        return 1
    print("全部通过。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
