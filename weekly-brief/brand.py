"""회사 로고에서 대표 색을 찾고, 보고서에 쓸 색 묶음을 만든다."""
import base64
import colorsys
import io
import re

from PIL import Image, ImageChops

from config import THEMES

MAX_BYTES = 3 * 1024 * 1024


class BrandError(Exception):
    pass


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5))


def hexa(values):
    return "#" + "".join(f"{round(v):02X}" for v in values)


def mix(color, other, ratio):
    return hexa(a * (1 - ratio) + b * ratio for a, b in zip(rgb(color), rgb(other)))


def luminance(color):
    parts = [v / 255 for v in rgb(color)]
    r, g, b = (v / 12.92 if v <= .03928 else ((v + .055) / 1.055) ** 2.4 for v in parts)
    return .2126 * r + .7152 * g + .0722 * b


def readable(color):
    """흰 글자가 읽힐 만큼(명암비 4.5 이상) 색을 어둡게 한다. 노란 로고도 쓸 수 있게 하기 위함이다."""
    while 1.05 / (luminance(color) + .05) < 4.5:
        color = mix(color, "#000000", .06)
    return color


def trim(image):
    """로고 둘레의 빈 여백을 잘라 낸다. 여백이 남으면 보고서에서 로고가 작고 어긋나 보인다."""
    back = Image.new("RGBA", image.size, image.getpixel((0, 0)))
    if back.getpixel((0, 0))[3] < 20:
        area = image.getchannel("A").point(lambda v: 255 if v > 20 else 0).getbbox()
    else:
        area = ImageChops.difference(image.convert("RGB"), back.convert("RGB")).convert("L").point(lambda v: 255 if v > 18 else 0).getbbox()
    return image.crop(area) if area else image


def is_light(image):
    """투명 배경에 흰색 계열로 그린 로고인가. 흰 종이 위에서는 보이지 않으므로 색 위에 올려야 한다."""
    small = image.resize((60, 60))
    seen = [(r, g, b) for r, g, b, a in (small.getpixel((x, y)) for x in range(60) for y in range(60)) if a > 128]
    return 0 < len(seen) < 3300 and sum(luminance(hexa(p)) for p in seen) / len(seen) > .75


def open_logo(data):
    """이미지인지 확인하고 PNG로 통일한다."""
    if len(data) > MAX_BYTES:
        raise BrandError("로고 파일은 3MB 이하여야 합니다.")
    try:
        image = Image.open(io.BytesIO(data))
        if image.width * image.height > 40_000_000:
            raise BrandError("로고 이미지가 너무 큽니다.")
        image = image.convert("RGBA")
    except (OSError, ValueError, Image.DecompressionBombError):
        raise BrandError("PNG, JPG, WebP 이미지를 올려 주세요.") from None
    image = trim(image)
    image.thumbnail((1000, 1000))
    return image


def png(image):
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def colors(image):
    """로고에서 많이 쓰인 선명한 색을 최대 3개 고른다. 흰 배경과 회색은 뺀다."""
    small = image.copy()
    small.thumbnail((160, 160))
    counts = {}
    for r, g, b, a in small.get_flattened_data() if hasattr(small, "get_flattened_data") else small.getdata():
        if a < 128:
            continue
        _, s, v = colorsys.rgb_to_hsv(r / 255, g / 255, b / 255)
        if s > .25 and v > .15:
            key = (r // 24, g // 24, b // 24)
            n, total = counts.get(key, (0, (0, 0, 0)))
            counts[key] = (n + 1, tuple(x + y for x, y in zip(total, (r, g, b))))
    picked = []
    for n, total in sorted(counts.values(), reverse=True):
        color = hexa(t / n for t in total)
        if all(sum(abs(x - y) for x, y in zip(rgb(color), rgb(p))) > 110 for p in picked):
            picked.append(color)
        if len(picked) == 3:
            break
    return picked or ["#2E3238"]


def companion(color, logo):
    """무늬에 함께 쓸 두 번째 색. 로고에 뚜렷한 색이 하나 더 있으면 그것을, 없으면 이웃한 색을 만든다."""
    for c in colors(logo) if logo else []:
        if sum(abs(x - y) for x, y in zip(rgb(c), rgb(color))) > 130:
            return c
    h, s, v = colorsys.rgb_to_hsv(*(x / 255 for x in rgb(color)))
    if s < .12:
        return mix(color, "#FFFFFF", .55)
    return hexa(x * 255 for x in colorsys.hsv_to_rgb((h - .1) % 1, min(1, s * .7), max(v, .86)))


def design(options):
    """화면에서 고른 디자인을 보고서가 쓰는 색 묶음으로 바꾼다."""
    logo, company = None, ""
    if options.get("kind") == "custom":
        color = options.get("color") or ""
        if not re.fullmatch(r"#[0-9A-Fa-f]{6}", color):
            raise BrandError("회사 색상을 골라 주세요.")
        company = (options.get("company") or "").strip()[:40]
        if options.get("logo"):
            try:
                raw = base64.b64decode(options["logo"].split(",", 1)[-1], validate=True)
            except ValueError:
                raise BrandError("로고를 다시 올려 주세요.") from None
            logo = open_logo(raw)
    else:
        color = THEMES.get(options.get("theme"), THEMES["cobalt"])[1]
    main = readable(color)
    return {"main": main, "deep": mix(main, "#0B1220", .6), "tint": mix(main, "#FFFFFF", .72), "pale": mix(main, "#FFFFFF", .93),
            "second": companion(color, logo), "logo": png(logo) if logo else None, "logo_light": bool(logo) and is_light(logo),
            "ratio": logo.width / logo.height if logo else 1, "company": company, "full": bool(options.get("full"))}
