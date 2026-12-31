# VideoDL - 多平台视频解析下载器
# Copyright (c) 2027 Aidan-996. 以 MIT 许可证发布,详见仓库根目录的 LICENSE。

"""生成项目标志 static/logo.svg:线框圆环面(torus)的静态版本。

用法:  python tools/make_logo.py
页眉里的动态版本由 static/logo.js 用同样的几何与配色实时绘制。
"""
import math
from pathlib import Path

R, r = 1.0, 0.46            # 主环半径 / 管半径
TILT = math.radians(60)     # 俯视倾角
SPIN = math.radians(18)     # 初始自转角(只决定网格线的位置)
F = 3.6                     # 透视焦距
SIZE, CX, CY, SCALE = 128, 64, 67, 39.5
U_N, V_N = 26, 10           # 截面圆圈数 / 纬线圈数
U_PTS, V_PTS = 28, 84       # 每条线的采样点数

STARS = [(18, 22, 0.9, 0.7), (108, 28, 0.7, 0.5), (26, 104, 0.8, 0.6), (112, 98, 1.0, 0.75), (70, 13, 0.6, 0.45)]


def torus_point(u: float, v: float):
    """u: 绕主环的角度, v: 绕管的角度; y 为环轴方向。"""
    return ((R + r * math.cos(v)) * math.cos(u), r * math.sin(v), (R + r * math.cos(v)) * math.sin(u))


def project(p):
    x, y, z = p
    y1 = y * math.cos(TILT) - z * math.sin(TILT)
    z1 = y * math.sin(TILT) + z * math.cos(TILT)
    s = F / (F - z1)
    return CX + x * s * SCALE, CY - y1 * s * SCALE, z1


def circle(fixed, count, around_u: bool):
    pts = []
    for i in range(count + 1):
        t = 2 * math.pi * i / count
        pts.append(project(torus_point(t, fixed) if around_u else torus_point(fixed, t)))
    return pts


def main():
    buckets = [[], [], []]   # 远 / 中 / 近,透明度不同
    rings = [circle(2 * math.pi * i / V_N, V_PTS, True) for i in range(V_N)]
    rings += [circle(SPIN + 2 * math.pi * i / U_N, U_PTS, False) for i in range(U_N)]
    for pts in rings:
        for (x1, y1, z1), (x2, y2, z2) in zip(pts, pts[1:]):
            d = (z1 + z2) / 2
            idx = 0 if d < -0.45 else 1 if d < 0.45 else 2
            buckets[idx].append(f"M{x1:.1f} {y1:.1f}L{x2:.1f} {y2:.1f}")

    opacity = (0.32, 0.66, 1.0)
    groups = "\n    ".join(
        f'<path opacity="{o}" d="{"".join(seg)}"/>' for o, seg in zip(opacity, buckets)
    )
    stars = "".join(f'<circle cx="{x}" cy="{y}" r="{rr}" fill="#fff" opacity="{o}"/>' for x, y, rr, o in STARS)
    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {SIZE} {SIZE}">
<!-- VideoDL logo · Copyright (c) 2027 Aidan-996 · MIT License -->
<defs>
<linearGradient id="bg" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#1b4b70"/><stop offset="1" stop-color="#0a2136"/></linearGradient>
<radialGradient id="glow" cx="50%" cy="56%" r="50%"><stop offset="0" stop-color="#2dd4bf" stop-opacity=".3"/><stop offset="1" stop-color="#2dd4bf" stop-opacity="0"/></radialGradient>
<linearGradient id="wire" x1="0" y1="0" x2=".12" y2="1"><stop offset="0" stop-color="#f8c88e"/><stop offset=".5" stop-color="#7cf0dc"/><stop offset="1" stop-color="#f8c88e"/></linearGradient>
</defs>
<rect width="{SIZE}" height="{SIZE}" rx="28" fill="url(#bg)"/>
<rect width="{SIZE}" height="{SIZE}" rx="28" fill="url(#glow)"/>
{stars}
<g fill="none" stroke="url(#wire)" stroke-width="1.2" stroke-linecap="round" stroke-linejoin="round">
    {groups}
</g>
</svg>
"""
    out = Path(__file__).resolve().parent.parent / "static" / "logo.svg"
    out.write_text(svg, encoding="utf-8")
    print(f"wrote {out} ({out.stat().st_size // 1024} KB)")


if __name__ == "__main__":
    main()
