"""CrossLens 로고. 모양을 한 번만 정의하고 화면용 SVG와 보고서용 PNG를 함께 만든다."""
import io
import math

from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

from config import SYMBOL

# 32x32 칸 안의 도형. a: 첫째 렌즈 색, b: 둘째 렌즈 색(강조). fill은 투명도, 없으면 선만 그린다.
SHAPES = {
    "blend": ("얇은 선과 겹친 면", [("leaf", 11, 11, 10, 6.2, "b"), ("box", 3, 3, 18, 18, 6.2, 0, "a", 0), ("box", 11, 11, 18, 18, 6.2, 0, "b", 0)]),
    "intersection": ("원안", [("box", 3, 3, 18, 18, 5.5, 0, "a", 0), ("box", 11, 11, 18, 18, 5.5, 0, "b", 0), ("dot", 16, 16, 2.6, "b")]),
    "soft": ("부드러운 교차", [("box", 3, 3, 18, 18, 7.5, 0, "a", 0), ("box", 11, 11, 18, 18, 7.5, 0, "b", 0), ("fill", 11, 11, 10, 10, 4, 0, "b", .35)]),
    "dynamic": ("기울인 교차", [("box", 3.5, 5.5, 18, 18, 5.5, -14, "a", .16), ("box", 10.5, 8.5, 18, 18, 5.5, 14, "b", .16), ("dot", 16, 16, 2.6, "b")]),
    "layered": ("겹친 렌즈", [("fill", 2.5, 4, 18.5, 18.5, 7.5, 0, "a", .55), ("fill", 11, 9.5, 18.5, 18.5, 7.5, 0, "b", .78)]),
    "focus": ("십자 초점", [("ring", 16, 16, 13, "a"), ("line", 7.5, 7.5, 24.5, 24.5, "a"), ("line", 7.5, 24.5, 24.5, 7.5, "b"), ("dot", 16, 16, 2.6, "b")]),
    "monogram": ("CL 머리글자", [("arc", 14, 16, 11.5, 48, 312, "a"), ("line", 17.5, 8.5, 17.5, 22, "b"), ("line", 17.5, 22, 28.5, 22, "b")]),
}
THICK = 1.8


def svg(kind=SYMBOL, a="currentColor", b="var(--hot)", thick=THICK):
    out, paint = [], {"a": a, "b": b}
    for name, *v in SHAPES[kind][1]:
        if name in ("box", "fill"):
            x, y, w, h, r, turn, ink, alpha = v
            spin = f' transform="rotate({turn} {x + w / 2} {y + h / 2})"' if turn else ""
            line = f' stroke="{paint[ink]}"' if name == "box" else ""
            fill = f'fill="{paint[ink]}" fill-opacity="{alpha}"' if alpha else 'fill="none"'
            out.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{r}" {fill}{line}{spin}/>')
        elif name == "dot":
            out.append(f'<circle cx="{v[0]}" cy="{v[1]}" r="{v[2]}" fill="{paint[v[3]]}"/>')
        elif name == "leaf":  # 두 렌즈가 겹친 자리. 왼쪽 위와 오른쪽 아래만 둥글다
            x, y, w, r, ink = v
            out.append(f'<path class="leaf" d="M{x + r} {y}H{x + w}V{y + w - r}A{r} {r} 0 0 1 {x + w - r} {y + w}H{x}V{y + r}A{r} {r} 0 0 1 {x + r} {y}Z" fill="{paint[ink]}"/>')
        elif name == "ring":
            out.append(f'<circle cx="{v[0]}" cy="{v[1]}" r="{v[2]}" fill="none" stroke="{paint[v[3]]}"/>')
        elif name == "line":
            out.append(f'<path d="M{v[0]} {v[1]}L{v[2]} {v[3]}" fill="none" stroke="{paint[v[4]]}"/>')
        elif name == "arc":
            cx, cy, r, start, end, ink = v
            p = [(cx + r * math.cos(math.radians(t)), cy + r * math.sin(math.radians(t))) for t in (start, end)]
            out.append(f'<path d="M{p[0][0]:.2f} {p[0][1]:.2f}A{r} {r} 0 1 1 {p[1][0]:.2f} {p[1][1]:.2f}" fill="none" stroke="{paint[ink]}"/>')
    return f'<svg class="symbol" viewBox="0 0 32 32" stroke-width="{thick}" stroke-linecap="round" aria-hidden="true">{"".join(out)}</svg>'


def png(a, b, size=256, kind=SYMBOL, back=None, thick=THICK):
    """투명 배경 PNG. 네 배로 크게 그린 뒤 줄여 가장자리를 매끈하게 한다."""
    k = size * 4 / 32
    full = Image.new("RGBA", (size * 4, size * 4), (0, 0, 0, 0))
    paint = {n: tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for n, c in (("a", a), ("b", b))}
    for name, *v in SHAPES[kind][1]:
        layer = Image.new("RGBA", full.size, (0, 0, 0, 0))
        d, w = ImageDraw.Draw(layer), round(thick * k)
        if name in ("box", "fill"):
            x, y, bw, bh, r, turn, ink, alpha = v
            half = thick / 2 if name == "box" else 0
            area = [t * k for t in (x - half, y - half, x + bw + half, y + bh + half)]
            d.rounded_rectangle(area, (r + half) * k, fill=(*paint[ink], round(alpha * 255)) if alpha else None,
                                outline=(*paint[ink], 255) if name == "box" else None, width=w if name == "box" else 0)
            if turn:
                layer = layer.rotate(-turn, Image.BICUBIC, center=((x + bw / 2) * k, (y + bh / 2) * k))
        elif name == "leaf":
            x, y, bw, r, ink = v
            d.rounded_rectangle([x * k, y * k, (x + bw) * k, (y + bw) * k], r * k, fill=(*paint[ink], 255), corners=(True, False, True, False))
        elif name == "dot":
            d.ellipse([(v[0] - v[2]) * k, (v[1] - v[2]) * k, (v[0] + v[2]) * k, (v[1] + v[2]) * k], fill=(*paint[v[3]], 255))
        else:
            half = thick / 2
            if name == "line":
                ends, ink = [(v[0], v[1]), (v[2], v[3])], v[4]
                d.line([(x * k, y * k) for x, y in ends], fill=(*paint[ink], 255), width=w)
            else:
                cx, cy, r = v[:3]
                start, end, ink = v[3:] if name == "arc" else (0, 360, v[3])
                d.arc([(cx - r - half) * k, (cy - r - half) * k, (cx + r + half) * k, (cy + r + half) * k], start, end, fill=(*paint[ink], 255), width=w)
                ends = [(cx + r * math.cos(math.radians(t)), cy + r * math.sin(math.radians(t))) for t in (start, end)]
            for x, y in ends:  # 둥근 끝
                d.ellipse([(x - half) * k, (y - half) * k, (x + half) * k, (y + half) * k], fill=(*paint[ink], 255))
        full = Image.alpha_composite(full, layer)
    if back:
        base = Image.new("RGBA", full.size, (0, 0, 0, 0))
        ImageDraw.Draw(base).rounded_rectangle([0, 0, *full.size], full.width * .22, fill=back)
        small = full.resize((round(full.width * .74),) * 2, Image.LANCZOS)
        base.alpha_composite(small, ((full.width - small.width) // 2,) * 2)
        full = base
    out = io.BytesIO()
    full.resize((size, size), Image.LANCZOS).save(out, "PNG")
    return out.getvalue()


FONT = Path(__file__).resolve().parent / "data" / "fonts" / "Outfit.ttf"  # Outfit 글꼴(SIL Open Font License)


@lru_cache(maxsize=32)
def wordmark(ink, accent, height=96):
    """로고 글씨 그림(PNG)과 가로세로 비율. Cross는 가늘게, Lens는 굵게 포인트 색으로 쓴다. 화면의 로고와 같은 모양이다."""
    size, parts, x = round(height * .8), [], 0
    for word, weight, color in (("Cross", 300, ink), ("Lens", 700, accent)):
        font = ImageFont.truetype(str(FONT), size)
        font.set_variation_by_axes([weight])
        parts.append((word, font, color, x))
        x += font.getlength(word)
    image = Image.new("RGBA", (round(x) + 4, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for word, font, color, at in parts:
        draw.text((at + 1, height * .82), word, font=font, fill=color, anchor="ls")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue(), image.width / image.height


@lru_cache(maxsize=32)
def label(text, color, height=96, weight=600, track=.14):
    """자간을 넓힌 영문 대문자 그림(PNG)과 가로세로 비율. 리포트 표지의 'TREND REPORT'에 쓴다. 로고와 같은 글꼴이다."""
    size = round(height * .78)
    font = ImageFont.truetype(str(FONT), size)
    font.set_variation_by_axes([weight])
    gap, x, spots = size * track, 0, []
    for ch in text:
        spots.append((ch, x))
        x += font.getlength(ch) + gap
    image = Image.new("RGBA", (round(x - gap) + 4, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for ch, at in spots:
        draw.text((at + 1, height * .82), ch, font=font, fill=color, anchor="ls")
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue(), image.width / image.height


def save_icon(path):
    """브라우저 탭과 바탕화면 아이콘. 작은 크기일수록 선을 굵게 그린다. 실행: python symbols.py"""
    sizes = [(16, 3.4), (24, 3), (32, 2.8), (48, 2.6), (256, 2.4)]
    images = [Image.open(io.BytesIO(png("#EDF5FB", "#69E8CA", n, back="#0C1425", thick=t))) for n, t in sizes]
    images[-1].save(path, sizes=[(n, n) for n, _ in sizes], append_images=images[:-1])


if __name__ == "__main__":
    from config import BASE
    save_icon(BASE / "web" / "icon.ico")
