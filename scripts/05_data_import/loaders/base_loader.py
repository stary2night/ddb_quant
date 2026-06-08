"""
loaders/base_loader.py
DolphinDB 批量写入封装

复用 generate_mock_data.py 中已验证的 ddb_append 模式：
- category 列转 str（DDB SDK 约束）
- 每批 50k 行分批 append!
- TSDB keepDuplicates=LAST，重复写入自动去重
"""

import logging
from typing import Optional

import pandas as pd

log = logging.getLogger(__name__)

BATCH_SIZE = 50_000  # 每批写入行数


class BaseDDBLoader:
    """
    DolphinDB DFS 表批量写入基类。

    子类只需声明 db_path / table_name，并调用 self._append(df, session)。

    Usage:
        loader = DailyQuoteLoader()
        loader._append(cleaned_df, ddb_session)
    """

    db_path: str = ""      # 子类覆盖，例如 "dfs://market"
    table_name: str = ""   # 子类覆盖，例如 "daily_quote"

    def _append(self, df: pd.DataFrame, session, label: Optional[str] = None) -> int:
        """
        分批将 DataFrame 写入 DDB DFS 表。

        Args:
            df:      清洗后的 DataFrame，schema 已对齐
            session: dolphindb.session 实例
            label:   日志标签（默认用 table_name）

        Returns:
            实际写入行数

        Raises:
            RuntimeError: DDB 写入失败时
        """
        if df.empty:
            log.warning(f"[loader] {label or self.table_name}: empty df, skip")
            return 0

        label = label or f"{self.db_path}/{self.table_name}"
        total = len(df)
        written = 0

        # category → str（DolphinDB SDK 不支持 category dtype）
        df2 = df.copy()
        for col in df2.select_dtypes(include="category").columns:
            df2[col] = df2[col].astype(str)

        # 分批写入
        n_batches = (total + BATCH_SIZE - 1) // BATCH_SIZE
        for i in range(n_batches):
            chunk = df2.iloc[i * BATCH_SIZE : (i + 1) * BATCH_SIZE]
            try:
                session.upload({"etl_chunk": chunk})
                session.run(
                    f"loadTable('{self.db_path}', '{self.table_name}').append!(etl_chunk)"
                )
                session.run("undef('etl_chunk', VAR)")
            except Exception as e:
                raise RuntimeError(
                    f"[loader] {label} batch {i+1}/{n_batches} failed: {e}"
                ) from e
            written += len(chunk)
            log.debug(f"[loader] {label}: batch {i+1}/{n_batches} ({written}/{total} rows)")

        log.info(f"[loader] {label}: wrote {written} rows in {n_batches} batch(es)")
        return written

    @staticmethod
    def _validate(df: pd.DataFrame, required_cols: list[str]) -> None:
        """
        写入前基础验证：
        1. 必需列都存在
        2. 关键列无全空

        Raises:
            ValueError: 验证失败时
        """
        missing = [c for c in required_cols if c not in df.columns]
        if missing:
            raise ValueError(f"Missing columns: {missing}")

        # 检查前两列（通常是 date 和 symbol/key）全空
        for col in required_cols[:2]:
            if df[col].isna().all():
                raise ValueError(f"Column '{col}' is entirely null")
