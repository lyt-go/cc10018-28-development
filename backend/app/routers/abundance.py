"""物种丰度导入账接口。

浮游生物调查的单行登记保留不变；整份航次丰度表走这里：

* `POST /api/abundance-import/batches` 导入原件（同一原件可安全重发）
* `GET  /api/abundance-import/lookup` 按原件标识 + 原文件行号查已受理结果
* `POST /api/abundance-import/ledgers/{id}/rows/{row_no}/corrections` 补填单位
* `POST /api/abundance-import/ledgers/{id}/retry-acceptance` 重试受理核验
* `POST /api/abundance-import/ledgers/{id}/rechecks` 生物多样性评估发起复核

路由必须在 `/api/{module}` 动态路由之前注册，否则 `abundance-import` 会被
当成业务模块名匹配走。
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query

from app.schemas import ActionResult
from app.services.abundance_import import abundance_service

router = APIRouter(prefix="/api/abundance-import", tags=["物种丰度导入"])


def _get_ledger_or_404(ledger_id: int) -> dict[str, Any]:
    ledger = abundance_service.get_ledger(ledger_id)
    if ledger is None:
        raise HTTPException(status_code=404, detail=f"物种丰度导入账 {ledger_id} 不存在")
    return ledger


@router.post("/batches", response_model=ActionResult)
def import_batch(payload: dict[str, Any]) -> ActionResult:
    """导入一份航次丰度表原件。"""
    result = abundance_service.import_batch(payload)
    return ActionResult(
        ok=bool(result.get("ok")),
        message=str(result.get("message", "")),
        entry=result,
    )


@router.get("/lookup")
def lookup(
    file_key: str | None = Query(default=None, alias="file_key"),
    file_name: str | None = Query(default=None, alias="file_name"),
    row_no: int | None = Query(default=None, alias="row_no"),
    voyage_no: str | None = Query(default=None, alias="voyage_no"),
    station: str | None = Query(default=None, alias="station"),
) -> dict[str, Any]:
    """按原件标识和原文件行号查询已受理结果。"""
    return abundance_service.lookup(
        file_key=file_key,
        file_name=file_name,
        row_no=row_no,
        voyage_no=voyage_no,
        station=station,
    )


@router.get("/ledgers")
def list_ledgers(
    voyage_no: str | None = Query(default=None),
    station: str | None = Query(default=None),
    file_key: str | None = Query(default=None),
) -> dict[str, Any]:
    return abundance_service.list_ledgers(
        voyage_no=voyage_no, station=station, file_key=file_key)


@router.get("/ledgers/{ledger_id}")
def get_ledger(ledger_id: int) -> dict[str, Any]:
    return _get_ledger_or_404(ledger_id)


@router.get("/ledgers/{ledger_id}/rechecks")
def list_ledger_rechecks(ledger_id: int) -> dict[str, Any]:
    _get_ledger_or_404(ledger_id)
    return abundance_service.list_rechecks(ledger_id=ledger_id)


@router.post("/ledgers/{ledger_id}/rows/{row_no}/corrections", response_model=ActionResult)
def correct_row(ledger_id: int, row_no: int, payload: dict[str, Any]) -> ActionResult:
    """补填某原文件行的单位（或丰度）；样本编号沿用原值。"""
    result = abundance_service.correct_row(ledger_id, row_no, payload)
    return ActionResult(
        ok=bool(result.get("ok")),
        message=str(result.get("message", "")),
        entry=result,
    )


@router.post("/ledgers/{ledger_id}/retry-acceptance", response_model=ActionResult)
def retry_acceptance(ledger_id: int) -> ActionResult:
    """对同一导入账里尚未受理的行重试受理核验。"""
    result = abundance_service.retry_accept(ledger_id)
    return ActionResult(
        ok=bool(result.get("ok")),
        message=str(result.get("message", "")),
        entry=result,
    )


@router.post("/ledgers/{ledger_id}/rechecks", response_model=ActionResult)
def create_recheck(ledger_id: int, payload: dict[str, Any]) -> ActionResult:
    """生物多样性评估从导入账中选取有效调查发起复核。"""
    result = abundance_service.create_recheck(ledger_id, payload)
    return ActionResult(
        ok=bool(result.get("ok")),
        message=str(result.get("message", "")),
        entry=result,
    )


@router.get("/rechecks/{recheck_id}")
def get_recheck(recheck_id: int) -> dict[str, Any]:
    recheck = abundance_service.get_recheck(recheck_id)
    if recheck is None:
        raise HTTPException(status_code=404, detail=f"复核 {recheck_id} 不存在")
    return recheck


@router.get("/biodiversity-workbench")
def biodiversity_workbench(station: str | None = Query(default=None)) -> dict[str, Any]:
    """评估工作台取数：按站点列出导入账、复核和进入资格，便于直接发起复核。"""
    payload = abundance_service.list_ledgers(station=station)
    ledgers = payload["items"]
    return {
        "station": station,
        "ledgers": ledgers,
        "ledger_count": len(ledgers),
        "rechecks": abundance_service.list_rechecks(station=station)["items"],
    }
