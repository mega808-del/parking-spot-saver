"""Parking Spot Saver 아이콘 생성 (P 파킹 배지 + 차량 옆모습 실루엣).

- icons/icon.svg              : 벡터 원본
- icons/icon-192.png          : 192x192 (manifest any)
- icons/icon-512.png          : 512x512 (manifest any)
- icons/icon-maskable-512.png : 안전 영역 80% 안에 축소 배치
- icons/apple-touch-icon.png  : 180x180 풀블리드
- icons/favicon-32.png        : 32x32 풀블리드

PNG와 SVG가 같은 좌표 목록에서 나오도록 함께 만든다.
사용법: python3 tools/make_icons.py
"""
import math
import os
from PIL import Image, ImageDraw, ImageFilter

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "icons")
SS = 4  # 슈퍼샘플링

NAVY_TOP = (34, 62, 138)   # #223E8A
NAVY_MID = (22, 41, 94)    # #16295E
NAVY_BOT = (10, 19, 42)    # #0A132A
AMBER = (255, 194, 75)     # #FFC24B
AMBER_HEX = "#FFC24B"
WHITE = (255, 255, 255)
GLASS = (19, 34, 74)       # #13224A 창문
TIRE = (10, 18, 38)        # 타이어


def lerp(a, b, t):
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def arc(cx, cy, r, a0, a1, steps=10):
    pts = []
    for s in range(steps + 1):
        a = math.radians(a0 + (a1 - a0) * s / steps)
        pts.append((cx + r * math.cos(a), cy - r * math.sin(a)))
    return pts


# ── P 외곽선 (파킹 배지) ──────────────────────────────────────────────
P_OUTLINE = (
    [(148, 280), (148, 100)]
    + arc(174, 100, 26, 180, 90)            # 좌상단
    + [(272, 74)]
    + arc(272, 152, 78, 90, -90)            # 오른쪽 반원
    + [(248, 230)]
    + arc(248, 200, 30, -90, -180)          # 안쪽 오목
    + [(218, 280)]
    + arc(192, 280, 26, 0, -90)             # 우하단
    + [(174, 306)]
    + arc(174, 280, 26, 270, 180)           # 좌하단
)


def rrect_pts(x0, y0, x1, y1, r, steps=8):
    return ([(x0 + r, y0), (x1 - r, y0)]
            + arc(x1 - r, y0 + r, r, 90, 0, steps)
            + arc(x1 - r, y1 - r, r, 0, -90, steps)
            + arc(x0 + r, y1 - r, r, -90, -180, steps)
            + arc(x0 + r, y0 + r, r, 180, 90, steps))


P_COUNTER = rrect_pts(226, 112, 278, 198, 30)

# ── 차량 옆모습 (왼쪽이 앞) ───────────────────────────────────────────
CAR_BODY = [(82, 356), (94, 337), (156, 329), (199, 272), (295, 266),
            (351, 329), (414, 337), (426, 356), (424, 388), (84, 388)]
CAR_WINDOW = [(214, 288), (290, 283), (328, 324), (198, 328)]
WHEELS = [(162, 378, 37), (352, 378, 37)]


def rounded_polygon(points, radius, steps=12):
    """꼭짓점을 반지름 radius로 둥글린 다각형 점 목록."""
    n = len(points)
    out = []
    for i in range(n):
        p_prev, p, p_next = points[(i - 1) % n], points[i], points[(i + 1) % n]
        v1 = (p_prev[0] - p[0], p_prev[1] - p[1])
        v2 = (p_next[0] - p[0], p_next[1] - p[1])
        l1 = math.hypot(*v1) or 1
        l2 = math.hypot(*v2) or 1
        r = min(radius, l1 / 2, l2 / 2)
        a = (p[0] + v1[0] / l1 * r, p[1] + v1[1] / l1 * r)
        b = (p[0] + v2[0] / l2 * r, p[1] + v2[1] / l2 * r)
        for s in range(steps + 1):
            t = s / steps
            out.append(((1 - t) ** 2 * a[0] + 2 * (1 - t) * t * p[0] + t ** 2 * b[0],
                        (1 - t) ** 2 * a[1] + 2 * (1 - t) * t * p[1] + t ** 2 * b[1]))
    return out


CAR_BODY_R = rounded_polygon(CAR_BODY, 11)
CAR_WINDOW_R = rounded_polygon(CAR_WINDOW, 11)


def draw_base(S):
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    grad = Image.new("RGB", (1, S))
    px = grad.load()
    for y in range(S):
        t = y / (S - 1)
        px[0, y] = lerp(NAVY_TOP, NAVY_MID, t / 0.55) if t < 0.55 else lerp(NAVY_MID, NAVY_BOT, (t - 0.55) / 0.45)
    img.paste(grad.resize((S, S)), (0, 0))
    glow = Image.new("L", (S, S), 0)
    ImageDraw.Draw(glow).ellipse([int(-S * 0.3), int(-S * 0.4), int(S * 0.9), int(S * 0.8)], fill=190)
    glow = glow.filter(ImageFilter.GaussianBlur(S * 0.10))
    img.paste(Image.new("RGBA", (S, S), (130, 165, 255, 255)), (0, 0), glow.point(lambda v: int(v * 0.32)))
    return img


def content_layer(size, p_only=False):
    S = size * SS
    layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    k = S / 512.0
    sc = lambda pts: [(x * k, y * k) for (x, y) in pts]

    # P: 외곽선 채우고 카운터(구멍)는 따로 뺀다
    d.polygon(sc(P_OUTLINE), fill=WHITE)
    d.polygon(sc(P_COUNTER), fill=(0, 0, 0, 0))
    if p_only:
        # 작은 파비콘: 차량 없이 P만, 화면 가운데로 키워 선명하게
        ink = layer.getbbox()
        if not ink:
            return layer
        crop = layer.crop(ink)
        target = int(S * 0.72)
        crop = crop.resize((target, int(crop.height * target / crop.width)), Image.LANCZOS)
        out = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        out.paste(crop, ((S - crop.width) // 2, (S - crop.height) // 2), crop)
        return out
    # 차량: 본체 → 창문 → 바퀴
    d.polygon(sc(CAR_BODY_R), fill=AMBER)
    d.polygon(sc(CAR_WINDOW_R), fill=GLASS)
    for cx, cy, r in WHEELS:
        d.ellipse([((cx - r) * k, (cy - r) * k), ((cx + r) * k, (cy + r) * k)], fill=AMBER)
        ri = r - 5
        d.ellipse([((cx - ri) * k, (cy - ri) * k), ((cx + ri) * k, (cy + ri) * k)], fill=TIRE)
        rh = 11
        d.ellipse([((cx - rh) * k, (cy - rh) * k), ((cx + rh) * k, (cy + rh) * k)], fill=AMBER)
    return layer


def make_icon(size, rounded=True, content_scale=1.0, p_only=False):
    S = size * SS
    img = draw_base(S)
    layer = content_layer(size, p_only=p_only)
    if content_scale != 1.0:
        inner = int(S * content_scale)
        small = layer.resize((inner, inner), Image.LANCZOS)
        layer = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        layer.paste(small, ((S - inner) // 2, (S - inner) // 2), small)
    img = Image.alpha_composite(img, layer)
    if rounded:
        mask = Image.new("L", (S, S), 0)
        ImageDraw.Draw(mask).rounded_rectangle([0, 0, S - 1, S - 1], radius=int(S * 0.225), fill=255)
        img.putalpha(mask)
    return img.resize((size, size), Image.LANCZOS)


def path_d(points):
    out = "M" + " L".join("%.1f %.1f" % (x, y) for (x, y) in points) + " Z"
    return " ".join(out.split())


def build_svg():
    wheels_png = []
    for cx, cy, r in WHEELS:
        wheels_png.append('<circle cx="%d" cy="%d" r="%d" fill="%s"/>' % (cx, cy, r, AMBER_HEX))
        wheels_png.append('<circle cx="%d" cy="%d" r="%d" fill="#0A1226"/>' % (cx, cy, r - 5))
        wheels_png.append('<circle cx="%d" cy="%d" r="11" fill="%s"/>' % (cx, cy, AMBER_HEX))
    return """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512" role="img" aria-label="주차 위치 저장 아이콘: 파킹 P 배지와 자동차">
  <title>Parking Spot Saver</title>
  <defs>
    <linearGradient id="bg" gradientUnits="userSpaceOnUse" x1="0" y1="0" x2="0" y2="512">
      <stop offset="0" stop-color="#223E8A"/>
      <stop offset="0.55" stop-color="#16295E"/>
      <stop offset="1" stop-color="#0A132A"/>
    </linearGradient>
    <radialGradient id="glow" cx="0.3" cy="0.1" r="0.8">
      <stop offset="0" stop-color="#82A5FF" stop-opacity="0.32"/>
      <stop offset="1" stop-color="#82A5FF" stop-opacity="0"/>
    </radialGradient>
    <clipPath id="squircle">
      <rect width="512" height="512" rx="115" ry="115"/>
    </clipPath>
  </defs>
  <g clip-path="url(#squircle)">
    <rect width="512" height="512" fill="url(#bg)"/>
    <rect width="512" height="512" fill="url(#glow)"/>
    <path d="%s" fill="#FFFFFF" fill-rule="evenodd"/>
    <path d="%s" fill="%s"/>
    <path d="%s" fill="#13224A"/>
    %s
  </g>
</svg>
""" % (path_d(P_OUTLINE) + " " + path_d(P_COUNTER), path_d(CAR_BODY_R), AMBER_HEX,
       path_d(CAR_WINDOW_R), "\n    ".join(wheels_png))


def main():
    os.makedirs(OUT, exist_ok=True)
    make_icon(512).save(os.path.join(OUT, "icon-512.png"))
    make_icon(192).save(os.path.join(OUT, "icon-192.png"))
    make_icon(512, rounded=False, content_scale=0.80).save(os.path.join(OUT, "icon-maskable-512.png"))
    make_icon(180, rounded=False, content_scale=0.90).save(os.path.join(OUT, "apple-touch-icon.png"))
    make_icon(32, rounded=False, p_only=True).save(os.path.join(OUT, "favicon-32.png"))
    make_icon(96, rounded=True, p_only=True).save(os.path.join(OUT, "favicon-96.png"))
    with open(os.path.join(OUT, "icon.svg"), "w", encoding="utf-8") as f:
        f.write(build_svg())
    for name in ("icon.svg", "icon-192.png", "icon-512.png", "icon-maskable-512.png",
                 "apple-touch-icon.png", "favicon-32.png"):
        print(name, os.path.getsize(os.path.join(OUT, name)), "bytes")


if __name__ == "__main__":
    main()
