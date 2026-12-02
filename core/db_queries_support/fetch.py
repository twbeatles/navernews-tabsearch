# pyright: reportGeneralTypeIssues=false, reportAttributeAccessIssue=false, reportArgumentType=false
from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any, Dict, List, Optional

from core.text_utils import perf_timer

if TYPE_CHECKING:
    from core.database import DatabaseManager
    from core.workers_support.query_scope import DBQueryScope

logger = logging.getLogger(__name__)
RE_FTS_ACCEL_TOKEN = re.compile(r"[0-9A-Za-z\u3131-\u318E\uAC00-\uD7A3]{2,}")


_NEWS_RESULT_COLUMNS = """
    n.link, n.title, n.description, n.pubDate, n.publisher, n.originallink,
    n.is_read, n.is_bookmarked, n.pubDate_ts, n.created_at, n.notes,
    COALESCE((
        SELECT GROUP_CONCAT(nt.tag, ',') FROM news_tags nt WHERE nt.link = n.link
    ), '') AS tags,
    n.title_hash
"""
_BOOKMARK_DUPLICATE = """
    CASE WHEN EXISTS (
        SELECT 1 FROM news_keywords nk WHERE nk.link = n.link AND nk.is_duplicate = 1
    ) THEN 1 ELSE 0 END
"""
_PAGE_KEYS = "n.rowid AS article_rowid, n.pubDate_ts, n.link"


@dataclass(frozen=True)
class NewsCountSummary:
    total_count: int
    unread_count: int


def _materialize_news_page(
    scope_query: str, direction: str, *, only_bookmark: bool, include_counts: bool = False
) -> str:
    duplicate = _BOOKMARK_DUPLICATE if only_bookmark else "page.is_duplicate"
    counts = ", page.total_count, page.unread_count" if include_counts else ""
    return f"""
        WITH page AS MATERIALIZED ({scope_query}
            ORDER BY n.pubDate_ts {direction}, n.link {direction} LIMIT ? OFFSET ?)
        SELECT {_NEWS_RESULT_COLUMNS}, {duplicate} AS is_duplicate{counts}
        FROM page CROSS JOIN news n ON n.rowid = page.article_rowid
        ORDER BY page.pubDate_ts {direction}, page.link {direction}
    """


class _DatabaseFetchQueriesMixin:
    def fetch_news(
        self: DatabaseManager,
        keyword: str,
        filter_txt: str = "",
        sort_mode: str = "최신순",
        only_bookmark: bool = False,
        only_unread: bool = False,
        hide_duplicates: bool = False,
        exclude_words: Optional[List[str]] = None,
        blocked_publishers: Optional[List[str]] = None,
        preferred_publishers: Optional[List[str]] = None,
        only_preferred_publishers: bool = False,
        tag_filter: str = "",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        limit: Optional[int] = None,
        offset: int = 0,
        query_key: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None,
    ) -> List[Dict[str, Any]]:
        """Fetch rows for a tab or bookmark view."""
        managed_conn = conn is None
        news_items: List[Dict[str, Any]] = []
        scope_meta = (
            f"kw={keyword}|query_key={query_key or ''}|bookmark={int(only_bookmark)}|"
            f"unread={int(only_unread)}|hide_dup={int(hide_duplicates)}|"
            f"ex={len(exclude_words) if exclude_words else 0}|limit={limit}|offset={offset}"
        )
        try:
            if conn is None:
                conn = self.get_connection()
            with perf_timer("db.fetch_news", scope_meta):
                duplicate = _BOOKMARK_DUPLICATE if only_bookmark else "nk.is_duplicate"
                direction = "DESC" if sort_mode == "최신순" else "ASC"
                if limit is None:
                    columns = f"{_NEWS_RESULT_COLUMNS}, {duplicate} AS is_duplicate"
                else:
                    # Keep the sort and OFFSET narrow. Retrieve large article fields
                    # and aggregate tags only for the rows in the resulting page.
                    columns = _PAGE_KEYS
                    if not only_bookmark:
                        columns += ", nk.is_duplicate"

                query, params = self._build_news_scope_query(
                    keyword,
                    conn=conn,
                    select_expression=columns,
                    needs_article_fields=limit is None,
                    only_bookmark=only_bookmark,
                    only_unread=only_unread,
                    hide_duplicates=hide_duplicates,
                    filter_txt=filter_txt,
                    exclude_words=exclude_words,
                    blocked_publishers=blocked_publishers,
                    preferred_publishers=preferred_publishers,
                    only_preferred_publishers=only_preferred_publishers,
                    tag_filter=tag_filter,
                    start_date=start_date,
                    end_date=end_date,
                    query_key=query_key,
                )
                safe_offset = max(0, int(offset))
                if limit is None:
                    query += f" ORDER BY n.pubDate_ts {direction}, n.link {direction}"
                else:
                    query = _materialize_news_page(query, direction, only_bookmark=only_bookmark)
                    params.extend((max(0, int(limit)), safe_offset))

                cursor = conn.cursor()
                cursor.execute(query, params)
                columns = [column[0] for column in cursor.description]
                for row in cursor.fetchall():
                    news_items.append(dict(zip(columns, row, strict=True)))
        except Exception as e:
            logger.error("fetch_news failed: %s", e)
            raise self._new_query_error("fetch_news", e) from e
        finally:
            if managed_conn and conn is not None:
                self.return_connection(conn)

        return news_items

    def fetch_filtered_news_first_page(
        self: DatabaseManager,
        scope: DBQueryScope,
        limit: int,
        *,
        conn: sqlite3.Connection,
    ) -> tuple[List[Dict[str, Any]], NewsCountSummary]:
        """Read a positive-size first page and exact counts with one filter scan."""
        with perf_timer("db.fetch_filtered_first_page", f"limit={limit}"):
            try:
                columns = _PAGE_KEYS
                if not scope.only_bookmark:
                    columns += ", nk.is_duplicate"
                # Window aggregates run before LIMIT and share the expensive text scan.
                columns += (
                    ", COUNT(*) OVER () AS total_count"
                    ", COUNT(CASE WHEN n.is_read = 0 THEN 1 END) OVER () AS unread_count"
                )
                query, params = self._build_news_scope_query(
                    **scope.count_kwargs(), conn=conn, select_expression=columns
                )
                direction = "DESC" if scope.sort_mode == "최신순" else "ASC"
                query = _materialize_news_page(
                    query, direction, only_bookmark=scope.only_bookmark, include_counts=True
                )
                cursor = conn.execute(query, [*params, max(1, int(limit)), 0])
                rows = cursor.fetchall()
                if not rows:
                    return [], NewsCountSummary(0, 0)
                names = [column[0] for column in cursor.description[:-2]]
                summary = NewsCountSummary(int(rows[0][-2]), int(rows[0][-1]))
                return [dict(zip(names, row[:-2], strict=True)) for row in rows], summary
            except Exception as e:
                logger.error("fetch_filtered_news_first_page failed: %s", e)
                raise self._new_query_error("fetch_filtered_news_first_page", e) from e

    def _build_news_scope_query(
        self: DatabaseManager,
        keyword: str,
        *,
        conn: sqlite3.Connection,
        select_expression: str,
        needs_article_fields: bool = False,
        only_bookmark: bool = False,
        only_unread: bool = False,
        hide_duplicates: bool = False,
        filter_txt: str = "",
        exclude_words: Optional[List[str]] = None,
        blocked_publishers: Optional[List[str]] = None,
        preferred_publishers: Optional[List[str]] = None,
        only_preferred_publishers: bool = False,
        tag_filter: str = "",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        query_key: Optional[str] = None,
    ) -> tuple[str, List[Any]]:
        params: List[Any] = []
        fts_match = self._fts_match_expression(filter_txt)
        if only_bookmark:
            query = (
                f"SELECT {select_expression} "
                "FROM news n "
                "WHERE n.is_bookmarked = 1 AND COALESCE(n.is_deleted, 0) = 0"
            )
        else:
            news_source = "news n"
            if (
                not needs_article_fields
                and not fts_match
                and not filter_txt
                and not exclude_words
                and not blocked_publishers
                and not only_preferred_publishers
                and conn.execute(
                    "SELECT 1 FROM sqlite_schema WHERE type = 'index' AND name = 'idx_news_link_list'"
                ).fetchone()
            ):
                # SQLite otherwise prefers the unique link index and reads the article
                # table for flags and dates. The narrow covering index avoids that I/O.
                news_source += " INDEXED BY idx_news_link_list"
            query = (
                f"SELECT {select_expression} "
                f"FROM {news_source} "
                "JOIN news_keywords nk ON nk.link = n.link "
                "WHERE "
                + self._append_news_scope_clause(params, keyword, query_key)
                + " AND COALESCE(n.is_deleted, 0) = 0"
            )

        if fts_match:
            query += (
                " AND n.rowid IN (SELECT rowid FROM news_fts WHERE news_fts MATCH ?)"
            )
            params.append(fts_match)

        if only_unread:
            query += " AND n.is_read = 0"

        if hide_duplicates:
            if only_bookmark:
                query += (
                    " AND NOT EXISTS ("
                    "SELECT 1 FROM news_keywords nk WHERE nk.link = n.link AND nk.is_duplicate = 1)"
                )
            else:
                query += " AND nk.is_duplicate = 0"

        query += self._append_visibility_filter_clause(
            params,
            blocked_publishers=blocked_publishers,
            preferred_publishers=preferred_publishers,
            only_preferred_publishers=only_preferred_publishers,
            tag_filter=tag_filter,
        )

        query += self._append_text_filter_clause(params, filter_txt)

        if exclude_words:
            for exclude_word in exclude_words:
                if not exclude_word:
                    continue
                query += " AND NOT (n.title LIKE ? ESCAPE '\\' OR n.description LIKE ? ESCAPE '\\')"
                wildcard = self._like_contains(exclude_word)
                params.extend([wildcard, wildcard])

        if start_date:
            try:
                s_ts = datetime.strptime(start_date, "%Y-%m-%d").timestamp()
                query += " AND n.pubDate_ts >= ?"
                params.append(s_ts)
            except ValueError:
                logger.warning("Invalid start_date format: %s", start_date)

        if end_date:
            try:
                e_ts = (
                    datetime.strptime(end_date, "%Y-%m-%d") + timedelta(days=1)
                ).timestamp()
                query += " AND n.pubDate_ts < ?"
                params.append(e_ts)
            except ValueError:
                logger.warning("Invalid end_date format: %s", end_date)

        return query, params

    def count_news(
        self: DatabaseManager,
        keyword: str,
        only_bookmark: bool = False,
        only_unread: bool = False,
        hide_duplicates: bool = False,
        filter_txt: str = "",
        exclude_words: Optional[List[str]] = None,
        blocked_publishers: Optional[List[str]] = None,
        preferred_publishers: Optional[List[str]] = None,
        only_preferred_publishers: bool = False,
        tag_filter: str = "",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        query_key: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None,
    ) -> int:
        """Count rows for a tab or bookmark view."""
        managed_conn = conn is None
        scope_meta = (
            f"kw={keyword}|query_key={query_key or ''}|bookmark={int(only_bookmark)}|"
            f"unread={int(only_unread)}|hide_dup={int(hide_duplicates)}"
        )
        try:
            if conn is None:
                conn = self.get_connection()
            with perf_timer("db.count_news", scope_meta):
                query, params = self._build_news_scope_query(
                    keyword,
                    conn=conn,
                    select_expression="COUNT(*)",
                    only_bookmark=only_bookmark,
                    only_unread=only_unread,
                    hide_duplicates=hide_duplicates,
                    filter_txt=filter_txt,
                    exclude_words=exclude_words,
                    blocked_publishers=blocked_publishers,
                    preferred_publishers=preferred_publishers,
                    only_preferred_publishers=only_preferred_publishers,
                    tag_filter=tag_filter,
                    start_date=start_date,
                    end_date=end_date,
                    query_key=query_key,
                )
                row = conn.execute(query, params).fetchone()
                return int(row[0]) if row else 0
        except Exception as e:
            logger.error("count_news failed: %s", e)
            raise self._new_query_error("count_news", e) from e
        finally:
            if managed_conn and conn is not None:
                self.return_connection(conn)

    def count_news_states(
        self: DatabaseManager,
        keyword: str,
        only_bookmark: bool = False,
        only_unread: bool = False,
        hide_duplicates: bool = False,
        filter_txt: str = "",
        exclude_words: Optional[List[str]] = None,
        blocked_publishers: Optional[List[str]] = None,
        preferred_publishers: Optional[List[str]] = None,
        only_preferred_publishers: bool = False,
        tag_filter: str = "",
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        query_key: Optional[str] = None,
        conn: Optional[sqlite3.Connection] = None,
    ) -> NewsCountSummary:
        """Count total and unread rows for the same visible scope in one query."""
        managed_conn = conn is None
        scope_meta = (
            f"kw={keyword}|query_key={query_key or ''}|bookmark={int(only_bookmark)}|"
            f"unread={int(only_unread)}|hide_dup={int(hide_duplicates)}"
        )
        try:
            if conn is None:
                conn = self.get_connection()
            with perf_timer("db.count_news_states", scope_meta):
                query, params = self._build_news_scope_query(
                    keyword,
                    conn=conn,
                    select_expression=(
                        "COUNT(*) AS total_count, "
                        "COALESCE(SUM(CASE WHEN n.is_read = 0 THEN 1 ELSE 0 END), 0) AS unread_count"
                    ),
                    only_bookmark=only_bookmark,
                    only_unread=only_unread,
                    hide_duplicates=hide_duplicates,
                    filter_txt=filter_txt,
                    exclude_words=exclude_words,
                    blocked_publishers=blocked_publishers,
                    preferred_publishers=preferred_publishers,
                    only_preferred_publishers=only_preferred_publishers,
                    tag_filter=tag_filter,
                    start_date=start_date,
                    end_date=end_date,
                    query_key=query_key,
                )
                row = conn.execute(query, params).fetchone()
                if not row:
                    return NewsCountSummary(0, 0)
                return NewsCountSummary(
                    total_count=max(0, int(row[0] or 0)),
                    unread_count=max(0, int(row[1] or 0)),
                )
        except Exception as e:
            logger.error("count_news_states failed: %s", e)
            raise self._new_query_error("count_news_states", e) from e
        finally:
            if managed_conn and conn is not None:
                self.return_connection(conn)
