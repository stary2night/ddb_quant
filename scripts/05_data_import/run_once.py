"""
run_once.py
手动/补录 CLI 入口

用法示例：
    # 查看当前 ETL 状态
    python run_once.py --status

    # 运行单个 dataset
    python run_once.py --dataset trade_cal --start 2024-01-01 --end 2024-12-31

    # 运行所有 dataset
    python run_once.py --all

    # 强制从头重新 fetch（忽略 state）
    python run_once.py --dataset daily_quote --force

    # 指定 DolphinDB 连接参数
    python run_once.py --dataset trade_cal --host 192.168.1.10 --port 8848
"""

import argparse
import logging
import sys
from pathlib import Path

# 将本包目录加入 sys.path（支持直接 python run_once.py 调用）
_PKG_DIR = Path(__file__).parent
if str(_PKG_DIR) not in sys.path:
    sys.path.insert(0, str(_PKG_DIR))

from pipeline.runner import PipelineRunner   # noqa: E402
from state.tracker import StateTracker       # noqa: E402
from pipeline.router import SourceRouter     # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("run_once")


def cmd_status(args) -> None:
    """显示所有 dataset 的 ETL 状态。"""
    _fix_sys_path()
    tracker = StateTracker(_state_db_path())
    rows = tracker.get_all_states()

    if not rows:
        print("No ETL state records found. Run --all or --dataset to start.")
        return

    # 表格展示
    header = f"{'Dataset':<20} {'Source':<15} {'LastEndDate':<14} {'Status':<8} {'LastRunAt':<22} {'Error'}"
    print(header)
    print("-" * len(header))
    for r in rows:
        err = (r["error_msg"] or "")[:40]
        print(
            f"{r['dataset']:<20} {r['source']:<15} "
            f"{r['last_end_date'] or 'Never':<14} {r['status']:<8} "
            f"{r['last_run_at'] or '-':<22} {err}"
        )


def cmd_run(args) -> None:
    """运行 ETL。"""
    _fix_sys_path()
    runner = PipelineRunner(
        ddb_host=args.host,
        ddb_port=args.port,
        ddb_user=args.user,
        ddb_pwd=args.pwd,
    )

    with runner:
        if args.all:
            results = runner.run_all(
                start=args.start,
                end=args.end,
                force=args.force,
            )
            _print_results(results)
        elif args.dataset:
            ok = runner.run_dataset(
                args.dataset,
                start=args.start,
                end=args.end,
                force=args.force,
            )
            if not ok:
                sys.exit(1)
        else:
            print("Error: specify --dataset DATASET or --all")
            sys.exit(1)


def _print_results(results: dict) -> None:
    print("\nETL Results:")
    for dataset, ok in results.items():
        status = "OK" if ok else "FAILED"
        print(f"  {dataset:<20} {status}")
    failed = [d for d, ok in results.items() if not ok]
    if failed:
        print(f"\nFailed datasets: {', '.join(failed)}")
        sys.exit(1)


def _state_db_path() -> Path:
    return Path(__file__).parents[2] / "data" / "etl_state.sqlite"   # run_once.py → 05_data_import → scripts → ddb_quant


def _fix_sys_path() -> None:
    pass  # sys.path already configured at module level


def main() -> None:
    parser = argparse.ArgumentParser(
        description="DDB-Quant ETL 手动/补录工具",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    # 操作选项
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--dataset", "-d",
        metavar="DATASET",
        help="运行指定 dataset (daily_quote/index_quote/trade_cal/stock_info/mktcap/industry/universe)",
    )
    group.add_argument(
        "--all", "-a",
        action="store_true",
        help="运行所有 dataset",
    )
    group.add_argument(
        "--status", "-s",
        action="store_true",
        help="查看 ETL 状态",
    )

    # 时间参数
    parser.add_argument("--start", help="起始日期 YYYY-MM-DD（覆盖 state 增量逻辑）")
    parser.add_argument("--end", help="截止日期 YYYY-MM-DD（默认今日）")
    parser.add_argument("--force", "-f", action="store_true", help="强制从头重新 fetch")

    # DDB 连接
    parser.add_argument("--host", default="localhost")
    parser.add_argument("--port", type=int, default=8848)
    parser.add_argument("--user", default="admin")
    parser.add_argument("--pwd", default="123456")

    args = parser.parse_args()

    if args.status:
        cmd_status(args)
    else:
        cmd_run(args)


if __name__ == "__main__":
    main()
