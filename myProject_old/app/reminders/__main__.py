"""Operator-only controls. No CLI flags for recipient overrides or arbitrary relay URLs."""

import json
import sqlite3
import sys
from argparse import ArgumentParser
from pathlib import Path

from .rules import ReminderError
from .storage import reconcile, runs


def parser():
    p = ArgumentParser(description="本机提醒管理（默认禁发，不自动配置收件人）")
    p.add_argument("--db", type=Path, required=True, help="已初始化的本机看板数据库")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("runs", help="仅查历史批次")
    sub.add_parser("plan-runs", help="最近 100 条计划投递记录（已脱敏）")
    jobs = sub.add_parser("tick-plans", help="按北京时间检查发送计划；默认只演练")
    mode = jobs.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="仅统计，不写入也不联网")
    mode.add_argument("--send", action="store_true", help="须同时配置 TM_BOARD_MAIL_SEND=1")
    for name in ("reconcile", "reconcile-plan"):
        review = sub.add_parser(name, help="根据 SMTP 日志人工核对不确定批次")
        review.add_argument("--batch-id", required=True)
        review.add_argument("--message-id", required=True)
        review.add_argument("--mark", choices=["accepted", "not-delivered"], required=True)
    return p


def execute(args):
    path = args.db.expanduser()
    if not path.is_file():
        raise ReminderError("请先初始化看板数据库")
    if args.command == "runs":
        return runs(path)
    if args.command == "reconcile":
        return reconcile(path, args.batch_id, args.message_id, args.mark)
    from app.db import Store

    from .plan_runner import plan_runs, reconcile_plan, tick_plans

    board = Store(path, create=False)
    if args.command == "plan-runs":
        return plan_runs(board.path)
    if args.command == "reconcile-plan":
        return reconcile_plan(board.path, args.batch_id, args.message_id, args.mark)
    return tick_plans(board.path, lambda _: board.read(), dry_run=not args.send)


def main():
    args = parser().parse_args()
    try:
        output = execute(args)
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    except ReminderError as exc:
        print(str(exc), file=sys.stderr)
    except (OSError, UnicodeError, sqlite3.Error, ValueError):
        print("提醒操作失败，请检查本机数据库、文件权限与配置格式。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
