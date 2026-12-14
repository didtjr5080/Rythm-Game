import math

from PyQt6.QtCore import QPointF, Qt
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QWidget


class Diagram(QWidget):
    def __init__(self, ring=False):
        super().__init__()
        self.ring, self.label, self.angle = ring, 0, 0.
        self.setMinimumHeight(160)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        size = min(self.width(), self.height())
        painter.translate((self.width()-size)/2, (self.height()-size)/2)
        painter.scale(size/180, size/180)
        painter.setPen(QPen(QColor("#4c6376"), 4, cap=Qt.PenCapStyle.RoundCap))
        if self.ring:
            painter.drawEllipse(QPointF(90, 90), 51, 51)
            for i in range(8):
                theta = math.radians(self.angle + i*45 - 90)
                point = QPointF(90+58*math.cos(theta), 90+58*math.sin(theta))
                painter.setBrush(QColor("#138567" if i == 0 else "#a4b4bf"))
                painter.drawEllipse(point, 8, 8)
                painter.drawText(point + QPointF(-4, 4), str(i))
            return
        if self.label == 6:
            for a, b in (((45, 125), (99, 125)), ((99, 125), (126, 82)), ((126, 82), (140, 58))):
                painter.drawLine(QPointF(*a), QPointF(*b))
            painter.drawArc(82, 74, 55, 55, 0, 78*16)
            return
        bases = [(68, 94), (86, 88), (105, 92), (123, 102)]
        tips = [(57, 44), (84, 30), (111, 40), (135, 62)]
        if self.label == 0:
            tips = [(62, 63), (86, 53), (107, 61), (128, 79)]
        contact = (77, 104)
        for i, (base, tip) in enumerate(zip(bases, tips)):
            if self.label == i+2:
                bend = (base[0]+5, base[1]-15)
                painter.drawLine(QPointF(*base), QPointF(*bend))
                painter.drawLine(QPointF(*bend), QPointF(*contact))
            else:
                painter.drawLine(QPointF(*base), QPointF(*tip))
        painter.drawLine(QPointF(123, 102), QPointF(111, 147))
        painter.drawLine(QPointF(111, 147), QPointF(78, 147))
        painter.drawLine(QPointF(78, 147), QPointF(59, 126))
        painter.drawLine(QPointF(59, 126), QPointF(*(contact if 2 <= self.label <= 5 else (39, 106))))
        if 2 <= self.label <= 5:
            painter.setBrush(QColor("#138567"))
            painter.drawEllipse(QPointF(*contact), 4, 4)
