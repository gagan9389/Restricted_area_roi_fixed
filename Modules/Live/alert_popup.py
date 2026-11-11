import sys
import os
from datetime import datetime
import numpy as np
import cv2

from PyQt5.QtCore import Qt, QTimer, QRectF, QPointF, QEvent, QObject, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPixmap, QPen, QBrush
from PyQt5.QtWidgets import (
    QWidget, QFrame, QLabel, QPushButton, QHBoxLayout, QVBoxLayout,
    QGraphicsDropShadowEffect, QSizePolicy
)

# Visual card specifications matching the reference HUD layout
CARD_WIDTH = 340
CARD_HEIGHT = 66
STEP_Y = 50       # Vertical cascade offset per subsequent card (~50-52px matching HUD image)
STEP_X = 12       # Horizontal step indent per card for the 3D stepped deck effect
THUMB_WIDTH = 66
THUMB_HEIGHT = 52


def create_warning_icon(size=22):
    """
    Renders a crisp, antialiased red alert triangle with a white exclamation
    mark inside, matching the visual HUD reference.
    """
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing, True)

    # Red warning triangle
    path = QPainterPath()
    path.moveTo(size / 2.0, 2.0)
    path.lineTo(size - 2.0, size - 2.0)
    path.lineTo(2.0, size - 2.0)
    path.closeSubpath()

    painter.setPen(QPen(QColor(255, 60, 60), 1.2))
    painter.setBrush(QBrush(QColor(225, 28, 42)))
    painter.drawPath(path)

    # White exclamation mark
    painter.setPen(Qt.NoPen)
    painter.setBrush(QBrush(Qt.white))

    # Upper vertical bar
    stem_w = max(2.0, size * 0.12)
    stem_h = size * 0.36
    stem_x = (size - stem_w) / 2.0
    stem_y = size * 0.34
    painter.drawRoundedRect(QRectF(stem_x, stem_y, stem_w, stem_h), 1.0, 1.0)

    # Lower dot
    dot_size = max(2.0, size * 0.12)
    dot_x = (size - dot_size) / 2.0
    dot_y = size * 0.76
    painter.drawEllipse(QRectF(dot_x, dot_y, dot_size, dot_size))

    painter.end()
    return pixmap


def bgr_to_thumbnail(bgr_array, target_w=THUMB_WIDTH, target_h=THUMB_HEIGHT):
    """
    Converts a cropped BGR numpy image to a sharp, clear, center-cropped QPixmap.
    Uses OpenCV bicubic interpolation to upscale small objects cleanly with enhanced clarity.
    """
    if bgr_array is None or not isinstance(bgr_array, np.ndarray) or bgr_array.size == 0:
        pm = QPixmap(target_w, target_h)
        pm.fill(QColor(16, 22, 34))
        p = QPainter(pm)
        p.setPen(QColor(110, 130, 160))
        font = p.font()
        font.setPointSize(9)
        font.setBold(True)
        p.setFont(font)
        p.drawText(QRectF(0, 0, target_w, target_h), Qt.AlignCenter, "TARGET")
        p.end()
        return pm

    try:
        h, w = bgr_array.shape[:2]
        # Calculate scale ratio to fill thumbnail box
        scale = max(float(target_w) / max(1, w), float(target_h) / max(1, h))
        new_w = max(target_w, int(round(w * scale)))
        new_h = max(target_h, int(round(h * scale)))

        # Bicubic scaling for crisp edge details
        interp = cv2.INTER_CUBIC if (new_w > w or new_h > h) else cv2.INTER_AREA
        resized = cv2.resize(bgr_array, (new_w, new_h), interpolation=interp)

        # Center-crop to exact target dimensions
        off_x = max(0, (new_w - target_w) // 2)
        off_y = max(0, (new_h - target_h) // 2)
        cropped_bgr = resized[off_y:off_y + target_h, off_x:off_x + target_w]

        rgb = cv2.cvtColor(cropped_bgr, cv2.COLOR_BGR2RGB)
        ch, cw = rgb.shape[:2]
        bytes_per_line = 3 * cw
        qimg = QImage(rgb.data, cw, ch, bytes_per_line, QImage.Format_RGB888)
        return QPixmap.fromImage(qimg)
    except Exception as e:
        pm = QPixmap(target_w, target_h)
        pm.fill(QColor(16, 22, 34))
        return pm


class AlertPopupCard(QFrame):
    """
    Individual alert popup card matching the reference HUD aesthetics.
    Auto-dismisses after 3 seconds.
    Features:
    - Left red vertical indicator strip
    - High-clarity cropped target thumbnail (66px × 56px)
    - Red alert warning triangle icon (22px × 22px)
    - Bold detection title (e.g. "Animal Detected", "Person Detected")
    - Zone / Location name (e.g. "Restricted Area")
    - Confidence score in vibrant red (e.g. "0.92")
    - Timestamp in upper-right corner (e.g. "17:02:11")
    - Close button (✕) for instant manual dismissal
    - Active neon red glow outline on the front-most card
    """
    dismissed = pyqtSignal(object)

    def __init__(self, parent=None, alert_data=None, on_dismiss=None, is_newest=True, duration_ms=3000):
        super(AlertPopupCard, self).__init__(parent)
        self.alert_data = alert_data or {}
        self.on_dismiss = on_dismiss
        self.is_newest = is_newest
        self.duration_ms = duration_ms

        self.setObjectName("AlertCard")
        self.resize(CARD_WIDTH, CARD_HEIGHT)
        self.setFixedHeight(CARD_HEIGHT)

        self._init_ui()
        self.set_active_highlight(is_newest)

        # Auto-dismiss timer: strictly 3 seconds
        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dismiss)
        if self.duration_ms > 0:
            self.timer.start(self.duration_ms)

    def _init_ui(self):
        main_layout = QHBoxLayout(self)
        main_layout.setContentsMargins(6, 4, 8, 4)
        main_layout.setSpacing(6)

        # 1. Left vertical red accent bar
        self.indicator_bar = QFrame(self)
        self.indicator_bar.setFixedWidth(4)
        self.indicator_bar.setFixedHeight(THUMB_HEIGHT)
        self.indicator_bar.setStyleSheet("background-color: #FF2B44; border-radius: 2px;")
        main_layout.addWidget(self.indicator_bar)

        # 2. Large, clear thumbnail crop of detected target
        crop_img = self.alert_data.get("crop")
        self.thumb_label = QLabel(self)
        self.thumb_label.setFixedSize(THUMB_WIDTH, THUMB_HEIGHT)
        self.thumb_label.setPixmap(bgr_to_thumbnail(crop_img, THUMB_WIDTH, THUMB_HEIGHT))
        self.thumb_label.setStyleSheet("""
            QLabel {
                border: 1px solid rgba(255, 255, 255, 0.28);
                border-radius: 6px;
                background-color: #0b0f19;
            }
        """)
        self.thumb_label.setAlignment(Qt.AlignCenter)
        main_layout.addWidget(self.thumb_label)

        # 3. Red warning alert triangle icon
        self.icon_label = QLabel(self)
        self.icon_label.setFixedSize(22, 22)
        self.icon_label.setPixmap(create_warning_icon(22))
        self.icon_label.setStyleSheet("background: transparent; border: none;")
        self.icon_label.setAlignment(Qt.AlignCenter)
        main_layout.addWidget(self.icon_label)

        # 4. Text column (Title, Zone, Confidence)
        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 1, 0, 1)
        text_layout.setSpacing(1)

        raw_cls = self.alert_data.get("class_name", "Object")
        display_title = self.alert_data.get("title", f"{raw_cls} Detected")
        self.title_label = QLabel(display_title, self)
        self.title_label.setStyleSheet("""
            QLabel {
                color: #FFFFFF;
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 12px;
                font-weight: 700;
                background: transparent;
                border: none;
            }
        """)

        zone_name = self.alert_data.get("zone", "Restricted Area")
        if zone_name.isupper():
            zone_name = zone_name.title()
        self.zone_label = QLabel(zone_name, self)
        self.zone_label.setStyleSheet("""
            QLabel {
                color: #CBD5E1;
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 10px;
                background: transparent;
                border: none;
            }
        """)

        conf_val = self.alert_data.get("conf", 0.92)
        try:
            conf_str = f"{float(conf_val):.2f}"
        except Exception:
            conf_str = str(conf_val)
        self.conf_label = QLabel(conf_str, self)
        self.conf_label.setStyleSheet("""
            QLabel {
                color: #FF3344;
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 11px;
                font-weight: 700;
                background: transparent;
                border: none;
            }
        """)

        text_layout.addWidget(self.title_label)
        text_layout.addWidget(self.zone_label)
        text_layout.addWidget(self.conf_label)
        main_layout.addLayout(text_layout)
        main_layout.addStretch()

        # 5. Right column (Timestamp & Close button ✕)
        right_layout = QVBoxLayout()
        right_layout.setContentsMargins(0, 2, 0, 0)
        right_layout.setSpacing(0)

        top_right_layout = QHBoxLayout()
        top_right_layout.setContentsMargins(0, 0, 0, 0)
        top_right_layout.setSpacing(5)

        t_str = self.alert_data.get("time") or datetime.now().strftime("%H:%M:%S")
        self.time_label = QLabel(t_str, self)
        self.time_label.setStyleSheet("""
            QLabel {
                color: #8892B0;
                font-family: "Segoe UI", Arial, sans-serif;
                font-size: 10px;
                background: transparent;
                border: none;
            }
        """)

        self.close_btn = QPushButton("✕", self)
        self.close_btn.setFixedSize(16, 16)
        self.close_btn.setCursor(Qt.PointingHandCursor)
        self.close_btn.setStyleSheet("""
            QPushButton {
                color: #8892B0;
                background: transparent;
                border: none;
                font-size: 11px;
                font-weight: bold;
                padding: 0px;
            }
            QPushButton:hover {
                color: #FF2B44;
            }
        """)
        self.close_btn.clicked.connect(self.dismiss)

        top_right_layout.addWidget(self.time_label)
        top_right_layout.addWidget(self.close_btn)
        right_layout.addLayout(top_right_layout)
        right_layout.addStretch()

        main_layout.addLayout(right_layout)

    def set_active_highlight(self, active=True):
        """
        Gives the newest front-most alert card a bright neon red outline with glowing shadow,
        matching the front card in the screenshot.
        """
        self.is_newest = active
        if active:
            self.setStyleSheet("""
                QFrame#AlertCard {
                    background-color: rgba(12, 17, 28, 0.95);
                    border: 2px solid #FF2238;
                    border-radius: 8px;
                }
            """)
            shadow = QGraphicsDropShadowEffect(self)
            shadow.setBlurRadius(20)
            shadow.setColor(QColor(255, 34, 56, 220))
            shadow.setOffset(0, 0)
            self.setGraphicsEffect(shadow)
        else:
            self.setStyleSheet("""
                QFrame#AlertCard {
                    background-color: rgba(12, 17, 28, 0.88);
                    border: 1px solid rgba(255, 55, 75, 0.45);
                    border-radius: 8px;
                }
            """)
            self.setGraphicsEffect(None)

    def dismiss(self):
        """Closes and deletes this card immediately."""
        if hasattr(self, "timer") and self.timer.isActive():
            self.timer.stop()
        if callable(self.on_dismiss):
            self.on_dismiss(self)
        self.dismissed.emit(self)
        self.deleteLater()


class AlertPopupContainer(QWidget):
    """
    Floating overlay container anchored to the top-right corner of the video player.
    Manages the overlapping stepped cascade of active alert cards:
    - If 1 detection: ONLY 1 popup is displayed (never shows dummy 3 cards).
    - If multiple detections occur: stacks cards overriding/overlapping one another
      in a layered 3D cascade with stepped left borders (newest in front, up to max_cards, default 3).
    - Automatically updates its pinned top-right position on parent resize.
    - Completely transparent background outside cards.
    """
    def __init__(self, parent=None, max_cards=3):
        super(AlertPopupContainer, self).__init__(parent)
        self.max_cards = max_cards
        self.active_cards = []

        self.setAttribute(Qt.WA_TransparentForMouseEvents, False)
        self.setAttribute(Qt.WA_NoSystemBackground, True)
        self.setStyleSheet("background: transparent; border: none;")

        if parent is not None:
            parent.installEventFilter(self)
            self.update_position()

        self.hide()

    def eventFilter(self, obj, event):
        if obj == self.parent() and event.type() in (QEvent.Resize, QEvent.Move, QEvent.Show):
            self.update_position()
        return super(AlertPopupContainer, self).eventFilter(obj, event)

    def update_position(self):
        p = self.parent()
        if p is not None:
            margin_right = 16
            margin_top = 16
            target_x = max(0, p.width() - CARD_WIDTH - margin_right)
            target_y = margin_top
            self.move(target_x, target_y)
            self.raise_()

    def _relayout_cards(self):
        """
        Positions cards in an overlapping cascade ('overriding one popup to another'),
        matching the reference HUD image:
        - Right edges align flush on the right.
        - Left edges step outward (oldest indented, newest furthest left).
        - Vertical cascade with 50px step so each card overlays the bottom of the card above it.
        - Front/newest card raised to the top with full neon red glow.
        """
        if not self.active_cards:
            self.hide()
            return

        n = len(self.active_cards)
        total_h = CARD_HEIGHT + (n - 1) * STEP_Y
        self.setFixedSize(CARD_WIDTH, total_h)

        for i, card in enumerate(self.active_cards):
            offset_from_bottom = (n - 1) - i
            x_pos = offset_from_bottom * STEP_X
            y_pos = i * STEP_Y
            card_w = CARD_WIDTH - x_pos

            card.setGeometry(x_pos, y_pos, card_w, CARD_HEIGHT)
            card.show()
            # Raise newer cards to the front so they overlap previous cards cleanly
            card.raise_()

        self.show()
        self.raise_()
        self.update_position()

    def add_alert(self, alert_data):
        """
        Adds a new detection alert card to the overlapping cascade.
        Each object ID is alerted ONLY ONE TIME (deduplication).
        """
        obj_id = alert_data.get("id")
        if obj_id is not None and obj_id != 0:
            for active in self.active_cards:
                if active.alert_data.get("id") == obj_id:
                    # Already showing a popup for this exact object ID!
                    return

        # Ensure we do not exceed max_cards (evict oldest immediately)
        while len(self.active_cards) >= self.max_cards:
            oldest = self.active_cards.pop(0)
            oldest.dismiss()

        # Demote existing cards so only the newest at the front glows
        for c in self.active_cards:
            c.set_active_highlight(False)

        # Create new card with 3-second auto-dismiss
        card = AlertPopupCard(
            parent=self,
            alert_data=alert_data,
            on_dismiss=self._on_card_dismissed,
            is_newest=True,
            duration_ms=3000
        )
        card.show()
        self.active_cards.append(card)

        self._relayout_cards()

    def _on_card_dismissed(self, card):
        if card in self.active_cards:
            self.active_cards.remove(card)

        if not self.active_cards:
            self.hide()
        else:
            # Highlight the most recent remaining card at the front
            self.active_cards[-1].set_active_highlight(True)
            self._relayout_cards()

    def clear_all(self):
        for c in list(self.active_cards):
            c.dismiss()
        self.active_cards.clear()
        self.hide()


class AlertPopupManager(QObject):
    """
    Central manager for alert popups.
    Coordinates between video streaming widget and camera intrusion detections.
    """
    def __init__(self, parent_widget=None):
        super(AlertPopupManager, self).__init__()
        self.target_widget = None
        self.container = None
        if parent_widget is not None:
            self.attach_to_widget(parent_widget)

    def attach_to_widget(self, widget):
        """
        Attaches the overlay container to the given video streaming widget.
        If the widget has an inner label_image (e.g. DrawableLabel), attaches directly
        to label_image so Qt paints the container on top of the pixmap.
        """
        if widget is None:
            return

        target = getattr(widget, "label_image", widget)
        if target is None:
            target = widget

        if self.target_widget == target and self.container is not None:
            return

        if self.container is not None:
            try:
                self.container.clear_all()
                self.container.setParent(None)
                self.container.deleteLater()
            except Exception:
                pass

        self.target_widget = target
        self.container = AlertPopupContainer(parent=self.target_widget, max_cards=3)
        self.container.update_position()

    def show_alert(self, alert_data):
        """
        Displays an alert for the detected object.
        """
        if self.container is not None:
            self.container.add_alert(alert_data)
            self.container.show()
            self.container.raise_()

    def bring_to_front(self):
        if self.container is not None and self.container.isVisible():
            self.container.raise_()

    def clear(self):
        if self.container is not None:
            self.container.clear_all()
