"""Scheduled reminders never send on import, during preview or during a dry run."""

from .rules import ReminderError, task_alerts
from .runner import enable, preview, tick
from .storage import configure, disable, observe_change as observe_legacy_change, reconcile, runs

__all__ = [
    "configure",
    "disable",
    "enable",
    "observe_change",
    "preview",
    "reconcile",
    "register",
    "runs",
    "task_alerts",
    "tick",
]



def observe_change(conn, before, after, *, project_id=1, imported=False):
    if imported and project_id == 1:
        from .plan_runner import plan_busy
        from .plans import pause_all
        from app.domain.checks import BoardError

        if plan_busy(conn):
            raise BoardError("mail_busy", "有邮件正在提交，请稍后再导入。", 409)
        pause_all(conn, "imported")
    observe_legacy_change(conn, before, after, project_id=project_id, imported=imported)

def register(app, db_path, load_board):
    """The local settings page may edit rules, but never approve or send mail."""
    from fastapi import HTTPException


    from .editor import install
    from .plan_runner import install as install_plan_runs
    from .plans import install as install_plans

    prefix = "/api/v1/projects/{project_id}/reminders"
    install(app, prefix, db_path)
    install_plans(app, prefix, db_path, load_board)
    install_plan_runs(app, prefix, db_path)

    @app.post(prefix + "/preview")
    def preview_endpoint(project_id: int, payload: dict | None = None):
        if project_id != 1:
            raise HTTPException(404, "项目不存在")
        payload = payload or {}
        if set(payload) - {"date", "business_date"} or len(payload) > 1:
            raise HTTPException(422, "预览仅允许指定业务日期")
        s = load_board(project_id)
        requested = payload.get("date", payload.get("business_date"))
        try:
            return preview(
                s["data"], requested, timezone=s["timezone"], db_path=db_path, project_id=project_id
            )
        except ReminderError as exc:
            raise HTTPException(422, str(exc)) from None

    @app.get(prefix + "/runs")
    def runs_endpoint(project_id: int):
        if project_id != 1:
            raise HTTPException(404, "项目不存在")
        return runs(db_path, project_id)
