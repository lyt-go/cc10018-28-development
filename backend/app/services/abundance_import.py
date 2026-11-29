"""物种丰度导入账领域服务。

浮游生物调查原本只有单行登记，这个服务负责把一整份航次丰度表整理成
「物种丰度导入账」：

* 一份账只归属某次航次和该航次下的一个选定站点，所选海域由航次决定；
* 行级受理：样本编号、站号/海域、丰度和单位逐行核验，只有「已受理」的
  行才进入复核；
* 空白丰度不按零处理，实测零丰度原样保留；
* 同一原件重复导入时按原文件行号幂等，已受理行不重复写入、也不被覆盖；
* 生物多样性评估发起的复核只统计「已受理 + 可追到原文件行」的样本，
  待修正行会被明确标注不能用于哪一次复核。

存储仍是内存实现，与 `app.store` 中 18 个业务模块分开，避免把导入账
误当成普通业务模块。
"""
from __future__ import annotations

import hashlib
import json
import math
import threading
from datetime import datetime, timezone
from typing import Any

from app.store import store

# 行级受理状态
ACCEPTED = "已受理"
PENDING = "待修正"
REJECTED = "已退回"

STATUS_CODE = {
    ACCEPTED: "accepted",
    PENDING: "pending_correction",
    REJECTED: "rejected",
}

# 可识别的丰度单位；比较前统一小写、去空格、把上标还原成普通字符。
_UNIT_ALIASES = {
    "cells/l": "cells/L",
    "cell/l": "cells/L",
    "cellsl-1": "cells/L",
    "cells/l-1": "cells/L",
    "细胞/l": "cells/L",
    "细胞/升": "cells/L",
    "个/l": "个/L",
    "个l-1": "个/L",
    "个/l-1": "个/L",
    "个/升": "个/L",
    "ind/l": "ind/L",
    "individuals/l": "ind/L",
    "cells/m3": "cells/m³",
    "cell/m3": "cells/m³",
    "cellsm-3": "cells/m³",
    "cells/m-3": "cells/m³",
    "细胞/m3": "cells/m³",
    "个/m3": "个/m³",
    "个m-3": "个/m³",
    "个/m-3": "个/m³",
    "ind/m3": "ind/m³",
    "individuals/m3": "ind/m³",
    "10^4cells/l": "10⁴cells/L",
    "x10^4cells/l": "10⁴cells/L",
    "×10^4cells/l": "10⁴cells/L",
    "10^4cells/l-1": "10⁴cells/L",
    "10^4个/l": "10⁴个/L",
}


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _pick(raw: dict[str, Any], keys: list[str], default: Any = None) -> Any:
    for key in keys:
        if key in raw and raw[key] is not None:
            return raw[key]
    return default


def _text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def _to_int(value: Any, fallback: int) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return fallback


def _normalise_unit(unit: str) -> str | None:
    text = unit.strip().lower().replace(" ", "").replace("·", "")
    text = (
        text.replace("⁻¹", "-1")
        .replace("³", "3")
        .replace("²", "2")
        .replace("μ", "u")
    )
    return _UNIT_ALIASES.get(text)


def _parse_abundance(raw: Any) -> tuple[float | None, str, str]:
    """返回 (数值, 状态, 说明)。

    状态：number=有效数值；blank=空白（绝不充作 0）；invalid=无法解析。
    """
    if raw is None:
        return None, "blank", "丰度为空"
    if isinstance(raw, bool):
        return None, "invalid", f"丰度「{raw}」不是有效数值"
    if isinstance(raw, (int, float)):
        value = float(raw)
        if math.isnan(value) or math.isinf(value) or value < 0:
            return None, "invalid", f"丰度「{raw}」不是有效的非负数值"
        return value, "number", ""
    text = str(raw).strip()
    if text == "":
        return None, "blank", "丰度为空"
    normalised = text.replace(",", "").replace("，", "")
    try:
        value = float(normalised)
    except ValueError:
        return None, "invalid", f"丰度「{text}」不是有效数值"
    if math.isnan(value) or math.isinf(value) or value < 0:
        return None, "invalid", f"丰度「{text}」不是有效的非负数值"
    return value, "number", ""


class AbundanceImportService:
    """航次丰度表导入、逐行受理、复核取数的内存领域服务。"""

    def __init__(self) -> None:
        self._ledgers: list[dict[str, Any]] = []
        self._rechecks: list[dict[str, Any]] = []
        self._ledger_seq = 0
        self._recheck_seq = 0
        self._lock = threading.RLock()

    # ------------------------------------------------------------------
    # 对外入口
    # ------------------------------------------------------------------
    def reset(self) -> None:
        """测试辅助：清空导入账与复核记录。"""
        with self._lock:
            self._ledgers.clear()
            self._rechecks.clear()
            self._ledger_seq = 0
            self._recheck_seq = 0

    def import_batch(self, payload: dict[str, Any]) -> dict[str, Any]:
        """导入一份原件；同一原件重发时按原文件行返回已受理结果。"""
        with self._lock:
            scope, error = self._resolve_scope(payload)
            if error:
                return {"ok": False, "message": error}

            raw_rows = _pick(payload, ["rows", "records", "数据行", "明细"], [])
            if not isinstance(raw_rows, list) or not raw_rows:
                return {"ok": False, "message": "请提供原文件中的数据行（rows）"}

            ledger = self._find_ledger(scope)
            if ledger is None:
                # 同一原件不能拆成两份账：文件名/原件标识已归属别的航次或站点时直接拒绝。
                conflict = self._find_ledger_by_file(scope["file_key"])
                if conflict is not None:
                    return {
                        "ok": False,
                        "message": (
                            f"原件已归属导入账 {conflict['ledger_no']}"
                            f"（航次 {conflict['voyage_no']}，站点 {conflict['station']}），"
                            f"一份账只能归该航次及选定站点，不能再导入到"
                            f"{scope['voyage_no']} / {scope['station']}"
                        ),
                        "ledger": self._ledger_view(conflict),
                    }
            created = ledger is None
            if ledger is None:
                self._ledger_seq += 1
                ledger = {
                    "id": self._ledger_seq,
                    "ledger_no": f"ABL-{self._ledger_seq:04d}",
                    "voyage_no": scope["voyage_no"],
                    "voyage_id": scope["voyage_id"],
                    "sea_area": scope["sea_area"],
                    "station": scope["station"],
                    "station_no": scope["station_no"],
                    "station_key": scope["station_key"],
                    "file_key": scope["file_key"],
                    "file_name": scope["file_name"],
                    "created_at": _now(),
                    "updated_at": _now(),
                    "rows": [],
                }
                self._ledgers.append(ledger)
            else:
                # 同一原件重发时，文件名等展示信息可以补齐，但归属不变。
                if scope["file_name"] and not ledger.get("file_name"):
                    ledger["file_name"] = scope["file_name"]

            existing = {row["row_no"]: row for row in ledger["rows"]}
            seen_row_nos: set[int] = set()
            response_rows: list[dict[str, Any]] = []
            newly_accepted = 0
            already_accepted = 0
            duplicate_skipped = 0

            for index, raw in enumerate(raw_rows, start=1):
                if not isinstance(raw, dict):
                    raw = {"丰度": raw}
                row = self._normalise_row(raw, index, ledger)

                if row["row_no"] in seen_row_nos:
                    row["admission"] = REJECTED
                    row["admission_code"] = STATUS_CODE[REJECTED]
                    row["issue"] = f"原文件第{row['row_no']}行重复出现，仅保留首行"
                    row["accepted"] = False
                    duplicate_skipped += 1
                    response_rows.append(self._import_row_view(row, ledger, written=False))
                    continue
                seen_row_nos.add(row["row_no"])

                old = existing.get(row["row_no"])
                if old is not None and old.get("admission") == ACCEPTED:
                    # 已受理的原文件行绝不重复写入，也绝不被原件覆盖。
                    already_accepted += 1
                    response_rows.append(
                        self._import_row_view(old, ledger, written=False, already_accepted=True)
                    )
                    continue

                if old is not None:
                    # 待修正/已退回行：同一原件重发时刷新原始值，保留原样本编号。
                    if not row["sample_no"] and old.get("sample_no"):
                        row["sample_no"] = old["sample_no"]
                        row["sample_identity"] = self._sample_identity(ledger, row)
                    became_accepted = row["admission"] == ACCEPTED
                    if became_accepted:
                        newly_accepted += 1
                    old.update(row)
                    old["accepted_at"] = _now() if old["admission"] == ACCEPTED else None
                    old["accepted_sample_id"] = (
                        f"{ledger['ledger_no']}-R{old['row_no']}"
                        if old["admission"] == ACCEPTED else None
                    )
                    ledger["rows"][ledger["rows"].index(old)] = old
                    # 只有这次从未受理变成已受理，才算“写入”了新行。
                    response_rows.append(
                        self._import_row_view(old, ledger, written=became_accepted)
                    )
                    continue

                # 新行：只有已受理的有效样本才算“写入”，失败行仍登记为待修正/已退回。
                if row["admission"] == ACCEPTED:
                    newly_accepted += 1
                    row["accepted_at"] = _now()
                    row["accepted_sample_id"] = f"{ledger['ledger_no']}-R{row['row_no']}"
                ledger["rows"].append(row)
                response_rows.append(
                    self._import_row_view(
                        row, ledger, written=row["admission"] == ACCEPTED
                    )
                )

            ledger["updated_at"] = _now()
            summary = self._ledger_summary(ledger)
            summary.update({
                "batch_row_count": len(raw_rows),
                "newly_accepted": newly_accepted,
                "already_accepted": already_accepted,
                "duplicate_skipped": duplicate_skipped,
            })

            if created:
                message = (
                    f"已创建物种丰度导入账 {ledger['ledger_no']}："
                    f"受理 {summary['accepted']} 行，待修正 {summary['pending_correction']} 行，"
                    f"退回 {summary['rejected']} 行"
                )
            else:
                message = (
                    f"原件已导入过，沿用导入账 {ledger['ledger_no']}；"
                    f"本次补写新受理 {newly_accepted} 行，"
                    f"已受理的 {already_accepted} 行未重复写入"
                )

            return {
                "ok": True,
                "message": message,
                "created": created,
                "reused": not created,
                "ledger": self._ledger_view(ledger),
                "rows": response_rows,
                "summary": summary,
            }

    def list_ledgers(
        self,
        *,
        voyage_no: str | None = None,
        station: str | None = None,
        file_key: str | None = None,
    ) -> dict[str, Any]:
        with self._lock:
            items = self._ledgers
            if voyage_no:
                items = [item for item in items if item["voyage_no"] == voyage_no]
            if station:
                items = [
                    item for item in items
                    if station in item["station"] or station == item.get("station_no")
                ]
            if file_key:
                items = [item for item in items if item["file_key"] == file_key]
            return {
                "items": [self._ledger_view(item) for item in items],
                "total": len(items),
            }

    def get_ledger(self, ledger_id: int) -> dict[str, Any] | None:
        with self._lock:
            ledger = self._find_ledger_by_id(ledger_id)
            return self._ledger_view(ledger) if ledger else None

    def lookup(
        self,
        *,
        file_key: str | None = None,
        file_name: str | None = None,
        row_no: int | None = None,
        voyage_no: str | None = None,
        station: str | None = None,
    ) -> dict[str, Any]:
        """按原件标识 + 原文件行号查询已受理结果（用于重发后核对）。"""
        with self._lock:
            ledgers = list(self._ledgers)
            if file_key:
                ledgers = [item for item in ledgers if item["file_key"] == file_key]
            if file_name:
                ledgers = [item for item in ledgers if item.get("file_name") == file_name]
            if voyage_no:
                ledgers = [item for item in ledgers if item["voyage_no"] == voyage_no]
            if station:
                ledgers = [
                    item for item in ledgers
                    if station in item["station"] or station == item.get("station_no")
                ]

            matches: list[dict[str, Any]] = []
            for ledger in ledgers:
                for row in ledger["rows"]:
                    if row_no is not None and row["row_no"] != row_no:
                        continue
                    matches.append({
                        "ledger_id": ledger["id"],
                        "ledger_no": ledger["ledger_no"],
                        "voyage_no": ledger["voyage_no"],
                        "station": ledger["station"],
                        "row": self._public_row(row, ledger),
                    })
            if not ledgers:
                return {
                    "ok": False,
                    "message": "未找到该原件对应的导入账",
                    "ledger": None,
                    "row": None,
                    "matches": [],
                }
            # 单个账、单个行时给出便捷字段；多账多行仍以 matches 为准。
            only_ledger = self._ledger_view(ledgers[0]) if len(ledgers) == 1 else None
            only_row = matches[0]["row"] if len(matches) == 1 else None
            return {
                "ok": True,
                "message": (
                    f"按原文件行查到 {len(matches)} 条记录"
                    if matches else "原件已导入，但未找到指定行"
                ),
                "ledger": only_ledger,
                "row": only_row,
                "matches": matches,
            }

    def correct_row(
        self, ledger_id: int, row_no: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        """补填某一原文件行的单位/丰度；样本编号始终沿用原值。"""
        with self._lock:
            ledger = self._find_ledger_by_id(ledger_id)
            if ledger is None:
                return {"ok": False, "message": f"导入账 {ledger_id} 不存在"}
            row = next((item for item in ledger["rows"] if item["row_no"] == row_no), None)
            if row is None:
                return {"ok": False, "message": f"导入账中不存在原文件第{row_no}行"}

            incoming_sample_no = _text(_pick(payload, ["sample_no", "样本编号", "样本号"]))
            original_sample_no = row.get("sample_no", "")
            if incoming_sample_no and original_sample_no and incoming_sample_no != original_sample_no:
                return {
                    "ok": False,
                    "message": (
                        f"补填时须沿用原有样本编号 {original_sample_no}，"
                        f"不能改为 {incoming_sample_no}"
                    ),
                    "sample_no_preserved": True,
                    "ledger": self._ledger_view(ledger),
                    "row": self._public_row(row, ledger),
                }

            unit_supplied = any(key in payload for key in ("unit", "单位"))
            abundance_supplied = any(
                key in payload for key in ("abundance", "丰度", "个体密度", "abundance_raw")
            )
            if not unit_supplied and not abundance_supplied:
                return {
                    "ok": False,
                    "message": "请提供要补填的单位（unit）",
                    "sample_no_preserved": True,
                    "ledger": self._ledger_view(ledger),
                    "row": self._public_row(row, ledger),
                }

            if row["admission"] == ACCEPTED:
                incoming_unit = _text(_pick(payload, ["unit", "单位"]))
                if not incoming_unit or incoming_unit == row.get("unit", ""):
                    return {
                        "ok": True,
                        "message": (
                            f"第{row_no}行已受理，样本编号 {original_sample_no} 保持不变，无需重复补填"
                        ),
                        "sample_no_preserved": True,
                        "ledger": self._ledger_view(ledger),
                        "row": self._public_row(row, ledger),
                    }
                return {
                    "ok": False,
                    "message": (
                        f"第{row_no}行已受理，不能直接改单位；如需变更请申请重算"
                    ),
                    "sample_no_preserved": True,
                    "ledger": self._ledger_view(ledger),
                    "row": self._public_row(row, ledger),
                }

            if unit_supplied:
                row["unit"] = _text(_pick(payload, ["unit", "单位"]))
            if abundance_supplied:
                row["abundance_raw"] = _text(
                    _pick(payload, ["abundance", "丰度", "个体密度", "abundance_raw"])
                )
            # 样本编号永远沿用原值：即使请求里带了同值也保持，不带也保持。
            row["sample_no"] = original_sample_no
            row["sample_identity"] = self._sample_identity(ledger, row)
            row["revision"] = int(row.get("revision", 0)) + 1

            self._evaluate_row(row, ledger)
            if row["admission"] == ACCEPTED:
                row["accepted_at"] = _now()
                row["accepted_sample_id"] = f"{ledger['ledger_no']}-R{row['row_no']}"
                message = (
                    f"第{row_no}行单位已补填并受理，样本编号沿用 {original_sample_no}"
                )
            else:
                row["accepted_at"] = None
                row["accepted_sample_id"] = None
                message = f"第{row_no}行已补填，但仍待修正：{row['issue']}"
            ledger["updated_at"] = _now()

            return {
                "ok": True,
                "message": message,
                "sample_no_preserved": True,
                "assigned_sample_no": original_sample_no,
                "ledger": self._ledger_view(ledger),
                "row": self._public_row(row, ledger),
                "summary": self._ledger_summary(ledger),
            }

    def retry_accept(self, ledger_id: int) -> dict[str, Any]:
        """对导入账中尚未受理的行重试受理核验。"""
        with self._lock:
            ledger = self._find_ledger_by_id(ledger_id)
            if ledger is None:
                return {"ok": False, "message": f"导入账 {ledger_id} 不存在"}
            changed = 0
            for row in ledger["rows"]:
                if row["admission"] == ACCEPTED:
                    continue
                before = row["admission"]
                self._evaluate_row(row, ledger)
                if row["admission"] == ACCEPTED:
                    row["accepted_at"] = _now()
                    row["accepted_sample_id"] = f"{ledger['ledger_no']}-R{row['row_no']}"
                    changed += 1
                elif before != row["admission"]:
                    changed += 1
            ledger["updated_at"] = _now()
            summary = self._ledger_summary(ledger)
            return {
                "ok": True,
                "message": (
                    f"重试受理完成：已受理 {summary['accepted']} 行，"
                    f"待修正 {summary['pending_correction']} 行，"
                    f"退回 {summary['rejected']} 行"
                ),
                "changed": changed,
                "ledger": self._ledger_view(ledger),
                "summary": summary,
            }

    # ------------------------------------------------------------------
    # 复核
    # ------------------------------------------------------------------
    def create_recheck(self, ledger_id: int, payload: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            ledger = self._find_ledger_by_id(ledger_id)
            if ledger is None:
                return {"ok": False, "message": f"导入账 {ledger_id} 不存在"}

            station = _text(
                _pick(payload, ["station", "station_name", "站点", "站点名称", "评估区域"])
            )
            if station and station != ledger["station"]:
                return {
                    "ok": False,
                    "message": (
                        f"导入账 {ledger['ledger_no']} 只归航次 {ledger['voyage_no']} "
                        f"的选定站点 {ledger['station']}，不能为 {station} 发起复核"
                    ),
                }
            sea_area = _text(_pick(payload, ["sea_area", "海域", "所属海域"]))
            if sea_area and sea_area != ledger["sea_area"]:
                return {
                    "ok": False,
                    "message": (
                        f"导入账 {ledger['ledger_no']} 属于{ledger['sea_area']}，"
                        f"不能按{sea_area}复核"
                    ),
                }

            assessor = _text(_pick(payload, ["assessor", "评估人", "复核人"])) or "评估员"
            assessment_id = _pick(payload, ["assessment_id", "biodiversity_index_id", "评估记录"])
            assessment = None
            if assessment_id is not None:
                assessment = next(
                    (
                        row for row in store.rows("biodiversity_index")
                        if int(row.get("id", 0)) == _to_int(assessment_id, -1)
                    ),
                    None,
                )
                if assessment is None:
                    return {
                        "ok": False,
                        "message": f"评估记录 {assessment_id} 不存在，无法关联复核",
                    }
                assessment_area = _text(assessment.get("评估区域"))
                if assessment_area and assessment_area not in (
                    ledger["station"], ledger["station_no"], ledger["sea_area"],
                ):
                    return {
                        "ok": False,
                        "message": (
                            f"评估记录 {assessment_id} 的区域为{assessment_area}，"
                            f"与导入账站点 {ledger['station']} 不一致"
                        ),
                    }
                if assessor == "评估员":
                    assessor = _text(assessment.get("评估人")) or assessor
            self._recheck_seq += 1
            recheck = {
                "id": self._recheck_seq,
                "recheck_no": f"RC-{self._recheck_seq:04d}",
                "ledger_id": ledger["id"],
                "ledger_no": ledger["ledger_no"],
                "voyage_no": ledger["voyage_no"],
                "station": ledger["station"],
                "station_no": ledger.get("station_no", ""),
                "sea_area": ledger["sea_area"],
                "assessor": assessor,
                "assessment_id": assessment.get("id") if assessment is not None else assessment_id,
                "assessment_status": assessment.get("status") if assessment is not None else None,
                "created_at": _now(),
            }
            self._rechecks.append(recheck)
            view = self._recheck_view(recheck)
            return {
                "ok": True,
                "message": view["message"],
                "can_proceed": view["can_proceed"],
                "wait_required": view["wait_required"],
                "recheck": view,
            }

    def list_rechecks(
        self, *, ledger_id: int | None = None, station: str | None = None
    ) -> dict[str, Any]:
        with self._lock:
            items = self._rechecks
            if ledger_id is not None:
                items = [item for item in items if item["ledger_id"] == ledger_id]
            if station:
                items = [item for item in items if station in item["station"]]
            views = [self._recheck_view(item) for item in items]
            return {"items": views, "total": len(views)}

    def get_recheck(self, recheck_id: int) -> dict[str, Any] | None:
        with self._lock:
            recheck = next(
                (item for item in self._rechecks if item["id"] == recheck_id), None
            )
            return self._recheck_view(recheck) if recheck else None

    # ------------------------------------------------------------------
    # 归属与行解析
    # ------------------------------------------------------------------
    def _resolve_scope(self, payload: dict[str, Any]) -> tuple[dict[str, Any], str]:
        voyage_no = _text(_pick(payload, ["voyage_no", "航次编号", "voyage"]))
        voyage_id_raw = _pick(payload, ["voyage_id", "航次ID"])
        payload_sea = _text(_pick(payload, ["sea_area", "海域", "所属海域"]))
        station = _text(
            _pick(payload, ["station", "station_name", "站点", "站点名称", "选定站点", "调查站点"])
        )
        station_no = _text(_pick(payload, ["station_no", "站点编号", "站号"]))

        voyage = None
        if voyage_id_raw is not None:
            voyage = next(
                (
                    row for row in store.rows("research_voyage")
                    if int(row.get("id", 0)) == _to_int(voyage_id_raw, -1)
                ),
                None,
            )
        if voyage is None and voyage_no:
            voyage = next(
                (row for row in store.rows("research_voyage")
                 if row.get("航次编号") == voyage_no),
                None,
            )
        if voyage is not None:
            voyage_no = voyage_no or _text(voyage.get("航次编号"))
            voyage_sea = _text(voyage.get("调查海域"))
            if payload_sea and voyage_sea and payload_sea != voyage_sea:
                return {}, (
                    f"航次 {voyage_no} 的调查海域为{voyage_sea}，"
                    f"与所选海域{payload_sea}不一致，一份账只能归属该航次"
                )
            if voyage_sea:
                payload_sea = voyage_sea
        else:
            voyage_id_raw = voyage_id_raw if voyage_id_raw is not None else None

        if not voyage_no:
            return {}, "请指定航次编号（voyage_no），一份账必须归属某次航次"
        if not station:
            return {}, "请指定选定站点（station）"
        if not payload_sea:
            return {}, "无法确定海域：航次不存在时须提供 sea_area"

        station_row = next(
            (
                row for row in store.rows("station_register")
                if (station_no and row.get("站点编号") == station_no)
                or row.get("站点名称") == station
            ),
            None,
        )
        if station_row is not None:
            station_no = station_no or _text(station_row.get("站点编号"))
            station_sea = _text(station_row.get("所属海域"))
            if station_sea and station_sea != payload_sea:
                return {}, (
                    f"站点 {station} 属于{station_sea}，与航次海域{payload_sea}不一致，"
                    f"不能作为本账选定站点"
                )

        file_key = _text(
            _pick(payload, ["file_key", "file_id", "sha256", "原件标识", "原件编号"])
        )
        file_name = _text(_pick(payload, ["file_name", "文件名", "原件名称"]))
        raw_rows = _pick(payload, ["rows", "records", "数据行", "明细"], [])
        if not file_key:
            canonical = json.dumps(
                {
                    "voyage_no": voyage_no,
                    "station": station,
                    "station_no": station_no,
                    "rows": raw_rows,
                },
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            )
            file_key = "auto:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32]

        return {
            "voyage_no": voyage_no,
            "voyage_id": voyage.get("id") if voyage is not None else voyage_id_raw,
            "sea_area": payload_sea,
            "station": station,
            "station_no": station_no,
            "station_key": station_no or station,
            "file_key": file_key,
            "file_name": file_name,
        }, ""

    def _normalise_row(
        self, raw: dict[str, Any], index: int, ledger: dict[str, Any]
    ) -> dict[str, Any]:
        row_no = _to_int(_pick(raw, ["row_no", "行号", "line_no", "line"], index), index)
        sample_no = _text(
            _pick(raw, ["sample_no", "样本编号", "样本号", "sample_id"])
        )
        row: dict[str, Any] = {
            "row_no": row_no,
            "file_key": ledger["file_key"],
            "file_name": ledger.get("file_name", ""),
            "sample_no": sample_no,
            "station_no": _text(_pick(raw, ["station_no", "站点编号", "站号"])),
            "station_name": _text(
                _pick(raw, ["station_name", "站点名称", "调查站点", "站点"])
            ),
            "sea_area": _text(_pick(raw, ["sea_area", "海域", "所属海域"])),
            "voyage_no": _text(_pick(raw, ["voyage_no", "航次编号"])),
            "taxon": _text(_pick(raw, ["taxon", "物种", "物种名称", "优势物种"])),
            "abundance_raw": _text(
                _pick(raw, ["abundance", "丰度", "个体密度", "abundance_raw"])
            ),
            "unit": _text(_pick(raw, ["unit", "单位"])),
            "revision": 0,
            "accepted_at": None,
            "accepted_sample_id": None,
        }
        row["sample_identity"] = self._sample_identity(ledger, row)
        self._evaluate_row(row, ledger)
        return row

    def _sample_identity(self, ledger: dict[str, Any], row: dict[str, Any]) -> str:
        station = ledger.get("station_no") or ledger.get("station") or ""
        sample = row.get("sample_no") or ""
        return f"{ledger.get('voyage_no', '')}|{station}|{sample}"

    def _evaluate_row(self, row: dict[str, Any], ledger: dict[str, Any]) -> None:
        """按采样身份与行级进入资格重新判定一行。"""
        row["accepted"] = False
        row["zero_measured"] = False
        row["abundance"] = None
        row["unit_canonical"] = None

        # 1) 站点/海域归属：其他海域的同名站号直接退回，不能进入本批。
        row_station_no = row.get("station_no", "")
        if row_station_no and ledger.get("station_no") and row_station_no != ledger["station_no"]:
            self._set_status(
                row, REJECTED,
                f"站号 {row_station_no} 不是本账选定站点 {ledger['station_no']}，不能进入本批",
            )
            return
        row_sea = row.get("sea_area", "")
        if row_sea and row_sea != ledger["sea_area"]:
            self._set_status(
                row, REJECTED,
                f"站号 {row_station_no or ledger.get('station_no') or '未填'} 属于{row_sea}，"
                f"与本账海域{ledger['sea_area']}不符，其他海域同名站号不能进入本批",
            )
            return
        row_voyage = row.get("voyage_no", "")
        if row_voyage and row_voyage != ledger["voyage_no"]:
            self._set_status(
                row, REJECTED,
                f"该行属于航次 {row_voyage}，不是本账航次 {ledger['voyage_no']}，不能进入本批",
            )
            return
        row_station_name = row.get("station_name", "")
        if (
            row_station_name and not row_station_no
            and ledger.get("station") and row_station_name != ledger["station"]
        ):
            self._set_status(
                row, REJECTED,
                f"该行站点 {row_station_name} 不是本账选定站点 {ledger['station']}，不能进入本批",
            )
            return

        # 2) 采样身份：没有样本编号无法追到原文件样本，留待修正。
        if not row.get("sample_no"):
            self._set_status(
                row, PENDING, "缺少样本编号，无法追溯原文件行，待补填样本编号"
            )
            return

        # 3) 丰度：空白不充作零；实测零原样保留。
        abundance, abundance_state, abundance_issue = _parse_abundance(
            row.get("abundance_raw")
        )
        if abundance_state == "blank":
            self._set_status(row, PENDING, "丰度空白，不能按零处理，待补测或补填")
            return
        if abundance_state == "invalid":
            self._set_status(row, PENDING, f"{abundance_issue}，待修正")
            return

        # 4) 单位：缺失或无法识别都不能进入复核。
        unit_raw = row.get("unit", "")
        if not unit_raw:
            self._set_status(row, PENDING, "缺少丰度单位，待补填单位")
            return
        canonical = _normalise_unit(unit_raw)
        if canonical is None:
            self._set_status(
                row, PENDING, f"单位「{unit_raw}」无法识别，待修正为可识别单位"
            )
            return

        row["admission"] = ACCEPTED
        row["admission_code"] = STATUS_CODE[ACCEPTED]
        row["issue"] = ""
        row["accepted"] = True
        row["abundance"] = abundance
        row["unit_canonical"] = canonical
        row["zero_measured"] = abundance == 0

    @staticmethod
    def _set_status(row: dict[str, Any], status: str, issue: str) -> None:
        row["admission"] = status
        row["admission_code"] = STATUS_CODE[status]
        row["issue"] = issue

    # ------------------------------------------------------------------
    # 视图
    # ------------------------------------------------------------------
    def _find_ledger(self, scope: dict[str, Any]) -> dict[str, Any] | None:
        return next(
            (
                ledger for ledger in self._ledgers
                if ledger["file_key"] == scope["file_key"]
                and ledger["voyage_no"] == scope["voyage_no"]
                and ledger["station_key"] == scope["station_key"]
            ),
            None,
        )

    def _find_ledger_by_id(self, ledger_id: int) -> dict[str, Any] | None:
        return next(
            (ledger for ledger in self._ledgers if ledger["id"] == ledger_id), None
        )

    def _find_ledger_by_file(self, file_key: str) -> dict[str, Any] | None:
        return next(
            (ledger for ledger in self._ledgers if ledger["file_key"] == file_key), None
        )

    def _ledger_summary(self, ledger: dict[str, Any]) -> dict[str, Any]:
        rows = ledger["rows"]
        accepted = [row for row in rows if row["admission"] == ACCEPTED]
        return {
            "row_count": len(rows),
            "accepted": len(accepted),
            "pending_correction": sum(1 for row in rows if row["admission"] == PENDING),
            "rejected": sum(1 for row in rows if row["admission"] == REJECTED),
            "zero_abundance": sum(1 for row in rows if row.get("zero_measured")),
            "richness": len({row["taxon"] for row in accepted if row.get("taxon")}),
        }

    def _ledger_view(self, ledger: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": ledger["id"],
            "ledger_no": ledger["ledger_no"],
            "voyage_no": ledger["voyage_no"],
            "voyage_id": ledger.get("voyage_id"),
            "sea_area": ledger["sea_area"],
            "station": ledger["station"],
            "station_no": ledger.get("station_no", ""),
            "file_key": ledger["file_key"],
            "file_name": ledger.get("file_name", ""),
            "created_at": ledger["created_at"],
            "updated_at": ledger["updated_at"],
            "summary": self._ledger_summary(ledger),
            "rows": [self._public_row(row, ledger) for row in ledger["rows"]],
            "rechecks": [
                {
                    "id": item["id"],
                    "recheck_no": item["recheck_no"],
                    "status": self._recheck_view(item)["status"],
                    "created_at": item["created_at"],
                }
                for item in self._rechecks
                if item["ledger_id"] == ledger["id"]
            ],
        }

    def _public_row(self, row: dict[str, Any], ledger: dict[str, Any]) -> dict[str, Any]:
        excluded = [
            {
                "recheck_id": item["id"],
                "recheck_no": item["recheck_no"],
                "station": item["station"],
                "message": (
                    f"不能用于复核 {item['recheck_no']}（{item['station']}）："
                    f"{row.get('issue') or '该行未受理'}"
                ),
            }
            for item in self._rechecks
            if item["ledger_id"] == ledger["id"]
            and row["admission"] != ACCEPTED
        ]
        return {
            "row_no": row["row_no"],
            "file_key": row.get("file_key", ""),
            "file_name": row.get("file_name", ""),
            "sample_no": row.get("sample_no", ""),
            "sample_identity": row.get("sample_identity", ""),
            "station_no": row.get("station_no", ""),
            "station_name": row.get("station_name", ""),
            "sea_area": row.get("sea_area", ""),
            "voyage_no": row.get("voyage_no", ""),
            "taxon": row.get("taxon", ""),
            "abundance_raw": row.get("abundance_raw", ""),
            "abundance": row.get("abundance"),
            "unit": row.get("unit", ""),
            "unit_canonical": row.get("unit_canonical"),
            "zero_measured": bool(row.get("zero_measured")),
            "admission": row["admission"],
            "admission_code": row["admission_code"],
            "accepted": row["admission"] == ACCEPTED,
            "accepted_at": row.get("accepted_at"),
            "accepted_sample_id": row.get("accepted_sample_id"),
            "issue": row.get("issue", ""),
            "revision": row.get("revision", 0),
            "excluded_from_rechecks": excluded,
            "cannot_be_used_for_rechecks": [item["message"] for item in excluded],
        }

    def _import_row_view(
        self,
        row: dict[str, Any],
        ledger: dict[str, Any],
        *,
        written: bool,
        already_accepted: bool = False,
    ) -> dict[str, Any]:
        view = self._public_row(row, ledger)
        view.update({
            "written": written,
            "already_accepted": already_accepted,
            "source_row_no": row["row_no"],
            "traceable_to_original_row": bool(
                row.get("row_no") and row.get("sample_no") and row.get("file_key")
            ),
        })
        return view

    def _recheck_view(self, recheck: dict[str, Any]) -> dict[str, Any]:
        ledger = self._find_ledger_by_id(recheck["ledger_id"])
        rows = ledger["rows"] if ledger else []
        # 只有「已受理」且「原文件行号 + 样本编号 + 原件标识」齐全的样本进入复核。
        accepted = [
            row for row in rows
            if row["admission"] == ACCEPTED
            and row.get("row_no")
            and row.get("sample_no")
            and row.get("file_key")
        ]
        pending = [row for row in rows if row["admission"] == PENDING]
        rejected = [row for row in rows if row["admission"] == REJECTED]
        excluded = [row for row in rows if row["admission"] != ACCEPTED]

        used_samples = [
            {
                "row_no": row["row_no"],
                "sample_no": row["sample_no"],
                "sample_identity": row.get("sample_identity", ""),
                "taxon": row.get("taxon", ""),
                "abundance": row.get("abundance"),
                "abundance_raw": row.get("abundance_raw", ""),
                "unit": row.get("unit", ""),
                "unit_canonical": row.get("unit_canonical"),
                "zero_measured": bool(row.get("zero_measured")),
                "file_key": row.get("file_key", ""),
                "accepted_sample_id": row.get("accepted_sample_id"),
                "traceable_to_original_row": True,
            }
            for row in accepted
        ]
        excluded_rows = [
            {
                "row_no": row["row_no"],
                "sample_no": row.get("sample_no", ""),
                "taxon": row.get("taxon", ""),
                "admission": row["admission"],
                "issue": row.get("issue", ""),
                "message": (
                    f"不能用于本次复核 {recheck['recheck_no']}"
                    f"（{recheck['station']}）：{row.get('issue') or '该行未受理'}"
                ),
            }
            for row in excluded
        ]
        can_proceed = bool(accepted)
        if can_proceed and pending:
            message = (
                f"可先用已受理的 {len(accepted)} 行继续本次复核；"
                f"另有 {len(pending)} 行待修正，不能用于复核 {recheck['recheck_no']}，"
                f"须补填单位并完成核验后才会计入"
            )
            decision = "use_accepted_rows"
        elif can_proceed:
            message = f"有效样本均已受理，可直接用 {len(accepted)} 行完成本次复核"
            decision = "use_accepted_rows"
        elif pending:
            message = (
                f"须先等本批 {len(pending)} 行补填单位并完成核验后才能复核；"
                f"当前没有可用于复核 {recheck['recheck_no']} 的已受理样本"
            )
            decision = "wait_for_correction"
        else:
            message = f"导入账中没有可用于复核 {recheck['recheck_no']} 的已受理样本"
            decision = "wait_for_correction"

        return {
            "id": recheck["id"],
            "recheck_no": recheck["recheck_no"],
            "ledger_id": recheck["ledger_id"],
            "ledger_no": recheck["ledger_no"],
            "voyage_no": recheck["voyage_no"],
            "station": recheck["station"],
            "station_no": recheck.get("station_no", ""),
            "sea_area": recheck["sea_area"],
            "assessor": recheck.get("assessor", ""),
            "assessment_id": recheck.get("assessment_id"),
            "created_at": recheck["created_at"],
            "computed_at": _now(),
            "status": "可继续" if can_proceed else "须等待",
            "decision": decision,
            "can_proceed": can_proceed,
            "wait_required": not can_proceed,
            "uses_accepted_only": True,
            "accepted_sample_count": len(accepted),
            "pending_correction_count": len(pending),
            "rejected_count": len(rejected),
            "excluded_count": len(excluded),
            "richness": len({row["taxon"] for row in accepted if row.get("taxon")}),
            "species": sorted({row["taxon"] for row in accepted if row.get("taxon")}),
            "used_samples": used_samples,
            "excluded_rows": excluded_rows,
            "pending_corrections": [
                {
                    "row_no": row["row_no"],
                    "sample_no": row.get("sample_no", ""),
                    "taxon": row.get("taxon", ""),
                    "unit": row.get("unit", ""),
                    "abundance_raw": row.get("abundance_raw", ""),
                    "issue": row.get("issue", ""),
                }
                for row in pending
            ],
            "message": message,
        }


abundance_service = AbundanceImportService()
