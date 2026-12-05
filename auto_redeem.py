import sys
import json
import time
import logging
from logging.handlers import RotatingFileHandler
import argparse
import os
import tempfile
from pathlib import Path
from datetime import datetime, timezone

# 兼容直接从 scripts 目录运行
sys.path.insert(0, str(Path(__file__).resolve().parent))

from redeem import fetch_codes, redeem_code, load_nickname
import signin
from portable_runtime import file_lock, configure_console

ROOT = Path(__file__).resolve().parent
HISTORY_FILE = ROOT / "redeem_history.json"
LOG_FILE = ROOT / "logs" / "auto_redeem.log"

CHECK_INTERVAL = 30 * 60  # 每30分钟检查一次

LOG_FILE.parent.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        RotatingFileHandler(
            LOG_FILE,
            maxBytes=1024 * 1024,
            backupCount=3,
            encoding="utf-8"
        )
    ]
)

# 这些结果属于确定性结果，不需要重复提交
FINAL_ERRORS = {
    "AlreadyUsed",
    "ExpiredCode",
    "InvalidCode",
    "ValidationFailed",
    "ExceededUses",
    "UnavailableCode",
}

def load_history():
    if not HISTORY_FILE.exists():
        return {}
    try:
        history = json.loads(
            HISTORY_FILE.read_text(encoding="utf-8")
        )
        if not isinstance(history, dict) or not isinstance(history.get('_meta', {}), dict) or \
                not isinstance(history.get('_accounts', {}), dict):
            raise ValueError('invalid history')
        records = [history] + list(history.get('_accounts', {}).values())
        for account in records:
            if not isinstance(account, dict) or any(not isinstance(v, dict)
                    for k, v in account.items() if not k.startswith('_')):
                raise ValueError('invalid account history')
        return history
    except (ValueError, OSError):
        logging.exception("兑换历史文件读取失败")
        raise RuntimeError("兑换历史文件损坏，请先检查备份")

def save_history(history):
    fd, name = tempfile.mkstemp(prefix='.redeem-history-', dir=HISTORY_FILE.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as stream:
            json.dump(history, stream, ensure_ascii=False, indent=2)
        Path(name).replace(HISTORY_FILE)
    finally:
        if os.path.exists(name):
            os.unlink(name)

def process_codes(nickname):
    with file_lock(str(HISTORY_FILE) + '.lock'):
        return _process_codes(nickname)


def _process_codes(nickname):
    history = load_history()

    # 兼容旧格式，并按昵称保留各账号独立的兑换记录。
    meta = history.get("_meta", {})
    old_nickname = meta.get("nickname") if isinstance(meta, dict) else None

    if old_nickname and old_nickname != nickname:
        logging.warning(
            "账号标识发生变化：%s -> %s",
            old_nickname,
            nickname
        )

        accounts = history.get('_accounts', {})
        accounts[old_nickname] = {k: v for k, v in history.items() if not k.startswith('_')}
        history = dict(accounts.pop(nickname, {}))
        history['_accounts'] = accounts

    history["_meta"] = {
        "nickname": nickname,
        "updated_at": datetime.now(timezone.utc).isoformat()
    }
    save_history(history)

    logging.info("开始获取最新兑换码")
    codes = fetch_codes()

    if not codes:
        logging.info("没有获取到兑换码")
        print("没有获取到兑换码")
        return False

    pending = [
        item for item in codes
        if item["code"] not in history
        or history[item["code"]].get("status") == "retry"
    ]

    if not pending:
        print("没有新的兑换码")
        logging.info("没有待兑换的新码")
        return True

    print(f"发现 {len(pending)} 个待处理兑换码")

    ok = True
    for item in pending:
        code = item["code"]
        print(f"正在兑换：{code}")

        try:
            result = redeem_code(nickname, code)
            success = result.get("success") is True
            error = result.get("error", "")

            if success:
                status = "success"
            elif error in FINAL_ERRORS:
                status = "final"
            else:
                status = "retry"
                ok = False

            history[code] = {
                "status": status,
                "error": error,
                "result": result,
                "updated_at": datetime.now(
                    timezone.utc
                ).isoformat()
            }

            save_history(history)

            if success:
                print(f"兑换成功：{code}")
            elif error == "AlreadyUsed":
                print(f"已经兑换：{code}")
            elif error == "ExpiredCode":
                print(f"已经过期：{code}")
            else:
                print(f"兑换失败：{code}，{error}")

            logging.info("%s: %s", code, status)

        except Exception:
            ok = False
            logging.exception("处理兑换码失败：%s", code)
            history[code] = {
                "status": "retry",
                "error": "Exception",
                "updated_at": datetime.now(
                    timezone.utc
                ).isoformat()
            }
            save_history(history)

        time.sleep(1)
    return ok

def process_cycle(nickname, skip_signin=False, signin_only=False):
    ok = True
    if not skip_signin:
        try:
            token = signin.load_token()
            if token or signin.webshop_auth.is_configured():
                result = signin.run_all(token)
                summary = signin.format_output(result)
                print(summary, flush=True)
                logging.info("Web Shop 签到：\n%s", summary)
                ok = result['success']
            else:
                message = '未配置 Web Shop Token，跳过签到；运行 python3 signin.py --save-token 配置'
                print(message, flush=True)
                logging.warning(message)
                ok = not signin_only
        except Exception:
            # 不记录可能包含认证信息的异常原文。
            print('Web Shop 签到异常，下轮重试，兑换任务继续', flush=True)
            logging.error('Web Shop 签到异常，请检查 Token、网络和文件权限')
            ok = False
    if not signin_only:
        ok = process_codes(nickname) is not False and ok
    return ok


def main():
    configure_console()
    parser = argparse.ArgumentParser(
        description="BD2 自动兑换码及 Web Shop 签到工具"
    )
    parser.add_argument(
        "--watch",
        action="store_true",
        help="持续监控新兑换码"
    )
    parser.add_argument(
        "--interval",
        type=int,
        default=CHECK_INTERVAL // 60,
        help="检查间隔（分钟）"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--skip-signin', action='store_true', help='仅兑换码，不签到')
    mode.add_argument('--signin-only', action='store_true', help='仅签到，不兑换码')

    args = parser.parse_args()

    nickname = None if args.signin_only else load_nickname()

    if not nickname and not args.signin_only:
        print("找不到游戏昵称，请先配置 .nickname")
        return 1

    print('BD2 自动任务已启动', flush=True)
    if nickname:
        print(f"账号昵称：{nickname}", flush=True)

    if not args.watch:
        ok = process_cycle(nickname, skip_signin=args.skip_signin, signin_only=args.signin_only)
        return 0 if ok else 1

    if args.interval < 1:
        parser.error("检查间隔至少为1分钟")

    while True:
        try:
            process_cycle(nickname, skip_signin=args.skip_signin, signin_only=args.signin_only)
        except Exception:
            logging.exception("本轮检查异常")
            print("本轮检查失败，详情见日志")

        print(f"{args.interval} 分钟后再次检查")
        time.sleep(args.interval * 60)

if __name__ == "__main__":
    sys.exit(main())
