"""PWA 아이콘 생성: 브랜드 색 사각형 위에 흰 'N'. 실행: python tools/make_icons.py"""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).resolve().parents[1] / 'app/static/icons'
GREEN = (23, 107, 101, 255)


def draw(size, maskable):
    im = Image.new('RGBA', (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    if maskable:  # 안드로이드가 원·둥근 사각형으로 잘라내므로 가득 채움
        d.rectangle([0, 0, size, size], fill=GREEN)
        box = size * 0.5  # 안전 영역(지름 80%) 안에 글자
    else:
        d.rounded_rectangle([0, 0, size - 1, size - 1], radius=size * 0.22, fill=GREEN)
        box = size * 0.56
    x0 = (size - box * 0.78) / 2
    y0 = (size - box) / 2
    w, h, t = box * 0.78, box, box * 0.2  # 글자 너비·높이·획 두께
    white = (255, 255, 255, 255)
    d.rectangle([x0, y0, x0 + t, y0 + h], fill=white)
    d.rectangle([x0 + w - t, y0, x0 + w, y0 + h], fill=white)
    d.polygon([(x0, y0), (x0 + t * 1.15, y0), (x0 + w, y0 + h), (x0 + w - t * 1.15, y0 + h)], fill=white)
    return im


for name, size, maskable in [('icon-192.png', 192, False), ('icon-512.png', 512, False), ('icon-maskable-512.png', 512, True)]:
    draw(size, maskable).save(OUT / name, optimize=True)
    print('saved', name)
