"""Generate the Windows icon used by the packaged executable."""

from __future__ import annotations

import sys
from pathlib import Path

from PyQt6.QtCore import QPointF, QRectF, Qt
from PyQt6.QtGui import QColor, QGuiApplication, QImage, QPainter, QPen


def build_icon(path: Path) -> None:
    size = 256
    image = QImage(size, size, QImage.Format.Format_ARGB32)
    image.fill(Qt.GlobalColor.transparent)

    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#2563EB"))
    painter.drawRoundedRect(QRectF(6, 6, 244, 244), 56, 56)

    pen = QPen(QColor("#FFFFFF"), 20)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawEllipse(QRectF(58, 50, 112, 112))
    painter.drawLine(QPointF(158, 152), QPointF(202, 198))
    painter.end()

    path.parent.mkdir(parents=True, exist_ok=True)
    if not image.save(str(path), "ICO"):
        raise SystemExit(f"无法写入图标：{path}")


def main() -> int:
    app = QGuiApplication(sys.argv)
    project_root = Path(__file__).resolve().parent.parent
    target = project_root / "assets" / "file_searcher.ico"
    build_icon(target)
    print(target)
    app.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
