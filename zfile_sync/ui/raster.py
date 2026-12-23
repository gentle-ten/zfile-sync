"""将 Canvas 路径按像素覆盖率绘制成透明 PNG，供 Windows 和原生图层回退使用。"""

import math
import struct
import zlib
from functools import lru_cache


# 每个像素取 4×4 个样本，保留细线与圆角的部分覆盖。
SAMPLES = 4


def ellipse(x0, y0, x1, y1, start=0, extent=360):
    rx, ry = (x1 - x0) / 2, (y1 - y0) / 2
    steps = max(2, math.ceil(abs(extent) / 8))
    angles = [math.radians(start + extent * index / steps) for index in range(steps + 1)]
    return [(x0 + rx * (1 + math.cos(a)), y0 + ry * (1 - math.sin(a))) for a in angles]


def smooth_polygon(points):
    """沿用 Tk 平滑多边形的二次曲线，重复控制点可保留直边。"""
    result = []
    for index, (x, y) in enumerate(points):
        px, py = points[index - 1]
        nx, ny = points[(index + 1) % len(points)]
        for step in range(6):
            t = step / 6
            a, b = (1 - t) ** 2 / 2, t ** 2 / 2
            result.append((px * a + x * (1 - a - b) + nx * b, py * a + y * (1 - a - b) + ny * b))
    return result


def stroke(points, width, dash=(), *, caps=True, closed=False):
    """把描边变为填充区域。每段保留圆角，虚线间隔按路径长度连续计算。"""
    radius = width / 2
    if dash:
        dash = dash * (2 if len(dash) % 2 else 1)
        index, remaining = 0, dash[0]
    pairs = zip(points, (*points[1:], points[0]) if closed else points[1:])
    for (x, y), (ex, ey) in pairs:
        length = math.hypot(ex - x, ey - y)
        if not length:
            continue
        ux, uy = (ex - x) / length, (ey - y) / length
        dx, dy = -uy * radius, ux * radius
        offset = 0
        while offset < length:
            part = min(length - offset, remaining) if dash else length
            if not dash or index % 2 == 0:
                ax, ay = x + ux * offset, y + uy * offset
                bx, by = ax + ux * part, ay + uy * part
                yield [(ax + dx, ay + dy), (bx + dx, by + dy), (bx - dx, by - dy), (ax - dx, ay - dy)]
            offset += part
            if dash:
                remaining -= part
                if remaining <= 1e-9:
                    index = (index + 1) % len(dash)
                    remaining = dash[index]
    if not dash:
        for x, y in points if caps or closed else points[1:-1]:
            yield ellipse(x - radius, y - radius, x + radius, y + radius)


def _scan_polygon(points, color, rows, width):
    """逐行记录覆盖区间，只遍历图形占用的采样行。"""
    edges = zip(points, (*points[1:], points[0]))
    crossings = {}
    for (x0, y0), (x1, y1) in edges:
        if y0 == y1:
            continue
        first, last = sorted((y0, y1))
        slope = (x1 - x0) / (y1 - y0)
        for row in range(max(0, math.ceil(first * SAMPLES - .5)),
                         min(len(rows), math.ceil(last * SAMPLES - .5))):
            x = x0 + ((row + .5) / SAMPLES - y0) * slope
            crossings.setdefault(row, []).append(min(width, max(0, math.ceil(x * SAMPLES - .5))))
    for row, xs in crossings.items():
        xs.sort()
        rows[row].extend((left, right, color) for left, right in zip(xs[::2], xs[1::2]) if left < right)


def _pixel(samples, x, palette):
    colors = [palette[index] for row in samples for index in row[x:x + SAMPLES] if index]
    if not colors:
        return b"\0" * 4
    rgb = (round(sum(channel) / len(colors)) for channel in zip(*colors))
    return bytes((*rgb, round(255 * len(colors) / SAMPLES ** 2)))


@lru_cache(maxsize=128)
def render_png(width, height, shapes):
    """按图层顺序合成采样点。大面积纯色按区间写入，避免整块卡片逐像素计算。"""
    palette = [None]
    rows = [[] for _ in range(height * SAMPLES)]
    sample_width = width * SAMPLES
    for points, color in shapes:
        if color not in palette:
            palette.append(color)
        _scan_polygon(points, palette.index(color), rows, sample_width)

    output = bytearray()
    row_cache = {}
    for y in range(0, len(rows), SAMPLES):
        ranges = tuple(tuple(row) for row in rows[y:y + SAMPLES])
        pixels = row_cache.get(ranges)
        if pixels is None:
            samples, breaks = [], {0, width}
            for spans in ranges:
                sample_row = bytearray(sample_width)
                for left, right, color in spans:
                    sample_row[left:right] = bytes((color,)) * (right - left)
                    for edge in (left, right):
                        breaks.update((edge // SAMPLES, (edge + SAMPLES - 1) // SAMPLES))
                samples.append(sample_row)
            breaks = sorted(breaks)
            pixels = b"\0" + b"".join(_pixel(samples, left * SAMPLES, palette) * (right - left)
                                       for left, right in zip(breaks, breaks[1:]))
            row_cache[ranges] = pixels
        output.extend(pixels)

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(output, 1)) + chunk(b"IEND", b"")
