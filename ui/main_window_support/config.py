# pyright: reportAttributeAccessIssue=false, reportArgumentType=false
from __future__ import annotations

import logging
import os
from typing import Any, Dict, Optional

from PySide6.QtCore import QRect
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from core.automation_rules import normalize_automation_rules
from core.config_store import (
    AppConfig,
    default_config,
    encode_client_secret_for_storage,
    load_config_file,
    resolve_client_secret_for_runtime,
    save_primary_config_file,
)
from core.constants import ICON_FILE, ICON_PNG
from core.content_filters import normalize_publisher_filter_lists
from core.naver_api import normalize_api_sort
from core.publisher_aliases import normalize_publisher_aliases
from core.startup import StartupManager
from core.windows_identity import assign_window_class_icon, resolve_runtime_icon_path
from ui.main_window_support.auto_backup import _MainWindowAutoBackupMixin

logger = logging.getLogger(__name__)


class _MainWindowConfigMixin(_MainWindowAutoBackupMixin):
    def set_application_icon(self):
        """애플리케이션 아이콘 설정"""
        icon_path = self._resolve_icon_path()

        if icon_path and os.path.exists(icon_path):
            app_icon = QIcon(icon_path)
            self.setWindowIcon(app_icon)
            QApplication.setWindowIcon(app_icon)
            try:
                assign_window_class_icon(int(self.winId()))
            except Exception as exc:
                logger.warning("창 클래스 아이콘을 적용하지 못했습니다: %s", exc)
        else:
            logger.warning(
                "아이콘 파일을 찾을 수 없습니다: %s 또는 %s", ICON_FILE, ICON_PNG
            )
            logger.warning("실행 파일과 같은 폴더에 아이콘 파일을 배치하세요.")

    def _resolve_icon_path(self):
        """런타임 환경(소스/onefile/onedir)에 맞는 아이콘 경로 해석"""
        return resolve_runtime_icon_path(
            extra_dirs=[
                os.path.dirname(os.path.abspath(__file__)),
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            ]
        )

    def load_config(self):
        """설정 로드"""
        loaded_cfg: Optional[AppConfig] = None
        try:
            loaded_cfg = load_config_file(self.runtime_paths.config_file)
        except Exception as exc:
            logger.error("설정 로드 오류 (Config Load Error): %s", exc)
            QMessageBox.warning(
                self,
                "설정 로드 오류",
                f"설정 파일을 읽는 중 오류가 발생했습니다.\n기본 설정으로 시작합니다.\n\n{str(exc)}",
            )

        if loaded_cfg is None:
            loaded_cfg = default_config()

        settings = loaded_cfg.get("app_settings", {})
        resolved_client_secret, _ = resolve_client_secret_for_runtime(settings)
        try:
            from core.config_store_support.secrets import (
                should_warn_plain_client_secret_storage,
            )

            self._pending_plain_secret_warning = bool(
                resolved_client_secret
            ) and should_warn_plain_client_secret_storage(settings)
        except Exception:
            self._pending_plain_secret_warning = False
        self.config = {
            "client_id": settings.get("client_id", ""),
            "client_secret": resolved_client_secret,
            "client_secret_enc": settings.get("client_secret_enc", ""),
            "client_secret_storage": settings.get("client_secret_storage", "plain"),
            "theme": settings.get("theme_index", 0),
            "interval": settings.get("refresh_interval_index", 2),
            "auto_backup_minutes": settings.get("auto_backup_minutes", 60),
            "tabs": loaded_cfg.get("tabs", []),
            "notification_enabled": settings.get("notification_enabled", True),
            "alert_keywords": settings.get("alert_keywords", []),
            "sound_enabled": settings.get("sound_enabled", True),
            "minimize_to_tray": settings.get("minimize_to_tray", True),
            "close_to_tray": settings.get("close_to_tray", True),
            "start_minimized": settings.get("start_minimized", False),
            "auto_start_enabled": settings.get("auto_start_enabled", False),
            "notify_on_refresh": settings.get("notify_on_refresh", False),
            "window_geometry": settings.get("window_geometry"),
            "search_history": loaded_cfg.get("search_history", []),
            "api_timeout": settings.get("api_timeout", 15),
            "api_sort": normalize_api_sort(settings.get("api_sort", "date")),
            "refresh_page_count": settings.get("refresh_page_count", 1),
            "blocked_publishers": settings.get("blocked_publishers", []),
            "preferred_publishers": settings.get("preferred_publishers", []),
            "cloud_sync_enabled": settings.get("cloud_sync_enabled", True),
            "cloud_sync_dir": settings.get("cloud_sync_dir", ""),
            "cloud_sync_interval_minutes": settings.get(
                "cloud_sync_interval_minutes", 30
            ),
            "tombstone_retention_days": settings.get("tombstone_retention_days", 90),
            "keyword_groups": loaded_cfg.get("keyword_groups", {}),
            "pagination_state": loaded_cfg.get("pagination_state", {}),
            "pagination_totals": loaded_cfg.get("pagination_totals", {}),
            "saved_searches": loaded_cfg.get("saved_searches", {}),
            "tab_refresh_policies": loaded_cfg.get("tab_refresh_policies", {}),
            "automation_rules": loaded_cfg.get("automation_rules", []),
            "publisher_aliases": loaded_cfg.get("publisher_aliases", {}),
        }

        self.client_id = self.config["client_id"]
        self.client_secret = self.config["client_secret"]
        self.theme_idx = self.config["theme"]
        self.interval_idx = self.config["interval"]
        self.auto_backup_minutes = int(self.config.get("auto_backup_minutes", 60) or 0)
        self.tabs_data = self.config["tabs"]
        self.notification_enabled = self.config.get("notification_enabled", True)
        self.alert_keywords = self.config.get("alert_keywords", [])
        self.sound_enabled = self.config.get("sound_enabled", True)

        self.minimize_to_tray = self.config.get("minimize_to_tray", True)
        self.close_to_tray = self.config.get("close_to_tray", True)
        self.start_minimized = self.config.get("start_minimized", False)
        self.auto_start_enabled = self.config.get("auto_start_enabled", False)
        self._saved_geometry = self.config.get("window_geometry", None)
        self.notify_on_refresh = self.config.get("notify_on_refresh", False)
        self.search_history = self.config.get("search_history", [])
        self.api_timeout = self.config.get("api_timeout", 15)
        self.api_sort = normalize_api_sort(self.config.get("api_sort", "date"))
        self.refresh_page_count = self.config.get("refresh_page_count", 1)
        self.cloud_sync_enabled = bool(self.config.get("cloud_sync_enabled", True))
        self.cloud_sync_dir = str(self.config.get("cloud_sync_dir", "") or "")
        self.cloud_sync_interval_minutes = int(
            self.config.get("cloud_sync_interval_minutes", 30) or 30
        )
        self.tombstone_retention_days = int(
            self.config.get("tombstone_retention_days", 90) or 0
        )
        self.blocked_publishers, self.preferred_publishers = (
            normalize_publisher_filter_lists(
                self.config.get("blocked_publishers", []),
                self.config.get("preferred_publishers", []),
            )
        )
        self.saved_searches = dict(self.config.get("saved_searches", {}))
        self.automation_rules = normalize_automation_rules(
            self.config.get("automation_rules", [])
        )
        self.publisher_aliases = normalize_publisher_aliases(
            self.config.get("publisher_aliases", {})
        )
        canonicalize_policies = getattr(
            self, "_canonicalize_tab_refresh_policies", None
        )
        raw_tab_refresh_policies = dict(self.config.get("tab_refresh_policies", {}))
        if callable(canonicalize_policies):
            self.tab_refresh_policies = canonicalize_policies(
                raw_tab_refresh_policies,
                known_keywords=list(self.tabs_data),
            )
        else:
            self.tab_refresh_policies = raw_tab_refresh_policies
        self.keyword_group_manager.groups = (
            self.keyword_group_manager._normalize_groups(
                self.config.get("keyword_groups", {})
            )
        )
        raw_pagination_state = self.config.get("pagination_state", {})
        self._fetch_cursor_by_key = {
            str(fetch_key): int(start_idx)
            for fetch_key, start_idx in (
                raw_pagination_state.items()
                if isinstance(raw_pagination_state, dict)
                else []
            )
            if isinstance(fetch_key, str)
            and fetch_key.strip()
            and isinstance(start_idx, int)
            and start_idx > 0
        }
        raw_pagination_totals = self.config.get("pagination_totals", {})
        self._fetch_total_by_key = {
            str(fetch_key): int(total)
            for fetch_key, total in (
                raw_pagination_totals.items()
                if isinstance(raw_pagination_totals, dict)
                else []
            )
            if isinstance(fetch_key, str)
            and fetch_key.strip()
            and isinstance(total, int)
            and total >= 0
        }
        if not hasattr(self, "_pending_plain_secret_warning"):
            self._pending_plain_secret_warning = False

        if StartupManager.is_available():
            startup_status = StartupManager.get_startup_status(
                start_minimized=self.start_minimized
            )
            self.auto_start_enabled = bool(startup_status.get("is_healthy", False))

    def save_config(self):
        """설정 저장"""
        tab_names = [tab.keyword for _index, tab in self._iter_news_tabs(start_index=1)]

        secret_payload = encode_client_secret_for_storage(self.client_secret)
        blocked_publishers, preferred_publishers = normalize_publisher_filter_lists(
            getattr(self, "blocked_publishers", []),
            getattr(self, "preferred_publishers", []),
        )
        data: AppConfig = {
            "app_settings": {
                "client_id": self.client_id,
                "client_secret": secret_payload.get("client_secret", ""),
                "client_secret_enc": secret_payload.get("client_secret_enc", ""),
                "client_secret_storage": secret_payload.get(
                    "client_secret_storage", "plain"
                ),
                "theme_index": self.theme_idx,
                "refresh_interval_index": self.interval_idx,
                "auto_backup_minutes": self.auto_backup_minutes,
                "notification_enabled": self.notification_enabled,
                "alert_keywords": self.alert_keywords,
                "sound_enabled": self.sound_enabled,
                "minimize_to_tray": self.minimize_to_tray,
                "close_to_tray": self.close_to_tray,
                "start_minimized": self.start_minimized,
                "auto_start_enabled": self.auto_start_enabled,
                "notify_on_refresh": self.notify_on_refresh,
                "api_timeout": self.api_timeout,
                "api_sort": normalize_api_sort(getattr(self, "api_sort", "date")),
                "refresh_page_count": getattr(self, "refresh_page_count", 1),
                "blocked_publishers": blocked_publishers,
                "preferred_publishers": preferred_publishers,
                "cloud_sync_enabled": bool(getattr(self, "cloud_sync_enabled", True)),
                "cloud_sync_dir": str(getattr(self, "cloud_sync_dir", "") or ""),
                "cloud_sync_interval_minutes": int(
                    getattr(self, "cloud_sync_interval_minutes", 30) or 30
                ),
                "tombstone_retention_days": int(
                    getattr(self, "tombstone_retention_days", 90) or 0
                ),
                "window_geometry": {
                    "x": self.x(),
                    "y": self.y(),
                    "width": self.width(),
                    "height": self.height(),
                },
            },
            "tabs": tab_names,
            "search_history": self.search_history,
            "keyword_groups": self.keyword_group_manager.groups,
            "pagination_state": {
                str(fetch_key): max(1, min(1000, int(start_idx)))
                for fetch_key, start_idx in self._fetch_cursor_by_key.items()
                if isinstance(fetch_key, str)
                and fetch_key.strip()
                and isinstance(start_idx, int)
                and start_idx > 0
            },
            "pagination_totals": {
                str(fetch_key): int(total)
                for fetch_key, total in self._fetch_total_by_key.items()
                if isinstance(fetch_key, str)
                and fetch_key.strip()
                and isinstance(total, int)
                and total >= 0
            },
            "saved_searches": dict(getattr(self, "saved_searches", {})),
            "tab_refresh_policies": (
                self._canonicalize_tab_refresh_policies(
                    getattr(self, "tab_refresh_policies", {}),
                    known_keywords=tab_names,
                )
                if hasattr(self, "_canonicalize_tab_refresh_policies")
                else dict(getattr(self, "tab_refresh_policies", {}))
            ),
            "automation_rules": normalize_automation_rules(
                getattr(self, "automation_rules", [])
            ),
            "publisher_aliases": normalize_publisher_aliases(
                getattr(self, "publisher_aliases", {})
            ),
        }

        try:
            save_primary_config_file(self._config_path_for_persistence(), data)
            try:
                from core.config_store_support.secrets import (
                    should_warn_plain_client_secret_storage,
                )

                if should_warn_plain_client_secret_storage(
                    data.get("app_settings", {})
                ):
                    self.show_warning_toast(
                        "API Client Secret이 평문으로 저장되었습니다. config 파일 접근 권한을 확인해주세요."
                    )
            except Exception as exc:
                logger.debug("Plain secret save warning skipped: %s", exc)
        except Exception as exc:
            logger.error("설정 저장 오류 (Config Save Error): %s", exc)
            QMessageBox.warning(
                self,
                "저장 오류",
                f"설정을 저장하는 중 오류가 발생했습니다:\n\n{str(exc)}",
            )

    def _show_startup_health_notices(self) -> None:
        db = getattr(self, "db", None)
        if (
            db is not None
            and getattr(db, "startup_integrity_state", "ok") == "unreadable"
        ):
            detail = str(getattr(db, "startup_integrity_detail", "") or "").strip()
            message = (
                "데이터베이스 파일에 접근하지 못했습니다. "
                "다른 프로그램이 DB를 사용 중이거나 일시적으로 잠겨 있을 수 있습니다."
            )
            if detail:
                message = f"{message} ({detail})"
            self.show_warning_toast(message)
            self._status_bar().showMessage(f"⚠ {message}", 8000)

        if getattr(self, "_pending_plain_secret_warning", False):
            self.show_warning_toast(
                "API Client Secret이 평문으로 저장되어 있습니다. config 파일 보호에 주의하세요."
            )
            self._pending_plain_secret_warning = False

    def apply_auto_backup_interval(self) -> None:
        timer = getattr(self, "_auto_backup_timer", None)
        if timer is None:
            return
        try:
            timer.stop()
            minutes = int(getattr(self, "auto_backup_minutes", 60) or 0)
            if minutes <= 0:
                logger.info("주기 자동 백업 비활성화")
                return
            timer.setInterval(minutes * 60 * 1000)
            timer.start()
            logger.info("주기 자동 백업 설정: %s분", minutes)
        except Exception as exc:
            logger.warning("주기 자동 백업 타이머 설정 실패: %s", exc)

    def _get_available_screen_geometry(self) -> QRect:
        screen = self.screen() or QApplication.primaryScreen()
        if screen:
            rect = screen.availableGeometry()
            if rect.width() > 0 and rect.height() > 0:
                return rect
        return QRect(0, 0, 1366, 900)

    def _build_default_window_geometry(self) -> Dict[str, int]:
        screen_rect = self._get_available_screen_geometry()
        min_width = min(980, screen_rect.width())
        min_height = min(700, screen_rect.height())

        width = int(screen_rect.width() * 0.92)
        height = int(screen_rect.height() * 0.88)
        width = max(min_width, min(width, screen_rect.width()))
        height = max(min_height, min(height, screen_rect.height()))

        x = screen_rect.x() + max(0, (screen_rect.width() - width) // 2)
        y = screen_rect.y() + max(0, (screen_rect.height() - height) // 2)
        return {"x": x, "y": y, "width": width, "height": height}

    def _normalize_window_geometry(
        self, raw_geometry: Optional[Dict[str, Any]]
    ) -> Dict[str, int]:
        default_geometry = self._build_default_window_geometry()
        if not isinstance(raw_geometry, dict):
            return default_geometry

        screen_rect = self._get_available_screen_geometry()

        def _to_int(value: Any, fallback: int) -> int:
            try:
                return int(value)
            except (TypeError, ValueError):
                return fallback

        width = _to_int(raw_geometry.get("width"), default_geometry["width"])
        height = _to_int(raw_geometry.get("height"), default_geometry["height"])
        x = _to_int(raw_geometry.get("x"), default_geometry["x"])
        y = _to_int(raw_geometry.get("y"), default_geometry["y"])

        min_width = min(600, screen_rect.width())
        min_height = min(400, screen_rect.height())
        width = max(min_width, min(width, screen_rect.width()))
        height = max(min_height, min(height, screen_rect.height()))

        max_x = screen_rect.x() + max(0, screen_rect.width() - width)
        max_y = screen_rect.y() + max(0, screen_rect.height() - height)
        x = max(screen_rect.x(), min(x, max_x))
        y = max(screen_rect.y(), min(y, max_y))

        return {"x": x, "y": y, "width": width, "height": height}
