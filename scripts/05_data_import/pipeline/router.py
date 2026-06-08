"""
pipeline/router.py
配置驱动的数据源路由

读取 config/sources.yaml 和 config/connections.yaml，
按 type 字段实例化对应的 fetcher 类，缓存复用。
调用方只需 router.get_fetchers_for("daily_quote") 拿到有序列表，
不感知具体实现类。
"""

import logging
from pathlib import Path
from typing import Any

import yaml

from fetchers.base import BaseFetcher
from fetchers.akshare_fetcher import AkShareFetcher
from fetchers.sql_fetcher import SQLFetcher
from fetchers.ddb_fetcher import DDBFetcher
from fetchers.tushare_fetcher import TushareFetcher

log = logging.getLogger(__name__)

_CONFIG_DIR = Path(__file__).parents[1] / "config"


def _load_yaml(path: Path) -> dict:
    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f) or {}


class SourceRouter:
    """
    数据源路由器。

    Usage:
        router = SourceRouter()
        fetchers = router.get_fetchers_for("daily_quote")  # 有序列表，按优先级
        dataset_params = router.get_params("daily_quote")  # 额外参数
    """

    def __init__(
        self,
        sources_yaml: str | Path = _CONFIG_DIR / "sources.yaml",
        connections_yaml: str | Path = _CONFIG_DIR / "connections.yaml",
    ):
        self._sources_cfg = _load_yaml(Path(sources_yaml))
        self._conns_cfg = _load_yaml(Path(connections_yaml))
        # 缓存已实例化的 fetcher，避免重复创建
        self._fetcher_cache: dict[str, BaseFetcher] = {}

    # ── 公开 API ──────────────────────────────────────────────────────────────

    def get_fetchers_for(self, dataset: str) -> list[BaseFetcher]:
        """
        返回指定 dataset 的有序 fetcher 列表（按 sources.yaml 中定义的优先级）。

        会过滤掉不支持该 dataset 的 fetcher（fetcher.supports(dataset) == False）。
        """
        datasets_cfg = self._sources_cfg.get("datasets", {})
        if dataset not in datasets_cfg:
            log.warning(f"[router] dataset '{dataset}' not found in sources.yaml")
            return []

        source_names: list[str] = datasets_cfg[dataset].get("sources", [])
        fetchers = []
        for name in source_names:
            fetcher = self._get_or_create(name)
            if fetcher is None:
                continue
            if fetcher.supports(dataset):
                fetchers.append(fetcher)
            else:
                log.debug(f"[router] {name} does not support {dataset}, skipping")
        return fetchers

    def get_params(self, dataset: str) -> dict[str, Any]:
        """返回 sources.yaml 中 dataset 的额外参数（params 字段）。"""
        datasets_cfg = self._sources_cfg.get("datasets", {})
        return datasets_cfg.get(dataset, {}).get("params", {})

    def get_all_datasets(self) -> list[str]:
        """返回 sources.yaml 中配置的所有 dataset 名称。"""
        return list(self._sources_cfg.get("datasets", {}).keys())

    def get_connection_config(self, source_name: str) -> dict[str, Any]:
        """返回指定 source 的连接配置。"""
        return self._conns_cfg.get("instances", {}).get(source_name, {})

    # ── 内部工厂 ──────────────────────────────────────────────────────────────

    def _get_or_create(self, source_name: str) -> BaseFetcher | None:
        """从缓存获取或新建 fetcher 实例。"""
        if source_name in self._fetcher_cache:
            return self._fetcher_cache[source_name]

        conn = self._conns_cfg.get("instances", {}).get(source_name)
        if conn is None:
            log.warning(f"[router] source '{source_name}' not found in connections.yaml")
            return None

        fetcher = self._instantiate(source_name, conn)
        if fetcher is not None:
            self._fetcher_cache[source_name] = fetcher
        return fetcher

    def _instantiate(self, name: str, conn: dict) -> BaseFetcher | None:
        """根据 type 字段实例化 fetcher。"""
        src_type = conn.get("type", "")

        try:
            if src_type == "akshare":
                return AkShareFetcher(
                    rate_limit_sleep=conn.get("rate_limit_sleep", 0.35)
                )

            elif src_type == "sql":
                return SQLFetcher(
                    source_name_=name,
                    dsn=conn["dsn"],
                    table_map=conn.get("table_map", {}),
                    pool_size=conn.get("pool_size", 5),
                    pool_timeout=conn.get("pool_timeout", 30),
                )

            elif src_type == "ddb":
                return DDBFetcher(
                    source_name_=name,
                    host=conn["host"],
                    port=int(conn["port"]),
                    user=conn["user"],
                    pwd=conn["pwd"],
                    db_map=conn.get("db_map", {}),
                )

            elif src_type == "tushare":
                return TushareFetcher(token=conn.get("token", ""))

            else:
                log.warning(f"[router] unknown source type '{src_type}' for '{name}'")
                return None

        except KeyError as e:
            log.error(f"[router] missing config key for '{name}': {e}")
            return None
        except Exception as e:
            log.error(f"[router] failed to instantiate '{name}': {e}")
            return None
