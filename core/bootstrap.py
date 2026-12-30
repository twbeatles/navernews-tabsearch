import getpass
import hashlib
import logging
import os
import signal
import sys
import threading
import time
import traceback
from datetime import datetime
from typing import Callable, Optional

os.environ.setdefault("QT_AUTO_SCREEN_SCALE_FACTOR", "1")
os.environ.setdefault("QT_ENABLE_HIGHDPI_SCALING", "1")

from PySide6.QtCore import QLibraryInfo, QLockFile, Qt, QTimer, QTranslator
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMessageBox, QSplashScreen

from core.backup import (
    apply_pending_restore_if_any,
    cleanup_applied_pending_restore_files,
)
from core.constants import (
    APP_NAME,
    CONFIG_FILE,
    CRASH_LOG_FILE,
    DATA_DIR,
    DB_FILE,
    INSTANCE_LOCK_FILE,
    INSTANCE_LOCK_FILENAME,
    PENDING_RESTORE_FILE,
    RUNTIME_PATHS,
    VERSION,
    migrate_legacy_runtime_files,
)
from core.logging_setup import configure_logging
from core.protocols import LockFileProtocol
from core.windows_identity import (
    configure_windows_app_identity,
    resolve_runtime_icon_path,
)
from ui.main_window import MainApp

configure_logging()
logger = logging.getLogger(__name__)


def _single_instance_identity() -> str:
    parts = [DATA_DIR]
    try:
        parts.append(getpass.getuser())
    except Exception:
        parts.append(os.environ.get("USERNAME") or os.environ.get("USER") or "")
    getuid = getattr(os, "getuid", None)
    if callable(getuid):
        try:
            parts.append(str(getuid()))
        except Exception:
            pass
    return "|".join(part for part in parts if part)


INSTANCE_SERVER_NAME = (
    "news_scraper_pro_single_instance_"
    f"{hashlib.sha1(_single_instance_identity().encode('utf-8')).hexdigest()[:12]}"
)


def _single_instance_lock_guidance() -> str:
    """중복 실행 안내에 보여줄 잠금 파일 안내문."""
    return (
        "작업 관리자에서 기존 프로세스가 실행 중인지 확인하거나,\n"
        f"잠금 파일({INSTANCE_LOCK_FILENAME})을 확인해 주세요."
    )
INSTANCE_SHOW_COMMAND = "SHOW"


def _notify_existing_instance(timeout_ms: int = 1200) -> bool:
    """동일 앱의 기존 인스턴스에 창 복원 요청을 전달."""
    deadline = time.time() + max(0.2, timeout_ms / 1000.0)
    while time.time() < deadline:
        socket = QLocalSocket()
        socket.connectToServer(INSTANCE_SERVER_NAME)
        if socket.waitForConnected(200):
            try:
                socket.write(INSTANCE_SHOW_COMMAND.encode("utf-8"))
                socket.flush()
                socket.waitForBytesWritten(200)
            finally:
                socket.disconnectFromServer()
            return True
        socket.abort()
        time.sleep(0.08)
    return False


def _setup_instance_server(
    app: QApplication,
    activate_window: Callable[[], object | None],
) -> Optional[QLocalServer]:
    """기존 인스턴스가 복원 요청을 받을 로컬 서버를 시작."""
    QLocalServer.removeServer(INSTANCE_SERVER_NAME)
    server = QLocalServer(app)
    if not server.listen(INSTANCE_SERVER_NAME):
        logger.warning(
            "단일 인스턴스 IPC 서버 시작 실패: %s",
            server.errorString(),
        )
        return None

    def _consume_payload(socket):
        if socket is None:
            return
        if bool(socket.property("_instance_payload_handled")):
            return
        payload = (
            bytes(socket.readAll()).decode("utf-8", errors="ignore").strip().upper()
        )
        if not payload:
            return
        socket.setProperty("_instance_payload_handled", True)
        if payload == INSTANCE_SHOW_COMMAND:
            QTimer.singleShot(0, activate_window)

    def on_new_connection():
        while server.hasPendingConnections():
            socket = server.nextPendingConnection()
            if socket is None:
                continue
            socket.readyRead.connect(lambda s=socket: _consume_payload(s))
            socket.disconnected.connect(socket.deleteLater)
            _consume_payload(socket)

    server.newConnection.connect(on_new_connection)
    return server


def _apply_application_icon(app: QApplication) -> None:
    """Set the window icon before any window, including the startup splash.

    Qt registers its window class from the icon that is current when the first
    window appears. The splash used to be that window, so the taskbar kept the
    generic class icon even after the main window loaded the real one.
    """
    icon_path = resolve_runtime_icon_path()
    if not icon_path:
        return
    app.setWindowIcon(QIcon(icon_path))


def _show_startup_splash(app: QApplication):
    """Show a minimal splash while the database is opened.

    Best-effort: a splash failure must never stop the app from starting, so any
    error here is logged and swallowed.
    """
    try:
        pixmap = QPixmap(420, 120)
        pixmap.fill(QColor(32, 34, 40))
        splash = QSplashScreen(pixmap)
        splash.showMessage(
            f"{APP_NAME} v{VERSION}\n데이터베이스를 준비하는 중입니다...",
            Qt.AlignmentFlag.AlignCenter,
            QColor(235, 237, 240),
        )
        splash.show()
        app.processEvents()
        return splash
    except Exception as e:
        logger.debug("시작 스플래시를 표시하지 못했습니다: %s", e)
        return None


def _resolve_single_instance_conflict(
    instance_lock: LockFileProtocol,
    notifier: Callable[[], bool] = _notify_existing_instance,
) -> str:
    """중복 실행 충돌 해소를 시도하고 상태 코드를 반환."""
    if notifier():
        return "notify_success"

    try:
        instance_lock.removeStaleLockFile()
    except Exception as e:
        logger.warning("stale lock 파일 제거 시도 실패: %s", e)

    if instance_lock.tryLock(0):
        return "stale_recovered"
    return "blocked"


def _install_korean_translator(app: QApplication) -> bool:
    """Qt 표준 버튼과 입력란 메뉴(확인·취소·저장·복사 등)를 한국어로 표시한다."""
    try:
        translator = QTranslator(app)
        directory = QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath)
        if not translator.load("qtbase_ko", directory):
            logger.warning("Qt 한국어 번역을 찾지 못했습니다: %s", directory)
            return False
        return bool(app.installTranslator(translator))
    except Exception as exc:
        logger.warning("Qt 한국어 번역 적용 실패: %s", exc)
        return False


def main():
    """메인 함수 - 안정성 개선 버전 (종료 원인 추적 포함)"""
    app: Optional[QApplication] = None
    window: Optional[MainApp] = None
    instance_lock: Optional[QLockFile] = None
    instance_server: Optional[QLocalServer] = None
    legacy_migration_error = ""

    try:
        migrated_paths = migrate_legacy_runtime_files(runtime_paths=RUNTIME_PATHS)
        if migrated_paths:
            logger.info(
                "레거시 런타임 데이터를 로컬 저장소로 복사했습니다: %s",
                ", ".join(migrated_paths),
            )
    except Exception as e:
        logger.warning("레거시 런타임 데이터 마이그레이션 실패: %s", e)
        legacy_migration_error = str(e)

    def cleanup_instance_state() -> None:
        nonlocal instance_lock, instance_server
        try:
            if instance_lock is not None:
                instance_lock.unlock()
        except Exception:
            pass
        try:
            if instance_server is not None:
                instance_server.close()
                QLocalServer.removeServer(INSTANCE_SERVER_NAME)
        except Exception:
            pass
        instance_lock = None
        instance_server = None

    # 전역 예외 처리기
    def exception_hook(exc_type, exc_value, exc_tb):
        logger.critical("처리되지 않은 예외 발생:")
        logger.critical(
            "".join(traceback.format_exception(exc_type, exc_value, exc_tb))
        )
        # 크래시 로그 파일에도 저장
        try:
            with open(CRASH_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"\n{'=' * 50}\n")
                f.write(f"시간: {datetime.now()}\n")
                f.write("유형: Main Thread Exception\n")
                traceback.print_exception(exc_type, exc_value, exc_tb, file=f)
        except (IOError, OSError) as e:
            logger.error(f"크래시 로그 저장 실패: {e}")

    # 스레드 예외 처리기 (Python 3.8+)
    def thread_exception_hook(args):
        logger.critical(
            f"스레드 예외 발생 ({args.thread.name if args.thread else 'Unknown'}):"
        )
        logger.critical(
            "".join(
                traceback.format_exception(
                    args.exc_type, args.exc_value, args.exc_traceback
                )
            )
        )
        try:
            with open(CRASH_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"\n{'=' * 50}\n")
                f.write(f"시간: {datetime.now()}\n")
                f.write(
                    f"유형: Thread Exception ({args.thread.name if args.thread else 'Unknown'})\n"
                )
                traceback.print_exception(
                    args.exc_type, args.exc_value, args.exc_traceback, file=f
                )
        except (IOError, OSError) as e:
            logger.error(f"크래시 로그 저장 실패: {e}")

    sys.excepthook = exception_hook

    # Python 3.8+ 스레드 예외 훅
    if hasattr(threading, "excepthook"):
        threading.excepthook = thread_exception_hook

    # 윈도우 참조 저장 (시그널 핸들러에서 사용)
    # SIGTERM/SIGINT 핸들러 (외부에서 프로세스 종료 시)
    def signal_handler(signum, frame):
        sig_name = (
            signal.Signals(signum).name if hasattr(signal, "Signals") else str(signum)
        )
        logger.warning(f"외부 종료 신호 수신: {sig_name}")
        try:
            with open(CRASH_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"\n{'=' * 50}\n")
                f.write(f"시간: {datetime.now()}\n")
                f.write(f"유형: Signal Received - {sig_name}\n")
        except (IOError, OSError):
            pass

        if window:
            window._system_shutdown = True
            window._force_close = True
            window.close()
        elif app is not None:
            app.quit()

    # Windows에서는 SIGTERM이 지원될 수 있음
    try:
        signal.signal(signal.SIGTERM, signal_handler)
        signal.signal(signal.SIGINT, signal_handler)
    except (ValueError, OSError) as e:
        logger.warning(f"시그널 핸들러 등록 실패: {e}")

    try:
        logger.info(f"{APP_NAME} v{VERSION} 시작 중...")
        configure_windows_app_identity()

        app = QApplication(sys.argv)
        _apply_application_icon(app)
        _install_korean_translator(app)
        instance_lock = QLockFile(INSTANCE_LOCK_FILE)
        instance_lock.setStaleLockTime(10000)
        if not instance_lock.tryLock(0):
            retry_count = 0
            max_retries = 3
            while True:
                conflict_state = _resolve_single_instance_conflict(instance_lock)
                logger.info("single_instance|status=%s", conflict_state)
                if conflict_state == "notify_success":
                    logger.info(
                        "중복 실행 감지: 기존 인스턴스에 창 복원 요청 전달 후 종료"
                    )
                    sys.exit(0)
                if conflict_state == "stale_recovered":
                    logger.info(
                        "단일 인스턴스 락 복구 성공: stale lock 제거 후 실행 지속"
                    )
                    break

                retry_count += 1
                if retry_count > max_retries:
                    logger.warning(
                        "단일 인스턴스 재시도 횟수 초과 (%d회): 앱 안전 종료",
                        max_retries,
                    )
                    limit_box = QMessageBox()
                    limit_box.setIcon(QMessageBox.Icon.Warning)
                    limit_box.setWindowTitle("실행 불가")
                    limit_box.setText("인스턴스 잠금 해제에 반복 실패했습니다.")
                    limit_box.setInformativeText(_single_instance_lock_guidance())
                    limit_box.setStandardButtons(QMessageBox.StandardButton.Close)
                    limit_box.exec()
                    sys.exit(0)

                message_box = QMessageBox()
                message_box.setIcon(QMessageBox.Icon.Information)
                message_box.setWindowTitle("이미 실행 중")
                message_box.setText(
                    "뉴스 스크래퍼 Pro가 이미 실행 중이거나 잠금 파일이 남아 있습니다."
                )
                message_box.setInformativeText(
                    f"기존 창 복원 요청에 실패했습니다. (재시도 {retry_count}/{max_retries})\n"
                    "잠금 파일 문제일 수 있습니다. 다시 시도할까요?"
                )
                message_box.setStandardButtons(
                    QMessageBox.StandardButton.Retry | QMessageBox.StandardButton.Close
                )
                message_box.setDefaultButton(QMessageBox.StandardButton.Retry)
                reply = message_box.exec()
                if reply != QMessageBox.StandardButton.Retry:
                    logger.info("single_instance|status=blocked")
                    sys.exit(0)

        # 재시작 적용형 백업 복원 처리 (단일 인스턴스 확인 후, DB 초기화 전)
        try:
            cleanup_applied_pending_restore_files(PENDING_RESTORE_FILE)
            if apply_pending_restore_if_any(
                pending_file=PENDING_RESTORE_FILE,
                config_file=CONFIG_FILE,
                db_file=DB_FILE,
            ):
                logger.info("예약된 백업 복원이 시작 시 적용되었습니다.")
        except Exception as e:
            logger.error(f"예약 복원 적용 중 오류: {e}")

        # app.setStyle("Fusion")
        app.setApplicationName(APP_NAME)
        app.setApplicationVersion(VERSION)

        font = app.font()
        font.setFamily("맑은 고딕")
        app.setFont(font)

        # MainApp.__init__ opens the database, which verifies and migrates an
        # archive that grows without bound. That work is short for a normal
        # archive but scales with it, so show something instead of an
        # unresponsive blank screen while it runs.
        splash = _show_startup_splash(app)
        try:
            window = MainApp(runtime_paths=RUNTIME_PATHS)
        finally:
            if splash is not None:
                splash.close()
        instance_server = _setup_instance_server(
            app,
            lambda: window.show_window() if window else None,
        )
        window.show()
        if legacy_migration_error:
            window._status_bar().showMessage(
                "⚠ 레거시 데이터 마이그레이션에 실패했습니다. 로그를 확인해주세요.",
                8000,
            )
            window.show_warning_toast(
                "레거시 데이터 마이그레이션 실패: news_scraper.log를 확인해주세요."
            )

        logger.info(f"{APP_NAME} v{VERSION} 시작됨")

        exit_code = app.exec()
        cleanup_instance_state()
        sys.exit(exit_code)

    except Exception as e:
        error_msg = f"애플리케이션 시작 오류: {e}"
        logger.error(error_msg)
        traceback.print_exc()
        cleanup_instance_state()

        # 크래시 로그 파일에 기록
        try:
            with open(CRASH_LOG_FILE, "a", encoding="utf-8") as f:
                f.write(f"\n{'=' * 50}\n")
                f.write(f"시간: {datetime.now()}\n")
                f.write(f"오류: {error_msg}\n")
                f.write(traceback.format_exc())
        except (IOError, OSError):
            pass

        # 메시지 박스 표시 (가능한 경우)
        try:
            # QApplication은 이미 전역으로 import 되어 있음
            # 만약 QApplication이 없다면 이 부분도 실패하겠지만, main 진입했다면 import는 성공한 상태임
            app_instance = QApplication.instance()
            app = (
                app_instance
                if isinstance(app_instance, QApplication)
                else QApplication(sys.argv)
            )
            QMessageBox.critical(
                None,
                "시작 오류",
                f"프로그램을 시작할 수 없습니다:\n\n{str(e)}\n\n자세한 내용은 {CRASH_LOG_FILE}를 확인하세요.",
            )
        except Exception:
            pass

        sys.exit(1)
