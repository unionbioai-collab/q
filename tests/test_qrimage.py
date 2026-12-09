"""QR 이미지 품질: 주소, 흰 여백 4모듈 이상, 흑백, PNG 정수 픽셀 모듈, SVG·PNG 동일."""

import io
import re
import xml.etree.ElementTree as ET

import pytest
from PIL import Image

from qrtool import qrimage
from qrtool.config import PNG_SCALE, QR_BORDER

URLS = [
    "https://some-org.github.io/q/b7k2mx/",
    "https://a-much-longer-organization-name.github.io/print-qr-links/zz9x8w/",
]
SVG_NS = "{http://www.w3.org/2000/svg}"


def png_grid(data: bytes) -> list[list[bool]]:
    img = Image.open(io.BytesIO(data)).convert("L")
    w, h = img.size
    assert w == h and w % PNG_SCALE == 0, "PNG 크기가 모듈 크기의 정수배가 아님"
    n = w // PNG_SCALE
    px = img.load()
    colors = {c for _, c in img.getcolors()}
    assert colors <= {0, 255}, f"흑백 외의 색이 있음: {colors}"
    grid = []
    for my in range(n):
        row = []
        for mx in range(n):
            block = {px[mx * PNG_SCALE + dx, my * PNG_SCALE + dy] for dx in range(PNG_SCALE) for dy in range(PNG_SCALE)}
            assert len(block) == 1, f"모듈 ({mx},{my})이 정수 픽셀 블록으로 그려지지 않음"
            row.append(block.pop() == 0)
        grid.append(row)
    return grid


def svg_grid(data: bytes) -> list[list[bool]]:
    root = ET.fromstring(data)
    vb = [float(v) for v in root.get("viewBox").split()]
    assert vb[0] == vb[1] == 0 and vb[2] == vb[3]
    n = int(vb[2])
    rect = root.find(f"{SVG_NS}rect")
    assert rect.get("fill") == "#ffffff" and float(rect.get("width")) == n and float(rect.get("height")) == n
    path = root.find(f"{SVG_NS}path")
    assert path.get("fill") == "#000000"
    grid = [[False] * n for _ in range(n)]
    for x, y, w in re.findall(r"M(\d+) (\d+)h(\d+)v1h-\3z", path.get("d")):
        for dx in range(int(w)):
            grid[int(y)][int(x) + dx] = True
    # 경로가 위 형식만으로 이루어졌는지(다른 명령이 섞이지 않았는지)
    assert re.fullmatch(r"(M\d+ \d+h\d+v1h-\d+z)+", path.get("d"))
    return grid


def assert_quiet_zone(grid: list[list[bool]]) -> None:
    n = len(grid)
    for i in range(n):
        for j in range(n):
            if i < QR_BORDER or j < QR_BORDER or i >= n - QR_BORDER or j >= n - QR_BORDER:
                assert not grid[i][j], f"흰 여백({QR_BORDER}모듈) 안에 검은 모듈이 있음: ({j},{i})"


@pytest.mark.parametrize("url", URLS)
def test_png_encodes_full_https_short_url_with_integer_modules(url):
    data = qrimage.png_bytes(url)
    assert data.startswith(b"\x89PNG")
    assert qrimage.decode_png(data) == [url]
    grid = png_grid(data)
    assert_quiet_zone(grid)
    assert QR_BORDER >= 4


@pytest.mark.parametrize("url", URLS)
def test_svg_encodes_same_url_and_matches_png(url):
    svg = qrimage.svg_bytes(url)
    assert qrimage.decode_svg(svg) == [url]  # 독립 렌더러(MuPDF)로 그려서 디코딩
    grid = svg_grid(svg)
    assert_quiet_zone(grid)
    assert grid == png_grid(qrimage.png_bytes(url)), "SVG와 PNG의 모듈 배치가 다름"


def test_generation_is_deterministic():
    url = URLS[0]
    assert qrimage.svg_bytes(url) == qrimage.svg_bytes(url)
    assert qrimage.png_bytes(url) == qrimage.png_bytes(url)


def test_svg_title_is_escaped():
    svg = qrimage.svg_bytes("https://x.example/a?b=1&c=<2>").decode()
    assert "&amp;" in svg and "&lt;2&gt;" in svg
    ET.fromstring(svg.encode())
