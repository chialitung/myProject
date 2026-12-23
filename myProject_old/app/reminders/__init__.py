"""Scheduled mail plans and SMTP configuration."""

from .rules import task_alerts

__all__ = ["observe_change", "register", "task_alerts"]


def observe_change(conn, before, after, *, project_id=1, imported=False):
    if imported and project_id == 1:
        from app.domain.checks import BoardError

        from .plan_runner import plan_busy
        from .plans import pause_all

        if plan_busy(conn):
            raise BoardError("mail_busy", "有邮件正在提交，请稍后再导入。", 409)
        pause_all(conn, "imported")


def register(app, db_path, load_board):
    from .editor import install
    from .plan_runner import install as install_plan_runs
    from .plans import install as install_plans

    prefix = "/api/v1/projects/{project_id}/reminders"
    install(app, prefix, db_path)
    install_plans(app, prefix, db_path, load_board)
    install_plan_runs(app, prefix, db_path)
