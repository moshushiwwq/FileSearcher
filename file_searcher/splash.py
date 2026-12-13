"""A short, smooth launch animation.

The static parts of the card (shadow, background, texts) are rendered once into
a pixmap, and only the small emblem/progress area is repainted.  That keeps the
animation at a steady frame rate even on a machine without hardware
compositing.  The main window is created *before* the splash is played, so a
slow database or a large history list can no longer freeze the animation.
"""

from __future__ import annotations

import math

from PyQt6.QtCore import (
    QElapsedTimer,
    QPointF,
    QRectF,
    Qt,
    QTimer,
    pyqtSignal,
)
from PyQt6.QtGui import (
    QColor,
    QFont,
    QLinearGradient,
    QPainter,
    QPen,
    QPixmap,
    QRadialGradient,
)
from PyQt6.QtWidgets import QApplication, QWidget

from . import __version__

CARD_WIDTH = 560
CARD_HEIGHT = 320
CARD_MARGIN = 14
TOTAL_MS = 1500
FADE_OUT_AT_MS = 1250


class LaunchSplash(QWidget):
    """Small self-contained splash window with a hand-drawn animation."""

    finished = pyqtSignal()

    def __init__(self) -> None:
        super().__init__(None)
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setFixedSize(CARD_WIDTH, CARD_HEIGHT)
        self.setWindowTitle("文件搜索")
        self.setCursor(Qt.CursorShape.PointingHandCursor)

        self._elapsed = QElapsedTimer()
        self._finished = False
        self._background_dpr = 1.0
        self._background = self._render_background()

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------- lifecycle ---
    def play(self) -> None:
        primary = QApplication.primaryScreen()
        screen = QApplication.screenAt(primary.geometry().center()) if primary else None
        if screen is None:
            screen = primary
        if screen is not None:
            geometry = screen.availableGeometry()
            self.move(
                geometry.center().x() - self.width() // 2,
                geometry.center().y() - self.height() // 2 - 20,
            )
        self.show()
        self.raise_()
        # Re-render once the window knows its real device pixel ratio, so the
        # title and subtitle stay sharp on 125%/150%/200% displays.
        dpr = self.devicePixelRatioF()
        if abs(dpr - self._background_dpr) > 0.01:
            self._background = self._render_background()
        self._elapsed.start()
        self._timer.start()
        self.update()

    def mousePressEvent(self, event) -> None:  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.finish()

    def finish(self) -> None:
        if self._finished:
            return
        self._finished = True
        self._emit_finished()

    def _emit_finished(self) -> None:
        self._timer.stop()
        self.hide()
        self.finished.emit()

    def _tick(self) -> None:
        elapsed = int(self._elapsed.elapsed())
        if elapsed >= FADE_OUT_AT_MS:
            self._emit_finished()
            return
        # Repaint only the animated strip; the card background is cached.
        self.update(self._emblem_rect().toAlignedRect())
        self.update(self._progress_rect().toAlignedRect())

    # ------------------------------------------------------------- geometry ---
    def _card_rect(self) -> QRectF:
        return QRectF(self.rect()).adjusted(
            CARD_MARGIN, CARD_MARGIN, -CARD_MARGIN, -CARD_MARGIN
        )

    def _emblem_center(self) -> QPointF:
        card = self._card_rect()
        return QPointF(card.center().x(), card.top() + 88)

    def _emblem_rect(self) -> QRectF:
        center = self._emblem_center()
        return QRectF(center.x() - 68, center.y() - 68, 136, 136)

    def _progress_rect(self) -> QRectF:
        card = self._card_rect()
        return QRectF(card.center().x() - 170, card.bottom() - 54, 340, 28)

    # --------------------------------------------------------------- drawing ---
    def _render_background(self) -> QPixmap:
        dpr = max(1.0, float(self.devicePixelRatioF() or 1.0))
        if dpr <= 1.01:
            screen = QApplication.primaryScreen()
            if screen is not None:
                dpr = max(1.0, float(screen.devicePixelRatio() or 1.0))
        self._background_dpr = dpr
        pixmap = QPixmap(
            max(1, int(self.width() * dpr)),
            max(1, int(self.height() * dpr)),
        )
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.GlobalColor.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        card = self._card_rect()
        # Soft shadow: drawn once, never during the animation.
        painter.setPen(Qt.PenStyle.NoPen)
        for index in range(10, 0, -1):
            painter.setBrush(QColor(15, 23, 42, 4))
            painter.drawRoundedRect(
                card.adjusted(-index, -index + 2, index, index + 2),
                22 + index,
                22 + index,
            )

        gradient = QLinearGradient(card.topLeft(), card.bottomRight())
        gradient.setColorAt(0.0, QColor("#FFFFFF"))
        gradient.setColorAt(1.0, QColor("#F3F7FF"))
        painter.setBrush(gradient)
        painter.setPen(QPen(QColor("#E2E9F4"), 1))
        painter.drawRoundedRect(card, 22, 22)

        glow = QRadialGradient(
            QPointF(card.center().x(), card.top() + 6), card.width() * 0.62
        )
        glow.setColorAt(0.0, QColor(37, 99, 235, 20))
        glow.setColorAt(1.0, QColor(37, 99, 235, 0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(glow)
        painter.drawRoundedRect(card, 22, 22)

        title_font = QFont("Microsoft YaHei UI", 20)
        title_font.setWeight(QFont.Weight.Bold)
        painter.setFont(title_font)
        painter.setPen(QColor("#0F172A"))
        painter.drawText(
            QRectF(card.left(), card.top() + 148, card.width(), 42),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            "文件搜索",
        )

        subtitle_font = QFont("Microsoft YaHei UI", 9)
        subtitle_font.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, 1.0)
        painter.setFont(subtitle_font)
        painter.setPen(QColor("#64748B"))
        painter.drawText(
            QRectF(card.left(), card.top() + 187, card.width(), 24),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            "本地检索 · 变更追踪 · 文件复制 · 收藏夹",
        )

        author_font = QFont("Microsoft YaHei UI", 9)
        painter.setFont(author_font)
        painter.setPen(QColor("#8B9BB0"))
        painter.drawText(
            QRectF(card.left(), card.top() + 212, card.width(), 22),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            "作者：魔术师",
        )

        painter.setFont(QFont("Microsoft YaHei UI", 8))
        painter.setPen(QColor(148, 163, 184, 170))
        painter.drawText(
            card.adjusted(24, 0, -26, -14),
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom,
            f"v{__version__}",
        )
        painter.end()
        return pixmap

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        painter.drawPixmap(0, 0, self._background)

        phase = float(self._elapsed.elapsed()) / 1000.0
        progress = min(1.0, float(self._elapsed.elapsed()) / FADE_OUT_AT_MS)
        self._paint_emblem(painter, phase)
        self._paint_progress(painter, progress, phase)
        painter.end()

    def _paint_emblem(self, painter: QPainter, phase: float) -> None:
        center = self._emblem_center()
        box = QRectF(center.x() - 34, center.y() - 34, 68, 68)

        orbit = QRectF(center.x() - 54, center.y() - 54, 108, 108)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(37, 99, 235, 30), 2))
        painter.drawEllipse(orbit)

        start_angle = int((phase * 160.0) % 360)
        painter.setPen(
            QPen(
                QColor(37, 99, 235, 150),
                3,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawArc(orbit, int((90 - start_angle) * 16), 84 * 16)
        painter.setPen(
            QPen(
                QColor(96, 165, 250, 100),
                2,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawArc(orbit, int((270 - start_angle * 1.35) * 16), 44 * 16)

        box_gradient = QLinearGradient(box.topLeft(), box.bottomRight())
        box_gradient.setColorAt(0.0, QColor("#3B82F6"))
        box_gradient.setColorAt(1.0, QColor("#1D4ED8"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(box_gradient)
        painter.drawRoundedRect(box, 18, 18)

        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(
            QPen(
                QColor(255, 255, 255, 235),
                5,
                Qt.PenStyle.SolidLine,
                Qt.PenCapStyle.RoundCap,
            )
        )
        painter.drawEllipse(QRectF(box.left() + 17, box.top() + 15, 24, 24))
        painter.drawLine(
            QPointF(box.left() + 37, box.top() + 35),
            QPointF(box.left() + 49, box.top() + 47),
        )

        sparkle = (math.sin(phase * 2.4) + 1.0) / 2.0
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(255, 255, 255, int(24 + 40 * sparkle)))
        painter.drawEllipse(QPointF(box.right() - 5, box.top() + 7), 3.0, 3.0)

    def _paint_progress(self, painter: QPainter, progress: float, phase: float) -> None:
        track = QRectF(
            self._card_rect().center().x() - 160,
            self._card_rect().bottom() - 46,
            320,
            5,
        )
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#E4EBF7"))
        painter.drawRoundedRect(track, 2.5, 2.5)

        fill_width = max(2.5, track.width() * progress)
        fill = QRectF(track.left(), track.top(), fill_width, track.height())
        fill_gradient = QLinearGradient(track.topLeft(), track.topRight())
        fill_gradient.setColorAt(0.0, QColor("#93C5FD"))
        fill_gradient.setColorAt(0.55, QColor("#3B82F6"))
        fill_gradient.setColorAt(1.0, QColor("#1D4ED8"))
        painter.setBrush(fill_gradient)
        painter.drawRoundedRect(fill, 2.5, 2.5)

        shimmer_width = 48.0
        travel = max(1.0, fill_width - shimmer_width)
        shimmer_x = fill.left() + (math.sin(phase * 3.1) * 0.5 + 0.5) * travel
        shimmer = QRectF(
            shimmer_x, fill.top(), min(shimmer_width, fill_width), fill.height()
        )
        painter.setBrush(QColor(255, 255, 255, 120))
        painter.drawRoundedRect(shimmer, 2.5, 2.5)

        painter.setFont(QFont("Microsoft YaHei UI", 8))
        painter.setPen(QColor("#94A3B8"))
        painter.drawText(
            QRectF(
                self._card_rect().left() + 30,
                self._card_rect().bottom() - 32,
                self._card_rect().width() - 60,
                18,
            ),
            Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignVCenter,
            "正在准备搜索环境…" if progress < 0.98 else "即将就绪",
        )
