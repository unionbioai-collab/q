"""QR 이미지(SVG·PNG) 생성과 디코딩 검증."""

from __future__ import annotations

import hashlib
import html
import io

import segno

from .config import PNG_DPI, PNG_SCALE, QR_BORDER, QR_ERROR


def make_qr(url: str) -> segno.QRCode:
    # make_qr: 마이크로 QR이 아닌 일반 QR만 만든다(휴대폰 카메라 호환).
    return segno.make_qr(url, error=QR_ERROR, boost_error=True)


def svg_bytes(url: str) -> bytes:
    """브로셔 편집용 SVG. 흰 배경 사각형 + 검은 모듈(채움 도형), 1모듈 = 1mm 기본 크기."""
    qr = make_qr(url)
    rows = [list(r) for r in qr.matrix_iter(scale=1, border=QR_BORDER)]
    size = len(rows)
    parts: list[str] = []
    for y, row in enumerate(rows):
        x = 0
        while x < size:
            if row[x]:
                start = x
                while x < size and row[x]:
                    x += 1
                w = x - start
                parts.append(f"M{start} {y}h{w}v1h-{w}z")
            else:
                x += 1
    title = html.escape(url, quote=True)
    svg = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" width="{size}mm" height="{size}mm" '
        f'viewBox="0 0 {size} {size}" shape-rendering="crispEdges">\n'
        f"<title>{title}</title>\n"
        f'<rect x="0" y="0" width="{size}" height="{size}" fill="#ffffff"/>\n'
        f'<path fill="#000000" d="{"".join(parts)}"/>\n'
        "</svg>\n"
    )
    return svg.encode("utf-8")


def png_bytes(url: str) -> bytes:
    """문서용 PNG. 한 모듈 = PNG_SCALE 픽셀(정수), 흑백 2색."""
    qr = make_qr(url)
    buf = io.BytesIO()
    qr.save(buf, kind="png", scale=PNG_SCALE, border=QR_BORDER, dark="#000000", light="#ffffff", dpi=PNG_DPI)
    return buf.getvalue()


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---- 디코딩 검증 (zxing-cpp, PyMuPDF가 설치된 경우) -------------------------------------


def decoders_available() -> bool:
    try:
        import pymupdf  # noqa: F401
        import PIL  # noqa: F401
        import zxingcpp  # noqa: F401
    except ImportError:
        return False
    return True


def decode_png(data: bytes) -> list[str]:
    from PIL import Image
    import zxingcpp

    img = Image.open(io.BytesIO(data))
    img.load()
    return [r.text for r in zxingcpp.read_barcodes(img.convert("L"), formats=zxingcpp.BarcodeFormat.QRCode)]


def render_svg(data: bytes, zoom: float = 8.0):
    """SVG를 독립 렌더러(MuPDF)로 그려 PIL 이미지로 돌려준다."""
    import pymupdf
    from PIL import Image

    doc = pymupdf.open(stream=data, filetype="svg")
    page = doc[0]
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    mode = "RGB" if pix.n == 3 else "L"
    img = Image.frombytes(mode, (pix.width, pix.height), pix.samples)
    doc.close()
    return img


def decode_svg(data: bytes) -> list[str]:
    import zxingcpp

    img = render_svg(data)
    return [r.text for r in zxingcpp.read_barcodes(img.convert("L"), formats=zxingcpp.BarcodeFormat.QRCode)]
