"""
run_scheduler.py
APScheduler 常驻进程

三个定时 Job：

| Job              | 触发规则                  | 覆盖 dataset                                      |
|------------------|---------------------------|---------------------------------------------------|
| daily_update     | 工作日 17:30（A股收盘后） | trade_cal, daily_quote, index_quote, mktcap       |
| monthly_update   | 每月 5 日 08:00           | stock_info, industry                              |
| quarterly_update | 季末月（3/6/9/12）10日    | universe                                          |

特性：
- 每个 job 独立创建 DDB session（避免跨 job 状态污染），run 完后 close
- misfire_grace_time=3600：调度器宕机重启后，1小时内补跑错过的 job
- BlockingScheduler：前台常驻进程（使用 systemd/nohup 部署）

运行方式：
    python run_scheduler.py [--host localhost] [--port 8848]
    # 后台运行：nohup python run_scheduler.py > logs/scheduler.log 2>&1 &
"""

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from apscheduler.schedulers.blocking import BlockingScheduler
from apscheduler.triggers.cron import CronTrigger

_PKG_DIR = Path(__file__).parent
if str(_PKG_DIR) not in sys.path:
    sys.path.insert(0, str(_PKG_DIR))

from pipeline.runner import PipelineRunner  # noqa: E402

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("scheduler")

# ── 命令行参数 ────────────────────────────────────────────────────────────────
parser = argparse.ArgumentParser(description="DDB-Quant ETL 定时调度器")
parser.add_argument("--host", default="localhost")
parser.add_argument("--port", type=int, default=8848)
parser.add_argument("--user", default="admin")
parser.add_argument("--pwd", default="123456")
args = parser.parse_args()

DDB_KWARGS = {
    "ddb_host": args.host,
    "ddb_port": args.port,
    "ddb_user": args.user,
    "ddb_pwd": args.pwd,
}

# ── Job 定义 ──────────────────────────────────────────────────────────────────

DAILY_DATASETS = ["trade_cal", "daily_quote", "index_quote", "mktcap"]
MONTHLY_DATASETS = ["stock_info", "industry"]
QUARTERLY_DATASETS = ["universe"]


def job_daily_update():
    """工作日 17:30 触发：日频数据更新。"""
    today = date.today().isoformat()
    log.info(f"=== daily_update job started (date={today}) ===")
    with PipelineRunner(**DDB_KWARGS) as runner:
        results = {}
        for ds in DAILY_DATASETS:
            results[ds] = runner.run_dataset(ds, end=today)
    _log_results("daily_update", results)


def job_monthly_update():
    """每月 5 日 08:00 触发：股票信息 + 行业分类更新。"""
    today = date.today().isoformat()
    log.info(f"=== monthly_update job started (date={today}) ===")
    with PipelineRunner(**DDB_KWARGS) as runner:
        results = {}
        for ds in MONTHLY_DATASETS:
            results[ds] = runner.run_dataset(ds, end=today)
    _log_results("monthly_update", results)


def job_quarterly_update():
    """季末月（3/6/9/12）10 日 08:00 触发：证券池更新。"""
    today = date.today().isoformat()
    log.info(f"=== quarterly_update job started (date={today}) ===")
    with PipelineRunner(**DDB_KWARGS) as runner:
        results = {}
        for ds in QUARTERLY_DATASETS:
            results[ds] = runner.run_dataset(ds, end=today)
    _log_results("quarterly_update", results)


def _log_results(job_name: str, results: dict) -> None:
    ok_list = [d for d, ok in results.items() if ok]
    fail_list = [d for d, ok in results.items() if not ok]
    log.info(f"=== {job_name} done: OK={ok_list}, FAILED={fail_list} ===")
    if fail_list:
        log.error(f"[{job_name}] failed datasets: {fail_list}")


# ── 调度器主函数 ──────────────────────────────────────────────────────────────

def main():
    scheduler = BlockingScheduler(timezone="Asia/Shanghai")

    # Job 1: 日频更新 — 工作日（周一~周五）17:30
    scheduler.add_job(
        job_daily_update,
        trigger=CronTrigger(
            day_of_week="mon-fri",
            hour=17,
            minute=30,
            timezone="Asia/Shanghai",
        ),
        id="daily_update",
        name="日频数据更新",
        misfire_grace_time=3600,
        coalesce=True,  # 错过多次只补跑一次
    )

    # Job 2: 月度更新 — 每月 5 日 08:00
    scheduler.add_job(
        job_monthly_update,
        trigger=CronTrigger(
            day=5,
            hour=8,
            minute=0,
            timezone="Asia/Shanghai",
        ),
        id="monthly_update",
        name="月度数据更新（股票信息+行业）",
        misfire_grace_time=3600,
        coalesce=True,
    )

    # Job 3: 季度更新 — 季末月（3/6/9/12）10 日 08:00
    scheduler.add_job(
        job_quarterly_update,
        trigger=CronTrigger(
            month="3,6,9,12",
            day=10,
            hour=8,
            minute=0,
            timezone="Asia/Shanghai",
        ),
        id="quarterly_update",
        name="季度数据更新（证券池）",
        misfire_grace_time=3600,
        coalesce=True,
    )

    log.info("Scheduler started. Jobs registered:")
    for job in scheduler.get_jobs():
        log.info(f"  [{job.id}] {job.name} — next_run: {job.next_run_time}")

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        log.info("Scheduler stopped.")


if __name__ == "__main__":
    main()
