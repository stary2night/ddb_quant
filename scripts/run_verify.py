"""
DDB-Quant: Python 驱动的验证执行器

关键发现：DolphinDB run(scriptPath) 在嵌套调用时有作用域隔离，
外层脚本的局部变量（如 BASE）在内层 run() 结束后消失。
解决方案：Python 直接读取各模块内容再 s.run(content)，
让所有函数定义进入 DDB 全局命名空间后，再执行验证脚本。
"""
import argparse
import sys
import traceback
import dolphindb as ddb

SCRIPTS   = "/mnt/c/Users/dengl/my_projects/ddb_quant/scripts"
CORE_DIR  = f"{SCRIPTS}/02_core"

# 按依赖顺序排列的模块文件
MODULES = [
    f"{CORE_DIR}/common.dos",
    f"{CORE_DIR}/trade_calendar.dos",
    f"{CORE_DIR}/universe.dos",
    f"{CORE_DIR}/alpha_ops.dos",
    f"{CORE_DIR}/alpha_base.dos",
    f"{CORE_DIR}/stat_engine.dos",
    f"{CORE_DIR}/transaction_cost.dos",
    f"{CORE_DIR}/alpha_meta.dos",
    f"{CORE_DIR}/backtest_engine.dos",
    f"{CORE_DIR}/query_api.dos",
]

VERIFY_SCRIPT = f"{SCRIPTS}/verify_phase2.dos"

parser = argparse.ArgumentParser()
parser.add_argument("--host", default="localhost")
parser.add_argument("--port", type=int, default=8848)
parser.add_argument("--user", default="admin")
parser.add_argument("--pwd",  default="123456")
args = parser.parse_args()

# ── 连接 ───────────────────────────────────────────────────────────────────────
print(f"连接 DolphinDB {args.host}:{args.port} ...")
s = ddb.session()
try:
    s.connect(args.host, args.port, args.user, args.pwd)
    print("连接成功\n")
except Exception as e:
    print(f"连接失败: {e}")
    sys.exit(1)

def run_file(path, label=None):
    """读取本地文件内容，直接 s.run()，避免 DolphinDB run() 的嵌套作用域问题"""
    name = label or path.split("/")[-1]
    with open(path, encoding="utf-8") as f:
        code = f.read()
    try:
        s.run(code)
    except Exception as e:
        print(f"\n  [ERROR] {name} 加载失败: {e}")
        raise

# ── Step 1: 逐个加载模块（Python 直接发送文件内容）──────────────────────────────
print("Step 1: 加载模块")
print("=" * 60)
for mod_path in MODULES:
    mod_name = mod_path.split("/")[-1]
    try:
        run_file(mod_path, mod_name)
    except Exception:
        traceback.print_exc()
        sys.exit(1)
print("=" * 60)
print("模块加载完成\n")

# ── Step 2: 执行验证脚本（此时所有函数名已在命名空间中）──────────────────────
# verify_phase2.dos 内部也调用 run(load_all.dos)，因已加载完毕，等效于重入（无害）
print("Step 2: 执行验证脚本")
print("=" * 60)
try:
    run_file(VERIFY_SCRIPT, "verify_phase2.dos")
    print("=" * 60)
    print("\n验证脚本执行完成")
except Exception as e:
    print("=" * 60)
    # 只提取 Server Response 中的错误核心，去掉后面的 script 内容
    msg = str(e)
    if "Server Response:" in msg:
        core = msg.split("Server Response:")[1]
        # 截取到 "script:" 之前
        if "script:" in core:
            core = core[:core.index("script:")].strip()
        print(f"\n错误: {core[:2000]}")
    else:
        print(f"\n错误: {msg[:1000]}")
    sys.exit(1)
