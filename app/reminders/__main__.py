"""Operator-only controls. No CLI flags for recipient overrides or arbitrary relay URLs."""

import json
import os
import sqlite3
import sys
from argparse import ArgumentParser
from pathlib import Path

from .rules import ReminderError, mail_clock, parse_day
from .runner import approval_digest, enable, preview, tick
from .smtp import SmtpTransport, private_file
from .storage import configure, connect, disable, read_policy, reconcile, runs


def parser():
    p = ArgumentParser(description="本机提醒管理（默认禁发，不自动配置收件人）")
    p.add_argument("--db", type=Path, required=True, help="已初始化的本机看板数据库")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("configure", help="导入规则并关闭发送").add_argument("--policy", required=True)
    sub.add_parser("preview", help="只预览，不联网").add_argument("--date")
    sub.add_parser("enable", help="核对当天预览后方可启用").add_argument("--confirm", required=True)
    sub.add_parser("disable", help="暂停后续自动发信")
    sub.add_parser("tick", help="按本机配置扫描").add_argument("--dry-run", action="store_true")
    sub.add_parser("runs", help="最近 100 条批次")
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
    if args.command == "disable":
        disable(path)
        return {"enabled": False}
    if args.command == "runs":
        return runs(path)
    if args.command == "reconcile":
        return reconcile(path, args.batch_id, args.message_id, args.mark)
    from app.db import Store

    if args.command in ("tick-plans", "plan-runs", "reconcile-plan"):
        from .plan_runner import plan_runs, reconcile_plan, tick_plans

        board = Store(path, create=False)
        if args.command == "plan-runs":
            return plan_runs(board.path)
        if args.command == "reconcile-plan":
            return reconcile_plan(board.path, args.batch_id, args.message_id, args.mark)
        return tick_plans(board.path, lambda _: board.read(), dry_run=not args.send)
    board = Store(path)

    def load_board(project_id):
        return board.read()

    if args.command == "tick":
        return tick(path, load_board, dry_run=args.dry_run)
    snapshot = load_board(1)
    if args.command == "configure":
        cfg = json.loads(private_file(args.policy))
        if not isinstance(cfg, dict) or cfg.get("timezone") != snapshot["timezone"]:
            raise ReminderError("请配置与项目一致的 IANA 时区")
        configure(path, cfg)
        return {"enabled": False, "next": "preview"}
    if args.command == "enable":
        enable(path, snapshot, args.confirm, SmtpTransport())
        return {"enabled": True, "transport_armed": os.getenv("TM_BOARD_MAIL_SEND") == "1"}
    today = mail_clock().date()
    day = parse_day(args.date) if args.date else today
    with connect(path) as c:
        p = read_policy(c)
    output = preview(snapshot["data"], day.isoformat(), db_path=path, timezone=snapshot["timezone"])
    if day == today and p["settings"]["recipients"]:
        try:
            relay = SmtpTransport()
            output["approval_hash"] = approval_digest(p, snapshot, day, relay)
            output["approval_scope"] = (
                "仅限北京时间当天、当前数据和当前邮件策略。先核对私有名单及每个收件人的预览。"
            )
        except ReminderError as exc:
            output["approval_blocked"] = str(exc)
    return output


def main():
    args = parser().parse_args()
    try:
        output = execute(args)
        if args.command == "tick" and args.dry_run:
            # A scheduled dry-run must not persist unredacted titles in the journal.
            output = {k: output[k] for k in ("preview_only", "business_date", "count", "enabled")}
        print(json.dumps(output, ensure_ascii=False, indent=2))
        return 0
    except ReminderError as exc:
        print(str(exc), file=sys.stderr)
    except (OSError, UnicodeError, sqlite3.Error, ValueError):
        print("提醒操作失败，请检查本机数据库、文件权限与配置格式。", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
