from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from datetime import date
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from fastapi.responses import FileResponse

from app.db.backups import (
    create_sqlite_backup,
    list_backups,
    resolve_backup_path,
    restore_sqlite_backup,
)
from app.db.connection import db_transaction, open_connection, utc_now_iso
from app.domain.rules import RuleConditions
from app.schemas.models import (
    BackupOut,
    BudgetCapIn,
    DashboardSummaryOut,
    EndedTemplateItemOut,
    EntityAnalyticsOut,
    MarkTemplatePaidIn,
    MonthGoalIn,
    MonthGoalOut,
    RadarCandidateOut,
    RuleCreateIn,
    RuleDryRunIn,
    RuleDryRunOut,
    RuleOut,
    RuleUpdateIn,
    TemplateChecklistRowOut,
    TemplateItemCreateIn,
    TemplateItemUpdateIn,
    YearlyAnalyticsOut,
)
from app.services.analytics import (
    get_dashboard_summary,
    get_entity_analytics,
    get_recurring_radar,
    get_yearly_analytics,
)
from app.services.rules import (
    apply_rule_retroactively,
    create_rule,
    delete_rule,
    dry_run_rule_conditions,
    list_rules,
    update_rule,
)
from app.services.template import (
    CapKind,
    change_budget_cap,
    create_template_item,
    delete_template_item,
    get_month_goal,
    get_template_checklist,
    list_ended_template_items,
    mark_template_item_paid,
    replace_month_budget,
    reset_month_goal,
    resume_template_item,
    set_template_month_skip,
    update_template_item,
    upsert_month_goal,
)

router = APIRouter(prefix="/api", tags=["dashboard-template-rules"])


def get_conn() -> Iterator[sqlite3.Connection]:
    conn = open_connection()
    try:
        yield conn
    finally:
        conn.close()


@router.get("/dashboard", response_model=DashboardSummaryOut)
def get_dashboard(
    month: str = Query(pattern=r"^[1-9]\d{3}-(0[1-9]|1[0-2])$"),
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> DashboardSummaryOut:
    as_of_dt = date.fromisoformat(as_of) if as_of else None
    return get_dashboard_summary(conn, month=month, as_of_date=as_of_dt)


@router.get("/analytics/yearly", response_model=YearlyAnalyticsOut)
def get_yearly_summary(
    year: int = Query(default_factory=lambda: date.today().year, ge=1900, le=2100),
    conn: sqlite3.Connection = Depends(get_conn),
) -> YearlyAnalyticsOut:
    return get_yearly_analytics(conn, year=year)


@router.get("/analytics/{entity_type}/{entity_id}", response_model=EntityAnalyticsOut)
def get_entity_detail(
    entity_type: Literal["merchant", "group", "tag"],
    entity_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> EntityAnalyticsOut:
    try:
        return get_entity_analytics(conn, entity_type=entity_type, entity_id=entity_id)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/template/checklist", response_model=list[TemplateChecklistRowOut])
def get_checklist(
    month: str = Query(pattern=r"^[1-9]\d{3}-(0[1-9]|1[0-2])$"),
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[TemplateChecklistRowOut]:
    as_of_dt = date.fromisoformat(as_of) if as_of else None
    return get_template_checklist(conn, month=month, as_of_date=as_of_dt)


@router.get("/template/items/ended", response_model=list[EndedTemplateItemOut])
def get_ended_template_items(
    month: str = Query(pattern=r"^[1-9]\d{3}-(0[1-9]|1[0-2])$"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[EndedTemplateItemOut]:
    return list_ended_template_items(conn, month=month)


@router.post("/template/items")
def post_template_item(
    payload: TemplateItemCreateIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, int]:
    try:
        item_id = create_template_item(conn, payload)
        return {"id": item_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/template/items/{item_id}")
def patch_template_item(
    item_id: int,
    payload: TemplateItemUpdateIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, int | str]:
    try:
        resulting_id = update_template_item(conn, item_id, payload)
        return {"status": "ok", "id": resulting_id}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/template/items/{item_id}")
def remove_template_item(
    item_id: int,
    from_month: str | None = Query(default=None, pattern=r"^[1-9]\d{3}-(0[1-9]|1[0-2])$"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    delete_template_item(conn, item_id, from_month=from_month)
    return {"status": "deleted"}


@router.post("/template/items/{item_id}/resume")
def post_resume_template_item(
    item_id: int,
    from_month: str = Query(pattern=r"^[1-9]\d{3}-(0[1-9]|1[0-2])$"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, int]:
    try:
        resumed_id = resume_template_item(conn, item_id, from_month=from_month)
        return {"id": resumed_id}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/template/items/{item_id}/mark-paid")
def post_mark_template_paid(
    item_id: int,
    payload: MarkTemplatePaidIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, int]:
    try:
        txn_id = mark_template_item_paid(conn, item_id=item_id, payload=payload)
        return {"transaction_id": txn_id}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/template/items/{item_id}/skip")
def post_skip_template_item(
    item_id: int,
    month: str = Query(pattern=r"^[1-9]\d{3}-(0[1-9]|1[0-2])$"),
    skip: bool = Query(default=True),
    occurrence_date: str | None = None,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    try:
        set_template_month_skip(conn, item_id=item_id, month=month, skip=skip, occurrence_date=occurrence_date)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"status": "ok"}


@router.get("/goals", response_model=MonthGoalOut)
def get_goals(
    month: str = Query(pattern=r"^(default|\d{4}-\d{2})$"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> MonthGoalOut:
    return get_month_goal(conn, month)


@router.put("/goals", response_model=MonthGoalOut)
def put_goals(
    payload: MonthGoalIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> MonthGoalOut:
    return upsert_month_goal(conn, payload)


BudgetMonth = Annotated[str, Path(pattern=r"^[1-9]\d{3}-(0[1-9]|1[0-2])$")]


@router.delete("/goals/{month}", response_model=MonthGoalOut)
def delete_goal_override(month: BudgetMonth, conn: sqlite3.Connection = Depends(get_conn)) -> MonthGoalOut:
    return reset_month_goal(conn, month)


@router.put("/budgets/{month}/{kind}/{entity_id}")
def put_cap(
    month: BudgetMonth,
    kind: CapKind,
    entity_id: int,
    payload: BudgetCapIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    try:
        change_budget_cap(conn, month, kind, entity_id, payload.cap_cents)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": "saved"}


@router.delete("/budgets/{month}/{kind}/{entity_id}")
def delete_cap(
    month: BudgetMonth,
    kind: CapKind,
    entity_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    try:
        change_budget_cap(conn, month, kind, entity_id, None, reset=True)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"status": "reset"}


@router.post("/budgets/{month}/{action}")
def change_month_budget(
    month: BudgetMonth, action: Literal["copy-previous", "reset"], conn: sqlite3.Connection = Depends(get_conn)
) -> dict[str, str]:
    replace_month_budget(conn, month, copy_previous=action == "copy-previous")
    return {"status": "saved"}


@router.get("/rules", response_model=list[RuleOut])
def get_all_rules(conn: sqlite3.Connection = Depends(get_conn)) -> list[RuleOut]:
    return list_rules(conn)


@router.post("/rules/dry-run", response_model=RuleDryRunOut)
def post_rule_dry_run(
    payload: RuleDryRunIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> RuleDryRunOut:
    conditions = RuleConditions.model_validate(payload.model_dump(exclude={"actions"}))
    try:
        return dry_run_rule_conditions(conn, conditions=conditions, actions=payload.actions)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/rules", response_model=RuleOut)
def post_rule(
    payload: RuleCreateIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> RuleOut:
    try:
        return create_rule(conn, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.patch("/rules/{rule_id}", response_model=RuleOut)
def patch_rule(
    rule_id: int,
    payload: RuleUpdateIn,
    conn: sqlite3.Connection = Depends(get_conn),
) -> RuleOut:
    try:
        return update_rule(conn, rule_id, payload)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/rules/{rule_id}/apply")
def post_apply_rule(
    rule_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, int]:
    try:
        cnt = apply_rule_retroactively(conn, rule_id)
        return {"updated_count": cnt}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.delete("/rules/{rule_id}")
def remove_rule(
    rule_id: int,
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    delete_rule(conn, rule_id)
    return {"status": "deleted"}


@router.get("/radar", response_model=list[RadarCandidateOut])
def get_radar(
    as_of: str | None = Query(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$"),
    conn: sqlite3.Connection = Depends(get_conn),
) -> list[RadarCandidateOut]:
    as_of_dt = date.fromisoformat(as_of) if as_of else None
    return get_recurring_radar(conn, as_of_date=as_of_dt)


@router.post("/radar/dismiss")
def dismiss_radar(
    merchant_id: int = Query(...),
    cadence: Literal["weekly", "monthly", "yearly"] = Query(...),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, str]:
    with db_transaction(conn):
        conn.execute(
            "INSERT OR REPLACE INTO radar_dismissals (merchant_id, cadence, dismissed_at) VALUES (?, ?, ?)",
            (merchant_id, cadence, utc_now_iso()),
        )
    return {"status": "dismissed"}


@router.get("/settings/backups", response_model=list[BackupOut])
def get_backups() -> list[BackupOut]:
    return [BackupOut.model_validate(item) for item in list_backups()]


@router.post("/settings/backups", response_model=BackupOut)
def create_manual_backup() -> BackupOut:
    path = create_sqlite_backup("pre_import", label="manual")
    if path is None:
        raise HTTPException(status_code=400, detail="Database file not yet initialized")
    items = list_backups()
    for item in items:
        if item["file_name"] == path.name:
            return BackupOut.model_validate(item)
    raise HTTPException(status_code=500, detail="Backup created but not listed")


@router.get("/settings/backups/download")
def download_backup(backup_id: str = Query(...)) -> FileResponse:
    try:
        path = resolve_backup_path(backup_id)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path=path, filename=path.name, media_type="application/octet-stream")


@router.post("/settings/backups/restore")
def restore_backup(backup_id: str = Query(...)) -> dict[str, str]:
    try:
        path = resolve_backup_path(backup_id)
        restore_sqlite_backup(path)
        return {"status": "restored", "backup_id": backup_id}
    except (ValueError, FileNotFoundError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
