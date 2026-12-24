from collections import deque
from typing import Deque, Optional, Tuple

from PySide6.QtCore import QEasingCurve, QPropertyAnimation, Qt, QTimer
from PySide6.QtWidgets import QGraphicsOpacityEffect, QLabel, QWidget

from ui.styles import Colors, ToastType, UIConstants
from ui.styles_support import Typography


class ToastQueue:
    """토스트 메시지 큐 관리 - 유형별 스타일 지원"""

    def __init__(self, parent: QWidget):
        self.parent = parent
        self.queue: Deque[Tuple[str, ToastType]] = deque()
        self.current_toast: Optional["ToastMessage"] = None
        self.y_offset = 100

    def add(self, message: str, toast_type: ToastType = ToastType.INFO):
        """토스트 메시지 추가"""
        self.queue.append((message, toast_type))
        if self.current_toast is None:
            self._show_next()

    def _show_next(self):
        """다음 토스트 표시"""
        if not self.queue:
            self.current_toast = None
            return

        message, toast_type = self.queue.popleft()
        self.current_toast = ToastMessage(self.parent, message, self, toast_type)

    def on_toast_finished(self):
        """토스트 종료 시 호출"""
        self.current_toast = None
        self._show_next()


class ToastMessage(QLabel):
    """화면에 잠시 나타났다 사라지는 알림 메시지 - 유형별 스타일 지원"""

    BACKGROUNDS = {
        ToastType.INFO: Colors.TOAST_INFO,
        ToastType.SUCCESS: Colors.TOAST_SUCCESS,
        ToastType.WARNING: Colors.TOAST_WARNING,
        ToastType.ERROR: Colors.TOAST_ERROR,
    }
    MAX_WIDTH = 560
    SIDE_MARGIN = 24
    MAX_DURATION_MS = 7000

    def __init__(
        self,
        parent: QWidget,
        message: str,
        queue: ToastQueue,
        toast_type: ToastType = ToastType.INFO,
    ):
        # 아이콘 추가 (SUCCESS 메시지에는 이미 ✓가 있을 수 있으므로 조건부)
        display_message = message
        if toast_type == ToastType.ERROR and not message.startswith("✗"):
            display_message = f"✗ {message}"
        elif toast_type == ToastType.WARNING and not message.startswith("⚠"):
            display_message = f"⚠ {message}"

        super().__init__(display_message, parent)
        self.queue = queue
        self.toast_type = toast_type

        self.setWindowFlags(Qt.WindowType.FramelessWindowHint | Qt.WindowType.SubWindow)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)

        background = self.BACKGROUNDS.get(toast_type, Colors.TOAST_INFO)
        self.setStyleSheet(f"""
            background-color: {background};
            color: {Colors.TOAST_TEXT};
            padding: 10px 18px;
            border: 1px solid rgba(255, 255, 255, 60);
            border-radius: 8px;
            font-family: {Typography.FONT_FAMILY};
            font-size: 10pt;
            font-weight: 600;
        """)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._fit_to_parent()

        self.update_position()

        self.opacity_effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.opacity_effect)

        self.anim_in = QPropertyAnimation(self.opacity_effect, b"opacity", self)
        self.anim_in.setDuration(UIConstants.ANIMATION_DURATION)
        self.anim_in.setStartValue(0.0)
        self.anim_in.setEndValue(1.0)
        self.anim_in.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.anim_in.start()

        self.show()

        self.timer = QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.fade_out)
        self.timer.start(self.duration_for(display_message))

    @classmethod
    def duration_for(cls, message: str) -> int:
        """긴 문장은 읽을 시간을 더 준다(글자당 약 80ms)."""
        return max(
            UIConstants.TOAST_DURATION, min(cls.MAX_DURATION_MS, len(message) * 80)
        )

    def _fit_to_parent(self):
        """창보다 넓은 메시지는 줄바꿈해 양끝이 잘리지 않게 한다."""
        self.setWordWrap(False)
        self.setMinimumWidth(0)
        self.setMaximumWidth(16777215)
        width = self.sizeHint().width()
        parent = self.parentWidget()
        limit = self.MAX_WIDTH
        if parent is not None:
            limit = min(limit, max(200, parent.width() - 2 * self.SIDE_MARGIN))
        if width > limit:
            self.setWordWrap(True)
            self.setFixedWidth(limit)
            self.resize(limit, self.heightForWidth(limit))
        else:
            self.adjustSize()

    def update_position(self):
        """부모 크기 변경에 대응하는 위치 업데이트"""
        parent = self.parentWidget()
        if parent is not None:
            self._fit_to_parent()
            p_rect = parent.rect()
            self.move(
                p_rect.center().x() - self.width() // 2,
                p_rect.bottom() - self.queue.y_offset - max(0, self.height() - 40),
            )

    def fade_out(self):
        """페이드 아웃 애니메이션"""
        self.anim_out = QPropertyAnimation(self.opacity_effect, b"opacity", self)
        self.anim_out.setDuration(400)
        self.anim_out.setStartValue(1.0)
        self.anim_out.setEndValue(0.0)
        self.anim_out.setEasingCurve(QEasingCurve.Type.InCubic)
        self.anim_out.finished.connect(self.on_finished)
        self.anim_out.start()

    def on_finished(self):
        """애니메이션 종료 후 정리 - 메모리 누수 방지 개선"""
        try:
            # 타이머 정리
            if hasattr(self, "timer") and self.timer and self.timer.isActive():
                self.timer.stop()
            # 애니메이션 정리
            if hasattr(self, "anim_out"):
                self.anim_out.stop()
                self.anim_out.deleteLater()
            if hasattr(self, "anim_in"):
                self.anim_in.stop()
                self.anim_in.deleteLater()
            # opacity_effect 정리
            if hasattr(self, "opacity_effect") and self.opacity_effect:
                self.opacity_effect.deleteLater()
        except RuntimeError:
            pass  # 이미 삭제된 경우
        finally:
            queue = self.queue  # 참조 미리 저장 (안전성)
            self.close()
            self.deleteLater()
            if queue:
                queue.on_toast_finished()
