from __future__ import annotations

import csv
import json
import logging
import os
import re
import tempfile
from datetime import datetime
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from core.content_filters import truncate_note
from core.publisher_aliases import canonical_publisher
from core.workers import DBQueryScope
from ui.dialog_adapters import get_dialog_adapter

if TYPE_CHECKING:
    pass

logger = logging.getLogger(__name__)
EXPORT_CHUNK_SIZE = 500
_SPREADSHEET_FORMULA_PREFIX = re.compile(r"^[\s\x00-\x1f]*[=+\-@]")


def default_export_dir() -> str:
    """내보내기 저장 대화상자의 초기 디렉터리(문서 폴더 우선)."""
    try:
        from PySide6.QtCore import QStandardPaths

        documents = QStandardPaths.writableLocation(
            QStandardPaths.StandardLocation.DocumentsLocation
        )
        if documents and os.path.isdir(documents):
            return os.path.abspath(documents)
    except Exception:
        pass
    home = os.path.expanduser("~")
    if home and os.path.isdir(home):
        return os.path.abspath(home)
    return os.path.abspath(os.getcwd())

_EXPORT_FORMAT_EXTENSIONS = (
    ("json", (".json",)),
    ("markdown", (".md", ".markdown")),
    ("csv", (".csv",)),
)
_EXPORT_DEFAULT_EXTENSION = {"json": ".json", "markdown": ".md", "csv": ".csv"}


def _format_from_file_name(name: str) -> Optional[str]:
    lowered = str(name or "").strip().lower()
    for fmt, exts in _EXPORT_FORMAT_EXTENSIONS:
        if any(lowered.endswith(ext) for ext in exts):
            return fmt
    return None


def _format_from_filter_text(selected_filter: str) -> Optional[str]:
    lowered = str(selected_filter or "").lower()
    if "json" in lowered:
        return "json"
    if "markdown" in lowered or "*.md" in lowered:
        return "markdown"
    if "csv" in lowered:
        return "csv"
    return None


def resolve_export_target(
    fname: str, selected_filter: str = ""
) -> tuple[str, str, bool]:
    """저장 대화상자 결과에서 (형식, 최종 경로, 경로 확정 필요 여부)를 구한다.

    알려진 형식 필터가 선택되면 그 형식을 우선하고, 확장자가 비었거나
    필터와 충돌하면 필터 형식에 맞는 확장자로 바꾼 뒤 저장 전에 최종
    경로를 사용자에게 확인하도록 needs_confirm=True를 반환한다.
    """
    name = str(fname or "").strip()
    filter_format = _format_from_filter_text(selected_filter)
    name_format = _format_from_file_name(name)
    if filter_format is not None:
        wanted_ext = _EXPORT_DEFAULT_EXTENSION[filter_format]
        if name.lower().endswith(wanted_ext):
            return filter_format, name, False
        stem, _dot, _old_ext = name.rpartition(".")
        base = stem if _dot and "/" not in _old_ext and "\\" not in _old_ext else name
        return filter_format, base + wanted_ext, True
    if name_format is not None:
        return name_format, name, False
    return "csv", name + ".csv", True


def _dialogs_for(target: Any):
    return get_dialog_adapter(target)


def _spreadsheet_safe_csv_cell(value: Any) -> str:
    text = str(value or "")
    return "'" + text if _SPREADSHEET_FORMULA_PREFIX.match(text) else text


def _unsanitize_imported_csv_cell(value: Any) -> str:
    """내보내기 때 붙은 수식 이스케이프(`'`) 하나를 벗긴다.

    내보내기는 수식으로 오인될 셀에만 `'`를 붙이므로, 벗기기도 그 경우에만
    역연산이 된다. 원래부터 `'`로 시작하던 일반 텍스트(`'hello` 등)는 뒤가
    수식 패턴이 아니라 그대로 둔다.
    """
    text = str(value or "")
    if text.startswith("'") and _SPREADSHEET_FORMULA_PREFIX.match(text[1:]):
        return text[1:]
    return text


def _export_row(item: Dict[str, Any]) -> List[str]:
    return [
        _spreadsheet_safe_csv_cell(item.get("title", "")),
        _spreadsheet_safe_csv_cell(item.get("link", "")),
        _spreadsheet_safe_csv_cell(item.get("pubDate", "")),
        _spreadsheet_safe_csv_cell(item.get("publisher", "")),
        _spreadsheet_safe_csv_cell(item.get("description", "")),
        "읽음" if item.get("is_read") else "안읽음",
        "북마크" if item.get("is_bookmarked") else "",
        _spreadsheet_safe_csv_cell(item.get("notes", "")),
        "중복" if item.get("is_duplicate", 0) else "",
        _spreadsheet_safe_csv_cell(item.get("tags", "")),
        _spreadsheet_safe_csv_cell(item.get("originallink", "")),
    ]


def _markdown_escape(value: Any) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n").strip()
    return text.replace("|", "\\|")


def _markdown_link_text(value: Any) -> str:
    """Escape text used inside a [...] link label.

    An article title containing brackets would otherwise terminate the label
    early and break the rendered link.
    """
    return (
        _markdown_escape(value)
        .replace("\\", "\\\\")
        .replace("[", "\\[")
        .replace("]", "\\]")
    )


def _markdown_link_target(value: Any) -> str:
    """Wrap a URL for use inside (...) so parentheses cannot terminate it."""
    url = str(value or "").strip()
    if not url:
        return ""
    # Angle brackets are the Markdown-sanctioned way to quote a URL containing
    # parentheses; strip any that are already present so they cannot escape.
    return "<" + url.replace("<", "%3C").replace(">", "%3E") + ">"


def _export_item_markdown(
    item: Dict[str, Any], aliases: Optional[Dict[str, str]] = None
) -> str:
    title = str(item.get("title", "") or "(제목 없음)").strip()
    link = str(item.get("link", "") or "").strip()
    publisher = canonical_publisher(item.get("publisher", ""), aliases or {}) or str(
        item.get("publisher", "") or ""
    )
    date = str(item.get("pubDate", "") or "").strip()
    tags = str(item.get("tags", "") or "").strip()
    notes = str(item.get("notes", "") or "").strip()
    description = str(item.get("description", "") or "").strip()
    state = ["읽음" if item.get("is_read") else "안읽음"]
    if item.get("is_bookmarked"):
        state.append("북마크")
    if item.get("is_duplicate"):
        state.append("중복")
    title_line = (
        f"### [{_markdown_link_text(title)}]({_markdown_link_target(link)})"
        if link
        else f"### {_markdown_escape(title)}"
    )
    lines = [
        title_line,
        f"- 날짜: {_markdown_escape(date)}",
        f"- 출처: {_markdown_escape(publisher)}",
        f"- 상태: {_markdown_escape(', '.join(state))}",
    ]
    originallink = str(item.get("originallink", "") or "").strip()
    if originallink and originallink != link:
        lines.append(f"- 원문: {_markdown_link_target(originallink)}")
    if tags:
        lines.append(f"- 태그: {_markdown_escape(tags)}")
    if description:
        lines.extend(["", description])
    if notes:
        lines.extend(["", f"> 메모: {_markdown_escape(notes)}"])
    return "\n".join(lines).strip()


def export_items_to_csv(
    items: List[Dict[str, Any]],
    output_path: str,
    keyword: str,
) -> Dict[str, Any]:
    directory = os.path.dirname(os.path.abspath(output_path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".export_", suffix=".tmp", dir=directory)
    written = 0

    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "제목",
                    "링크",
                    "날짜",
                    "출처",
                    "요약",
                    "읽음",
                    "북마크",
                    "메모",
                    "중복",
                    "태그",
                    "원문링크",
                ]
            )
            for item in items:
                writer.writerow(_export_row(item))
                written += 1
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, output_path)
        return {"count": written, "path": output_path, "keyword": keyword}
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def export_items_to_markdown(
    items: List[Dict[str, Any]],
    output_path: str,
    keyword: str,
    *,
    publisher_aliases: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    directory = os.path.dirname(os.path.abspath(output_path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".export_", suffix=".tmp", dir=directory)
    written = 0
    try:
        with os.fdopen(fd, "w", newline="\n", encoding="utf-8") as f:
            f.write(f"# 뉴스 Digest - {keyword or '뉴스'}\n\n")
            f.write(f"- 생성: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"- 항목 수: {len(items)}\n\n")
            for item in items:
                f.write(_export_item_markdown(item, publisher_aliases))
                f.write("\n\n")
                written += 1
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, output_path)
        return {
            "count": written,
            "path": output_path,
            "keyword": keyword,
            "format": "markdown",
        }
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def export_items_to_json(
    items: List[Dict[str, Any]],
    output_path: str,
    keyword: str,
) -> Dict[str, Any]:
    directory = os.path.dirname(os.path.abspath(output_path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".export_", suffix=".tmp", dir=directory)
    payload = {
        "keyword": keyword,
        "exported_at": datetime.now().isoformat(),
        "count": len(items),
        "items": items,
    }
    try:
        with os.fdopen(fd, "w", newline="\n", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, output_path)
        return {
            "count": len(items),
            "path": output_path,
            "keyword": keyword,
            "format": "json",
        }
    except Exception:
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def export_scope_to_csv(
    context,
    db_manager,
    scope: DBQueryScope,
    output_path: str,
    keyword: str,
    chunk_size: int = EXPORT_CHUNK_SIZE,
) -> Dict[str, Any]:
    if hasattr(db_manager, "iter_news_snapshot_batches"):
        total_count, batch_iter = db_manager.iter_news_snapshot_batches(
            scope,
            chunk_size=max(1, int(chunk_size)),
        )
    else:
        total_count = int(db_manager.count_news(**scope.count_kwargs()))
        batch_iter = None
    try:
        context.report(
            current=0,
            total=total_count,
            message="내보내기 준비 중...",
            payload={"stage": "count"},
        )
        context.check_cancelled()

        if total_count <= 0:
            raise ValueError("내보낼 뉴스가 없습니다.")
    except Exception:
        close_batch_iter = getattr(batch_iter, "close", None)
        if callable(close_batch_iter):
            close_batch_iter()
        raise

    directory = os.path.dirname(os.path.abspath(output_path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".export_", suffix=".tmp", dir=directory)
    written = 0

    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.writer(f)
            writer.writerow(
                [
                    "제목",
                    "링크",
                    "날짜",
                    "출처",
                    "요약",
                    "읽음",
                    "북마크",
                    "메모",
                    "중복",
                    "태그",
                    "원문링크",
                ]
            )

            if batch_iter is None:

                def _fallback_iter():
                    offset = 0
                    while written < total_count:
                        rows = db_manager.fetch_news(
                            limit=max(1, int(chunk_size)),
                            offset=max(0, int(offset)),
                            **scope.fetch_kwargs(),
                        )
                        if not rows:
                            break
                        offset += len(rows)
                        yield rows

                batch_iter = _fallback_iter()

            for rows in batch_iter:
                context.check_cancelled()
                if not rows:
                    break

                for item in rows:
                    context.check_cancelled()
                    writer.writerow(_export_row(item))
                    written += 1

                f.flush()
                os.fsync(f.fileno())
                context.report(
                    current=written,
                    total=total_count,
                    message=f"CSV 내보내는 중... ({written}/{total_count})",
                    payload={"stage": "write", "written": written, "path": output_path},
                )

        os.replace(tmp_path, output_path)
        return {"count": written, "path": output_path, "keyword": keyword}
    except Exception:
        close_batch_iter = getattr(batch_iter, "close", None)
        if callable(close_batch_iter):
            close_batch_iter()
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def export_scope_to_markdown(
    context,
    db_manager,
    scope: DBQueryScope,
    output_path: str,
    keyword: str,
    chunk_size: int = EXPORT_CHUNK_SIZE,
    *,
    publisher_aliases: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    if hasattr(db_manager, "iter_news_snapshot_batches"):
        total_count, batch_iter = db_manager.iter_news_snapshot_batches(
            scope,
            chunk_size=max(1, int(chunk_size)),
        )
    else:
        total_count = int(db_manager.count_news(**scope.count_kwargs()))
        batch_iter = None
    try:
        context.report(
            current=0,
            total=total_count,
            message="Markdown 준비 중...",
            payload={"stage": "count"},
        )
        context.check_cancelled()
        if total_count <= 0:
            raise ValueError("내보낼 뉴스가 없습니다.")
    except Exception:
        close_batch_iter = getattr(batch_iter, "close", None)
        if callable(close_batch_iter):
            close_batch_iter()
        raise

    directory = os.path.dirname(os.path.abspath(output_path)) or "."
    os.makedirs(directory, exist_ok=True)
    fd, tmp_path = tempfile.mkstemp(prefix=".export_", suffix=".tmp", dir=directory)
    written = 0

    try:
        with os.fdopen(fd, "w", newline="\n", encoding="utf-8") as f:
            f.write(f"# 뉴스 Digest - {keyword or '뉴스'}\n\n")
            f.write(f"- 생성: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n")
            f.write(f"- 항목 수: {total_count}\n\n")

            if batch_iter is None:

                def _fallback_iter():
                    offset = 0
                    while written < total_count:
                        rows = db_manager.fetch_news(
                            limit=max(1, int(chunk_size)),
                            offset=max(0, int(offset)),
                            **scope.fetch_kwargs(),
                        )
                        if not rows:
                            break
                        offset += len(rows)
                        yield rows

                batch_iter = _fallback_iter()

            for rows in batch_iter:
                context.check_cancelled()
                if not rows:
                    break
                for item in rows:
                    context.check_cancelled()
                    f.write(_export_item_markdown(item, publisher_aliases))
                    f.write("\n\n")
                    written += 1
                f.flush()
                os.fsync(f.fileno())
                context.report(
                    current=written,
                    total=total_count,
                    message=f"Markdown 내보내는 중... ({written}/{total_count})",
                    payload={"stage": "write", "written": written, "path": output_path},
                )

        os.replace(tmp_path, output_path)
        return {
            "count": written,
            "path": output_path,
            "keyword": keyword,
            "format": "markdown",
        }
    except Exception:
        close_batch_iter = getattr(batch_iter, "close", None)
        if callable(close_batch_iter):
            close_batch_iter()
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise


def export_scope_to_json(
    context,
    db_manager,
    scope: DBQueryScope,
    output_path: str,
    keyword: str,
    chunk_size: int = EXPORT_CHUNK_SIZE,
) -> Dict[str, Any]:
    if hasattr(db_manager, "iter_news_snapshot_batches"):
        total_count, batch_iter = db_manager.iter_news_snapshot_batches(
            scope,
            chunk_size=max(1, int(chunk_size)),
        )
    else:
        total_count = int(db_manager.count_news(**scope.count_kwargs()))
        batch_iter = None
    try:
        context.report(
            current=0,
            total=total_count,
            message="JSON 준비 중...",
            payload={"stage": "count"},
        )
        context.check_cancelled()
        if total_count <= 0:
            raise ValueError("내보낼 뉴스가 없습니다.")
    except Exception:
        close_batch_iter = getattr(batch_iter, "close", None)
        if callable(close_batch_iter):
            close_batch_iter()
        raise

    written = 0
    tmp_path = ""
    fd = None
    try:
        directory = os.path.dirname(os.path.abspath(output_path)) or "."
        os.makedirs(directory, exist_ok=True)
        fd, tmp_path = tempfile.mkstemp(prefix=".export_", suffix=".tmp", dir=directory)
        if batch_iter is None:

            def _fallback_iter():
                offset = 0
                while written < total_count:
                    rows = db_manager.fetch_news(
                        limit=max(1, int(chunk_size)),
                        offset=max(0, int(offset)),
                        **scope.fetch_kwargs(),
                    )
                    if not rows:
                        break
                    offset += len(rows)
                    yield rows

            batch_iter = _fallback_iter()

        with os.fdopen(fd, "w", newline="\n", encoding="utf-8") as f:
            fd = None
            f.write('{"keyword": ')
            json.dump(keyword, f, ensure_ascii=False)
            f.write(', "exported_at": ')
            json.dump(datetime.now().isoformat(), f)
            f.write(', "items": [\n')
            for rows in batch_iter:
                context.check_cancelled()
                if not rows:
                    break
                for item in rows:
                    context.check_cancelled()
                    if written:
                        f.write(",\n")
                    json.dump(item, f, ensure_ascii=False)
                    written += 1
                f.flush()
                context.report(
                    current=written,
                    total=total_count,
                    message=f"JSON 내보내는 중... ({written}/{total_count})",
                    payload={"stage": "write", "written": written, "path": output_path},
                )
            f.write('\n], "count": ' + str(written) + "}\n")
            f.flush()
            os.fsync(f.fileno())
        context.check_cancelled()
        os.replace(tmp_path, output_path)
        return {
            "count": written,
            "path": output_path,
            "keyword": keyword,
            "format": "json",
        }
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except OSError:
                pass
        raise
    finally:
        if fd is not None:
            os.close(fd)
        close_batch_iter = getattr(batch_iter, "close", None)
        if callable(close_batch_iter):
            close_batch_iter()


def _csv_truthy(value: Any) -> bool:
    text = str(value or "").strip().lower()
    return text in {"1", "true", "yes", "y", "on", "북마크", "bookmarked", "bookmark"}


def import_bookmarks_notes_from_csv(
    context,
    db,
    input_path: str,
    chunk_size: int = 200,
) -> Dict[str, int]:
    processed = 0
    updated_rows = 0
    unchanged_rows = 0
    missing_rows = 0
    failed_rows = 0
    truncated_notes = 0
    last_row = 1
    safe_chunk_size = max(1, int(chunk_size or 200))

    def result_payload() -> Dict[str, int]:
        return {
            "processed": processed,
            "updated": updated_rows,
            "unchanged": unchanged_rows,
            "missing": missing_rows,
            "failed": failed_rows,
            "truncated_notes": truncated_notes,
            "last_row": last_row,
        }

    with open(input_path, "r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            return result_payload()
        for row in reader:
            context.check_cancelled()
            processed += 1
            last_row = int(reader.line_num or processed + 1)
            link = _unsanitize_imported_csv_cell(
                str(row.get("링크") or row.get("link") or row.get("Link") or "").strip()
            )
            if not link:
                missing_rows += 1
            else:
                try:
                    bookmark = None
                    note = None
                    if any(key in row for key in ("북마크", "bookmark", "Bookmark")):
                        bookmark_value = row.get(
                            "북마크", row.get("bookmark", row.get("Bookmark", ""))
                        )
                        bookmark = 1 if _csv_truthy(bookmark_value) else 0
                    if any(key in row for key in ("메모", "notes", "Notes")):
                        note, note_truncated = truncate_note(
                            _unsanitize_imported_csv_cell(
                                row.get("메모", row.get("notes", row.get("Notes", "")))
                            )
                        )
                        if note_truncated:
                            truncated_notes += 1
                    mutation = db.import_article_state(
                        link, bookmark=bookmark, note=note
                    )
                    status = str(mutation.get("status", "failed") or "failed")
                    if status == "updated":
                        updated_rows += 1
                    elif status == "unchanged":
                        unchanged_rows += 1
                    elif status == "missing":
                        missing_rows += 1
                    else:
                        failed_rows += 1
                except Exception as exc:
                    failed_rows += 1
                    logger.warning("CSV import row %s failed: %s", last_row, exc)
            remember = getattr(context, "remember", None)
            if callable(remember):
                remember(result_payload())
            if processed % safe_chunk_size == 0:
                context.report(
                    current=processed,
                    total=0,
                    message=f"CSV 가져오는 중... ({processed}행 처리)",
                    payload=result_payload(),
                )
    context.report(
        current=processed,
        total=processed,
        message="CSV 가져오기 완료",
        payload=result_payload(),
    )
    return result_payload()
