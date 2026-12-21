"""Generate Service Link for Windows and Ubuntu from the original SVG."""
from pathlib import Path
import struct

from PySide6.QtCore import QByteArray, QBuffer, QIODevice, Qt
from PySide6.QtGui import QImage, QPainter
from PySide6.QtSvg import QSvgRenderer

ROOT = Path(__file__).resolve().parent
SIZES = (16, 20, 24, 32, 40, 48, 64, 96, 128, 256)


def render(svg, size):
    canvas = QImage(size, size, QImage.Format_ARGB32_Premultiplied)
    canvas.fill(Qt.transparent)
    with QPainter(canvas) as painter:
        painter.setRenderHint(QPainter.Antialiasing)
        svg.render(painter)
    data = QByteArray()
    stream = QBuffer(data)
    if not stream.open(QIODevice.WriteOnly) or not canvas.save(stream, 'PNG'):
        raise OSError(f'Cannot encode {size}px icon')
    return bytes(data)


def main():
    svg = QSvgRenderer(str(ROOT / 'service-link.svg'))
    if not svg.isValid():
        raise ValueError('Invalid Service Link SVG')
    directory = bytearray(struct.pack('<HHH', 0, 1, len(SIZES)))
    images = bytearray()
    start = 6 + 16 * len(SIZES)
    for size in SIZES:
        png = render(svg, size)
        # ICO uses a zero dimension to represent 256 pixels.
        directory.extend(struct.pack('<BBBBHHII', size % 256, size % 256, 0, 0,
                                     1, 32, len(png), start + len(images)))
        images.extend(png)
    (ROOT / 'service-link.ico').write_bytes(directory + images)
    (ROOT / 'service-link.png').write_bytes(render(svg, 512))


if __name__ == '__main__':
    main()
