"""
state/tracker.py
SQLite 状态跟踪器

per-(dataset, source) 独立跟踪，互不干扰：
- wind_sql 宕机时 akshare 照常推进
- wind_sql 恢复后从自己的 gap 开始补录
"""

import sqlite3
import logging
from datetime import date, timedelta
from pathlib import Path
from typing import Optional

log = logging.getLogger(__name__)

# 默认历史起始日期（首次运行从此日期开始）
DEFAULT_START_DATE = "2015-01-01"

_DDL = """
CREATE TABLE IF NOT EXISTS fetch_state (
    dataset       TEXT NOT NULL,
    source        TEXT NOT NULL,
    last_end_date TEXT,           -- 上次成功 fetch 的截止日期 YYYY-MM-DD
    last_run_at   TEXT,           -- 上次运行时间 ISO8601
    status        TEXT DEFAULT 'ok',  -- 'ok' | 'error'
    error_msg     TEXT,
    PRIMARY KEY (dataset, source)
);
"""


class StateTracker:
    """
    SQLite 状态数据库访问层。

    Usage:
        tracker = StateTracker("data/etl_state.sqlite")
        start = tracker.get_fetch_start("daily_quote", "akshare")
        # ... do fetch ...
        tracker.mark_success("daily_quote", "akshare", end_date="2024-12-31")
    """

    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _init_db(self) -> None:
        with self._conn() as conn:
            conn.execute(_DDL)

    def _conn(self) -> sqlite3.Connection:
        return sqlite3.connect(self.db_path)

    # ── 读取状态 ──────────────────────────────────────────────────────────────

    def get_last_end_date(self, dataset: str, source: str) -> Optional[str]:
        """返回上次成功 fetch 的截止日期字符串 YYYY-MM-DD，若从未成功则返回 None。"""
        with self._conn() as conn:
            row = conn.execute(
                "SELECT last_end_date FROM fetch_state "
                "WHERE dataset=? AND source=? AND status='ok'",
                (dataset, source),
            ).fetchone()
        return row[0] if row else None

    def get_fetch_start(
        self,
        dataset: str,
        source: str,
        default_start: str = DEFAULT_START_DATE,
    ) -> str:
        """
        计算本次增量 fetch 的起始日期。

        规则：上次 last_end_date + 1天；若从未成功则返回 default_start。
        """
        last = self.get_last_end_date(dataset, source)
        if last is None:
            return default_start
        next_day = date.fromisoformat(last) + timedelta(days=1)
        return next_day.isoformat()

    def get_all_states(self) -> list[dict]:
        """返回所有状态行，供 --status 命令展示。"""
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT dataset, source, last_end_date, last_run_at, status, error_msg "
                "FROM fetch_state ORDER BY dataset, source"
            ).fetchall()
        return [
            {
                "dataset": r[0],
                "source": r[1],
                "last_end_date": r[2],
                "last_run_at": r[3],
                "status": r[4],
                "error_msg": r[5],
            }
            for r in rows
        ]

    # ── 写入状态 ──────────────────────────────────────────────────────────────

    def mark_success(self, dataset: str, source: str, end_date: str) -> None:
        """记录成功状态。"""
        from datetime import datetime

        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO fetch_state (dataset, source, last_end_date, last_run_at, status, error_msg)
                VALUES (?, ?, ?, ?, 'ok', NULL)
                ON CONFLICT(dataset, source) DO UPDATE SET
                    last_end_date = excluded.last_end_date,
                    last_run_at   = excluded.last_run_at,
                    status        = 'ok',
                    error_msg     = NULL
                """,
                (dataset, source, end_date, now),
            )
        log.info(f"[tracker] mark_success: {dataset}/{source} last_end={end_date}")

    def mark_error(self, dataset: str, source: str, error_msg: str) -> None:
        """记录失败状态（不更新 last_end_date，保留上次成功位置）。"""
        from datetime import datetime

        now = datetime.now().isoformat(timespec="seconds")
        with self._conn() as conn:
            conn.execute(
                """
                INSERT INTO fetch_state (dataset, source, last_end_date, last_run_at, status, error_msg)
                VALUES (?, ?, NULL, ?, 'error', ?)
                ON CONFLICT(dataset, source) DO UPDATE SET
                    last_run_at = excluded.last_run_at,
                    status      = 'error',
                    error_msg   = excluded.error_msg
                """,
                (dataset, source, now, error_msg),
            )
        log.warning(f"[tracker] mark_error: {dataset}/{source} err={error_msg!r}")

    def reset(self, dataset: str, source: str) -> None:
        """重置状态（用于 --force 模式，从头重新 fetch）。"""
        with self._conn() as conn:
            conn.execute(
                "DELETE FROM fetch_state WHERE dataset=? AND source=?",
                (dataset, source),
            )
        log.info(f"[tracker] reset: {dataset}/{source}")
