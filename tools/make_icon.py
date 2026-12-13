# -*- coding: utf-8 -*-
import os
import sys
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

"""生成 auto_fill 的图标 auto_fill.ico（白底圆角 + 蓝色表单 + 绿色对勾）"""
from PIL import Image, ImageDraw, ImageFont
import os

SIZE = 256
img = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
d = ImageDraw.Draw(img)

# 圆角底：腾讯文档蓝
d.rounded_rectangle([8, 8, SIZE - 8, SIZE - 8], radius=48, fill=(0, 110, 220))

# 表单纸张
d.rounded_rectangle([46, 38, SIZE - 46, SIZE - 38], radius=16, fill=(255, 255, 255))

# 三条输入行
for i, y in enumerate((78, 118, 158)):
    d.rounded_rectangle([66, y, SIZE - 66 - i * 18, y + 16], radius=8, fill=(210, 224, 240))

# 绿色对勾
d.line([(78, 196), (112, 226), (182, 150)], fill=(24, 170, 80), width=20, joint="curve")

out = os.path.join(ROOT, "auto_fill.ico")
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("已生成图标：%s （%d 字节）" % (out, os.path.getsize(out)))
