"""
cache/parquet_cache.py
原始数据 Parquet 落地缓存

路径规则：data/raw_cache/{dataset}/{source}/{year}/data.parquet
（同年多次写入会覆盖，以最新 fetch 为准）

作用：
1. fetch 成功但 load 失败时，下次跳过 fetch 直接从缓存读取
2. 调试时可快速重播 transform/load 流程
"""

import logging
from pathlib import Path
from typing import Optional

import pandas as pd

log = logging.getLogger(__name__)

# 默认缓存根目录（相对于项目根）
_DEFAULT_CACHE_ROOT = Path(__file__).parents[4] / "data" / "raw_cache"


class ParquetCache:
    """
    按 (dataset, source, year) 分目录存储原始 Parquet 文件。

    Usage:
        cache = ParquetCache()
        cache.save("daily_quote", "akshare", df)
        df = cache.load("daily_quote", "akshare", year=2024)
        hit = cache.exists("daily_quote", "akshare", year=2024)
    """

    def __init__(self, root: str | Path = _DEFAULT_CACHE_ROOT):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    # ── 路径工具 ──────────────────────────────────────────────────────────────

    def _dir(self, dataset: str, source: str, year: int) -> Path:
        return self.root / dataset / source / str(year)

    def _path(self, dataset: str, source: str, year: int) -> Path:
        return self._dir(dataset, source, year) / "data.parquet"

    # ── 核心 API ──────────────────────────────────────────────────────────────

    def save(self, dataset: str, source: str, df: pd.DataFrame) -> list[Path]:
        """
        按年份切分并保存。

        df 须包含 "date" 列（datetime64 或 str），用于分年目录。
        若 df 不含 date 列，全部写入 year=0000 目录。

        Returns:
            写入的文件路径列表
        """
        if df.empty:
            log.debug(f"[cache] skip empty df for {dataset}/{source}")
            return []

        paths: list[Path] = []
        if "date" in df.columns:
            df2 = df.copy()
            df2["_year"] = pd.to_datetime(df2["date"]).dt.year
            for year, group in df2.groupby("_year"):
                group = group.drop(columns=["_year"])
                p = self._path(dataset, source, int(year))
                p.parent.mkdir(parents=True, exist_ok=True)
                group.to_parquet(p, index=False)
                log.debug(f"[cache] saved {len(group)} rows → {p}")
                paths.append(p)
        else:
            p = self._path(dataset, source, 0)
            p.parent.mkdir(parents=True, exist_ok=True)
            df.to_parquet(p, index=False)
            paths.append(p)

        log.info(f"[cache] {dataset}/{source}: {len(df)} rows cached to {len(paths)} file(s)")
        return paths

    def load(
        self,
        dataset: str,
        source: str,
        year: Optional[int] = None,
    ) -> Optional[pd.DataFrame]:
        """
        读取缓存。

        Args:
            year: 若指定则只读该年；否则读取该 source 下所有年份并合并。

        Returns:
            DataFrame 或 None（缓存不存在时）
        """
        if year is not None:
            p = self._path(dataset, source, year)
            if not p.exists():
                return None
            df = pd.read_parquet(p)
            log.debug(f"[cache] loaded {len(df)} rows from {p}")
            return df

        # 读取所有年份
        source_dir = self.root / dataset / source
        if not source_dir.exists():
            return None
        parts = []
        for year_dir in sorted(source_dir.iterdir()):
            p = year_dir / "data.parquet"
            if p.exists():
                parts.append(pd.read_parquet(p))
        if not parts:
            return None
        df = pd.concat(parts, ignore_index=True)
        log.debug(f"[cache] loaded {len(df)} rows (all years) for {dataset}/{source}")
        return df

    def load_range(
        self,
        dataset: str,
        source: str,
        start: str,
        end: str,
    ) -> Optional[pd.DataFrame]:
        """
        读取指定日期范围内的缓存数据。

        Args:
            start, end: "YYYY-MM-DD" 格式日期字符串

        Returns:
            过滤后的 DataFrame 或 None
        """
        start_year = int(start[:4])
        end_year = int(end[:4])
        parts = []
        for yr in range(start_year, end_year + 1):
            df = self.load(dataset, source, year=yr)
            if df is not None:
                parts.append(df)
        if not parts:
            return None
        df = pd.concat(parts, ignore_index=True)
        if "date" in df.columns:
            dates = pd.to_datetime(df["date"])
            mask = (dates >= start) & (dates <= end)
            df = df[mask].reset_index(drop=True)
        return df if not df.empty else None

    def exists(
        self,
        dataset: str,
        source: str,
        year: Optional[int] = None,
    ) -> bool:
        """检查缓存是否存在。"""
        if year is not None:
            return self._path(dataset, source, year).exists()
        source_dir = self.root / dataset / source
        return source_dir.exists() and any(source_dir.rglob("data.parquet"))

    def delete(self, dataset: str, source: str, year: Optional[int] = None) -> None:
        """删除缓存文件（用于强制重新 fetch）。"""
        if year is not None:
            p = self._path(dataset, source, year)
            if p.exists():
                p.unlink()
                log.info(f"[cache] deleted {p}")
        else:
            import shutil
            source_dir = self.root / dataset / source
            if source_dir.exists():
                shutil.rmtree(source_dir)
                log.info(f"[cache] deleted dir {source_dir}")
