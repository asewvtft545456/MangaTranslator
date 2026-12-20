from PyQt5 import QtWidgets, QtGui, QtCore
from PyQt5.QtCore import Qt
from PyQt5.QtCore import Qt, QPoint, QPointF, QRectF, pyqtSignal
from PyQt5.QtGui import QPainter, QPen, QPixmap, QColor, QTextLayout, QTextOption, QFont, QCursor, QPainterPath
from loguru import logger

class Image(QtWidgets.QLabel):

    def __init__(self, parent):
        super(Image, self).__init__(parent=parent)
        self._coordinate_size = self.size()
        self.setPixmap(QtGui.QPixmap(":/newPrefix/whiteBG.jpg"))
        self.img = None
        self.image = QPixmap(":/newPrefix/whiteBG.jpg")
        self.begin = QPoint()
        self.end = QPoint()
        self.flag = False
        self.pages = {}
        self.connectDict = {}
        self.translated = {}
        self.japanese = {}
        self.color = {
            "White" : QColor(255, 255, 255),
            "Black" : QColor(0, 0, 0),
            "Red" : QColor(255, 0, 0),
            "Blue" : QColor(0, 0, 255),
            "Green" : QColor(0, 255, 0)
        }
        self.bg = "White"
        self.textColor = "Red"
        self.fontNum = 6
        self.rect = True
        self.selectionShape = "rectangle"
        self.scaledDict = {}
        self.erase = False

    def textBoundsForRegion(self, region):
        bounds = QRectF(region).adjusted(3, 3, -3, -3)
        if getattr(region, "shape", "rectangle") == "ellipse":
            bounds.setWidth(bounds.width() * 0.7)
            bounds.setHeight(bounds.height() * 0.7)
            bounds.moveCenter(region.center())
        return bounds

    def fontForRectangle(self, rectangle, text):
        bounds = self.textBoundsForRegion(rectangle)
        available_width = max(1, bounds.width())
        available_height = max(1, bounds.height())
        requested_size = int(
            min(available_width, available_height)
            * 0.75
            * max(1, self.fontNum)
            / 6
        )
        requested_size = min(max(1, requested_size), int(available_height))
        text = str(text or "")

        for pixel_size in range(requested_size, 0, -1):
            font = QFont("Comic Sans MS")
            font.setPixelSize(pixel_size)
            layout = QTextLayout(text, font)
            option = QTextOption()
            option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(option)

            layout.beginLayout()
            total_height = 0
            max_line_width = 0
            while True:
                line = layout.createLine()
                if not line.isValid():
                    break
                line.setLineWidth(available_width)
                line.setPosition(QPointF(0, total_height))
                total_height += line.height()
                max_line_width = max(max_line_width, line.naturalTextWidth())
            layout.endLayout()

            if total_height <= available_height and max_line_width <= available_width:
                return font

        font = QFont("Comic Sans MS")
        font.setPixelSize(1)
        return font

    def drawRegion(self, painter, region, fill_color=None, outline=False):
        if getattr(region, "shape", "rectangle") == "ellipse":
            path = QPainterPath()
            path.addEllipse(region)
            if fill_color is not None:
                painter.fillPath(path, fill_color)
            if outline:
                painter.drawEllipse(region)
        else:
            if fill_color is not None:
                painter.fillRect(region, fill_color)
            if outline:
                painter.drawRect(region)

    def drawTranslatedText(self, painter, region, text):
        painter.save()
        if getattr(region, "shape", "rectangle") == "ellipse":
            path = QPainterPath()
            path.addEllipse(region)
            painter.setClipPath(path, Qt.IntersectClip)
        painter.setFont(self.fontForRectangle(region, text))
        option = QTextOption()
        option.setAlignment(Qt.AlignHCenter | Qt.AlignVCenter)
        option.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        painter.drawText(self.textBoundsForRegion(region), text, option)
        painter.restore()

    def regionContainsPoint(self, region, point):
        if not region.contains(point):
            return False
        if getattr(region, "shape", "rectangle") != "ellipse":
            return True

        x, y, width, height = region.getRect()
        if width <= 0 or height <= 0:
            return False
        normalized_x = (point.x() - (x + width / 2)) / (width / 2)
        normalized_y = (point.y() - (y + height / 2)) / (height / 2)
        return normalized_x ** 2 + normalized_y ** 2 <= 1

    def resizeEvent(self, event):
        super(Image, self).resizeEvent(event)
        previous_size = self._coordinate_size
        current_size = event.size()

        if (
            previous_size.width() > 0
            and previous_size.height() > 0
            and current_size.width() > 0
            and current_size.height() > 0
        ):
            scale_x = current_size.width() / previous_size.width()
            scale_y = current_size.height() / previous_size.height()
            for rectangles in self.pages.values():
                for index, rectangle in enumerate(rectangles):
                    x, y, width, height = rectangle.getRect()
                    scaled_rect = (
                        x * scale_x,
                        y * scale_y,
                        width * scale_x,
                        height * scale_y,
                    )
                    if isinstance(rectangle, QRectF):
                        rectangle.setRect(*scaled_rect)
                    else:
                        rectangles[index] = QRectF(*scaled_rect)

            self.begin = QPoint(
                round(self.begin.x() * scale_x),
                round(self.begin.y() * scale_y),
            )
            self.end = QPoint(
                round(self.end.x() * scale_x),
                round(self.end.y() * scale_y),
            )

        self._coordinate_size = current_size
        self.update()

    @logger.catch
    def paintEvent(self, event):
        super().paintEvent(event)
        if self.flag and self.img != None:
            if self.erase:
                self.changeCursor()
            else:
                self.setCursor(QCursor(Qt.ArrowCursor))
            qp = QPainter(self)
            qp.setPen(QPen(self.color[self.textColor], 2, Qt.SolidLine))
            if self.connectDict != {} and self.translated != {}:
                for index, words in enumerate(self.translated[self.connectDict[self.img]]):
                    rectangle = self.pages[self.img][index]
                    if self.bg != "None":
                        self.drawRegion(qp, rectangle, self.color[self.bg])
                    self.drawTranslatedText(qp, rectangle, words)

            if self.rect:
                for region in self.pages[self.img]:
                    self.drawRegion(qp, region, outline=True)

            if not self.begin.isNull() and not self.end.isNull():
                current_region = QRectF(self.begin, self.end).normalized()
                current_region.shape = self.selectionShape
                self.drawRegion(qp, current_region, outline=True)
            self.setPixmap(self.image)

    def mousePressEvent(self, event):
        if self.flag and self.img != None:
            if self.erase:
                self.changeCursor()
            else:
                self.setCursor(QCursor(Qt.ArrowCursor))
                self.begin = self.end = event.pos()
                self.update()
            super().mousePressEvent(event)

    @logger.catch
    def mouseMoveEvent(self, event):
        if self.flag and self.img != None:
            if self.erase:
                self.changeCursor()
                self.end = event.pos()
                self.update()
                nL = []
                p1 = self.end.x()
                p2 = self.end.y()
                if self.pages[self.img] != []:
                    for index, rect in enumerate(self.pages[self.img]):
                        if self.regionContainsPoint(rect, QPointF(p1, p2)):
                            nL.append((self.img, index))
                    for img, index in nL:
                        del self.pages[img][index]
            else:
                self.setCursor(QCursor(Qt.ArrowCursor))
                self.end = event.pos()
                self.update()
            super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self.flag and self.img != None:
            if self.erase:
                self.changeCursor()
            else:
                self.setCursor(QCursor(Qt.ArrowCursor))
                r = QRectF(self.begin, self.end).normalized()
                r.shape = self.selectionShape
                self.pages[self.img].append(r)
                self.begin = self.end = QPoint()
                self.update()
            super().mouseReleaseEvent(event)
    
    def changeCursor(self):
        cursor = QPixmap(":/newPrefix/eraser.png")
        cursorScaled = cursor.scaled(QtCore.QSize(35, 35), Qt.KeepAspectRatio)
        currCursor = QCursor(cursorScaled, -1, -1)
        self.setCursor(currCursor)