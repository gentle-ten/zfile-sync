"""圆角、混色与圆角位图底板等底层绘制辅助。"""

import math
import tkinter as tk
from functools import lru_cache


def blend_color(color, target, ratio):
    """按比例把颜色混向目标色；Canvas 没有 alpha，用近色分层模拟半透明。"""
    ratio = max(0.0, min(1.0, ratio))
    values = [
        int(color[index:index + 2], 16) * (1 - ratio) + int(target[index:index + 2], 16) * ratio
        for index in (1, 3, 5)
    ]
    return "#" + "".join(f"{round(value):02x}" for value in values)


def rounded_points(width, height, margin, radius, top=0):
    """按圆弧生成四角，避免不同 Tk 版本的平滑插值改变实际半径。"""
    radius = max(1.0, min(radius, (width - 2 * margin) / 2, (height - top - 2 * margin) / 2))
    left, right = margin + radius, width - margin - radius
    upper, lower = top + margin + radius, height - margin - radius
    points = []
    for cx, cy, start in ((right, upper, -90), (right, lower, 0), (left, lower, 90), (left, upper, 180)):
        for angle in range(start, start + 91, 10):
            rad = math.radians(angle)
            points.extend((cx + radius * math.cos(rad), cy + radius * math.sin(rad)))
    return points


@lru_cache(maxsize=1024)
def _corner_coverage(x, y, radius):
    """同半径的四个角和各个按钮状态共用采样结果，避免启动时逐张重复计算。"""
    inner = outer = 0
    for sy in range(8):
        for sx in range(8):
            distance = (radius - x - (sx + 0.5) / 8) ** 2 + (radius - y - (sy + 0.5) / 8) ** 2
            outer += distance <= radius ** 2
            inner += distance <= (radius - 1) ** 2
    return inner, outer - inner, 64 - outer


def _rounded_image(master, fill, border, background, height=26, radius=10, gradient=None):
    """只对圆角做 8×8 边缘采样，直边与内部直接填色。"""
    size = 26
    # 九宫格中间至少保留一个像素供主题平铺，否则输入框中间会透出系统灰底。
    height = max(height, radius * 2 + 1)
    palette = [tuple(int(color[index:index + 2], 16) for index in (1, 3, 5))
               for color in (fill, border, background)]
    rows = []
    for y in range(height):
        if gradient:
            fill = blend_color(*gradient, y / (height - 1))
            palette[0] = tuple(int(fill[index:index + 2], 16) for index in (1, 3, 5))
        row = []
        for x in range(size):
            dx, dy = min(x, size - 1 - x), min(y, height - 1 - y)
            if dx >= radius or dy >= radius:
                row.append(border if dx == 0 or dy == 0 else fill)
                continue
            weights = _corner_coverage(dx, dy, radius)
            channels = [sum(value * weight for value, weight in zip(channel, weights)) for channel in zip(*palette)]
            row.append("#" + "".join(f"{round(value / 64):02x}" for value in channels))
        rows.append("{" + " ".join(row) + "}")
    photo = tk.PhotoImage(master=master, width=size, height=height)
    photo.put(" ".join(rows))
    return photo


def _gradient_tile(master, size, radius, start, end, background):
    """对角渐变的圆角方块；边缘按 8×8 采样抗锯齿，用作品牌图标底板。"""
    top = [int(start[index:index + 2], 16) for index in (1, 3, 5)]
    bottom = [int(end[index:index + 2], 16) for index in (1, 3, 5)]
    back = [int(background[index:index + 2], 16) for index in (1, 3, 5)]
    rows = []
    for y in range(size):
        row = []
        for x in range(size):
            ratio = (x + y) / max(1, 2 * (size - 1))
            color = [top[index] + (bottom[index] - top[index]) * ratio for index in range(3)]
            dx, dy = min(x, size - 1 - x), min(y, size - 1 - y)
            coverage = 1 if dx >= radius or dy >= radius else 1 - _corner_coverage(dx, dy, radius)[2] / 64
            row.append("#" + "".join(
                f"{round(color[index] * coverage + back[index] * (1 - coverage)):02x}" for index in range(3)
            ))
        rows.append("{" + " ".join(row) + "}")
    photo = tk.PhotoImage(master=master, width=size, height=size)
    photo.put(" ".join(rows))
    return photo


