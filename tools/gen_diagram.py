"""生成 README 用的原理示意图（docs/原理图.png）。"""
import os
from PIL import Image, ImageDraw, ImageFont

W, H = 1600, 940
BG = (250, 251, 253)
INK = (32, 41, 56)
MUTED = (108, 120, 138)
ACCENT = (47, 107, 237)
CARD = (255, 255, 255)
EDGE = (211, 219, 232)
FILL_SOFT = (238, 243, 255)
WARN = (232, 145, 42)
GREEN = (34, 150, 96)

FONT = "C:/Windows/Fonts/msyh.ttc"


def f(size, bold=False):
    idx = 1 if bold else 0
    return ImageFont.truetype(FONT, size, index=idx)


img = Image.new("RGB", (W, H), BG)
d = ImageDraw.Draw(img)


def text_center(box, s, font, fill=INK):
    x0, y0, x1, y1 = box
    b = d.textbbox((0, 0), s, font=font)
    d.text(((x0 + x1 - (b[2] - b[0])) / 2, (y0 + y1 - (b[3] - b[1])) / 2 - b[1]), s, font=font, fill=fill)


def card(box, title, sub="", fill=CARD, edge=EDGE, title_font=None, sub_font=None, radius=18):
    d.rounded_rectangle(box, radius=radius, fill=fill, outline=edge, width=2)
    x0, y0, x1, y1 = box
    tf = title_font or f(26, True)
    if sub:
        sb = d.textbbox((0, 0), sub, font=sub_font or f(19))
        sh = sb[3] - sb[1]
        tb = d.textbbox((0, 0), title, font=tf)
        th = tb[3] - tb[1]
        total = th + 10 + sh
        ty = y0 + (y1 - y0 - total) / 2
        d.text(((x0 + x1 - (tb[2] - tb[0])) / 2, ty - tb[1]), title, font=tf, fill=INK)
        d.text(((x0 + x1 - (sb[2] - sb[0])) / 2, ty + th + 10 - sb[1]), sub, font=sub_font or f(19), fill=MUTED)
    else:
        text_center(box, title, tf)


def arrow(x0, y0, x1, y1, color=MUTED, width=3):
    d.line([(x0, y0), (x1, y1)], fill=color, width=width)
    import math
    ang = math.atan2(y1 - y0, x1 - x0)
    L = 14
    for s in (0.45, -0.45):
        d.line([(x1, y1), (x1 - L * math.cos(ang - s), y1 - L * math.sin(ang - s))], fill=color, width=width)


# 标题
d.text((60, 40), "收集表自动填写工具 · 工作流程", font=f(40, True), fill=INK)
d.text((62, 96), "定位靠三套手段逐级降级，写入靠系统输入队列，写完一定回读校验", font=f(20), fill=MUTED)

# 第一行
y1 = 170
card((60, y1, 330, y1 + 110), "启动程序", "界面或 --cli", fill=CARD)
arrow(330, y1 + 55, 390, y1 + 55)
card((390, y1, 690, y1 + 110), "运行环境自检", "依赖 / OCR / 输入接口", fill=FILL_SOFT, edge=ACCENT)
arrow(690, y1 + 55, 750, y1 + 55)
card((750, y1, 1050, y1 + 110), "识别窗口环境", "浏览器 / 小程序 / 原生", fill=CARD)
arrow(1050, y1 + 55, 1110, y1 + 55)
card((1110, y1, 1540, y1 + 110), "决定定位策略", "浏览器优先结构化，其余走截图", fill=CARD)

# 第二行：三级定位
y2 = 360
d.rounded_rectangle((60, y2, 1540, y2 + 210), radius=22, fill=CARD, outline=EDGE, width=2)
d.text((90, y2 + 24), "输入框定位：三级瀑布", font=f(28, True), fill=INK)
d.text((90, y2 + 66), "前一级拿不到字段才进入下一级，成功即停", font=f(19), fill=MUTED)

chips = [
    ("① UI Automation", "直接读取控件名与矩形", 90, 600, ACCENT),
    ("② DevTools 协议", "需浏览器开启调试端口", 710, 530, GREEN),
    ("③ OCR 几何法", "截图认标签，按几何估位置", 1260, 260, WARN),
]
for label, sub, x, w, color in chips:
    box = (x, y2 + 108, x + w, y2 + 186)
    d.rounded_rectangle(box, radius=14, fill=(255, 255, 255), outline=color, width=2)
    d.text((x + 18, y2 + 118), label, font=f(22, True), fill=color)
    d.text((x + 18, y2 + 152), sub, font=f(18), fill=MUTED)
arrow(690, y2 + 147, 706, y2 + 147, color=MUTED)
arrow(1240, y2 + 147, 1256, y2 + 147, color=MUTED)

# 第三行：写入与校验
y3 = 630
card((60, y3, 420, y3 + 120), "后端键入 SendInput", "不点鼠标、不碰剪贴板", fill=FILL_SOFT, edge=ACCENT)
arrow(420, y3 + 60, 480, y3 + 60)
card((480, y3, 840, y3 + 120), "回读校验", "控件值 / 剪贴板 / OCR", fill=CARD)
arrow(840, y3 + 60, 900, y3 + 60)
card((900, y3, 1240, y3 + 120), "补漏扫描", "最多三轮，缺哪补哪", fill=CARD)
arrow(1240, y3 + 60, 1300, y3 + 60)
card((1300, y3, 1540, y3 + 120), "点击提交", "找不到则提示手动", fill=CARD)

# 底部说明
d.rounded_rectangle((60, 800, 1540, 880), radius=16, fill=(246, 247, 250), outline=EDGE, width=1)
d.text((86, 818), "学习记忆：模糊匹配成功的新标签写入 learned_labels.txt，下次直接作为精确候选参与匹配。",
       font=f(19), fill=MUTED)

root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
out = os.path.join(root, "docs", "workflow.png")
img.save(out, "PNG", optimize=True)
print(out)