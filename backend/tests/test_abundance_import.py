"""物种丰度导入账的集成测试。

覆盖：整份航次丰度表导入、行级受理、重复导入幂等、按原文件行回查、
补填单位沿用样本编号、同步复核取数、站号/海域归属隔离。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.services.abundance_import import abundance_service

client = TestClient(app)


@pytest.fixture(autouse=True)
def _clean_service():
    abundance_service.reset()
    yield
    abundance_service.reset()


def _huanghai_rows() -> list[dict[str, object]]:
    # 前三行正常，第四行缺单位；第二行是实测零丰度。
    return [
        {"行号": 1, "样本编号": "HH-001", "站号": "BH-001", "海域": "黄海",
         "物种": "圆筛藻", "丰度": "1250", "单位": "cells/L"},
        {"行号": 2, "样本编号": "HH-002", "站号": "BH-001", "海域": "黄海",
         "物种": "骨条藻", "丰度": "0", "单位": "cells/L"},
        {"行号": 3, "样本编号": "HH-003", "站号": "BH-001", "海域": "黄海",
         "物种": "夜光藻", "丰度": "", "单位": "cells/L"},
        {"行号": 4, "样本编号": "HH-004", "站号": "BH-001", "海域": "黄海",
         "物种": "中华哲水蚤", "丰度": "350", "单位": ""},
    ]


def _payload(rows=None, **overrides) -> dict[str, object]:
    payload = {
        "voyage_no": "VOY-2026001",
        "station": "黄海监测站",
        "file_name": "黄海夏季丰度表.xlsx",
        "file_key": "sha256-huanghai-summer",
        "rows": rows if rows is not None else _huanghai_rows(),
    }
    payload.update(overrides)
    return payload


def _import(rows=None, **overrides) -> dict:
    response = client.post("/api/abundance-import/batches", json=_payload(rows, **overrides))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is True, body["message"]
    return body["entry"]


class TestBatchImport:
    def test_first_four_rows_partial_failure(self):
        """前三行可读；第二行实测零保留，第三行空白不充零，第四行缺单位退回。"""
        entry = _import()
        rows = {row["row_no"]: row for row in entry["rows"]}

        assert rows[1]["admission"] == "已受理"
        assert rows[2]["admission"] == "已受理" and rows[2]["zero_measured"] is True
        assert rows[3]["admission"] == "待修正"
        assert "空白" in rows[3]["issue"] and "零" in rows[3]["issue"]
        assert rows[4]["admission"] == "待修正"
        assert "单位" in rows[4]["issue"]

        summary = entry["summary"]
        assert summary["accepted"] == 2
        assert summary["pending_correction"] == 2
        assert summary["zero_abundance"] == 1
        # 空白丰度没有被当成 0，也没有进入受理样本。
        assert rows[3]["abundance"] is None
        assert rows[3]["written"] is False

    def test_ledger_belongs_to_one_voyage_and_station(self):
        entry = _import()
        ledger = entry["ledger"]
        assert ledger["voyage_no"] == "VOY-2026001"
        assert ledger["station"] == "黄海监测站"
        assert ledger["station_no"] == "BH-001"
        assert ledger["sea_area"] == "黄海"

    def test_other_sea_same_station_number_cannot_enter(self):
        rows = _huanghai_rows() + [{
            "行号": 5, "样本编号": "DH-001", "站号": "BH-001", "海域": "东海",
            "物种": "骨条藻", "丰度": "90", "单位": "cells/L",
        }]
        entry = _import(rows=rows)
        row5 = next(row for row in entry["rows"] if row["row_no"] == 5)
        assert row5["admission"] == "已退回"
        assert row5["accepted"] is False
        assert "东海" in row5["issue"]

    def test_unrecognised_unit_stays_pending(self):
        rows = [{
            "行号": 1, "样本编号": "HH-009", "站号": "BH-001", "海域": "黄海",
            "物种": "圆筛藻", "丰度": "1200", "单位": "托/网",
        }]
        entry = _import(rows=rows)
        assert entry["rows"][0]["admission"] == "待修正"
        assert "无法识别" in entry["rows"][0]["issue"]


class TestReuploadIdempotency:
    def test_reupload_only_writes_newly_accepted_rows(self):
        first = _import()
        second = _import()

        assert first["ledger"]["id"] == second["ledger"]["id"]
        assert second["reused"] is True
        summary = second["summary"]
        assert summary["newly_accepted"] == 0
        assert summary["already_accepted"] == 2
        assert summary["row_count"] == 4

        rows = {row["row_no"]: row for row in second["rows"]}
        assert rows[1]["already_accepted"] is True
        assert rows[1]["written"] is False
        assert rows[2]["written"] is False

    def test_reupload_writes_only_still_pending_valid_samples(self):
        _import()
        # 第二份原件只在第四行补上了单位，其他行原样。
        rows = _huanghai_rows()
        rows[3]["单位"] = "cells/L"
        second = _import(rows=rows)
        assert second["summary"]["newly_accepted"] == 1
        assert second["summary"]["already_accepted"] == 2
        row4 = next(row for row in second["rows"] if row["row_no"] == 4)
        assert row4["admission"] == "已受理" and row4["written"] is True

    def test_lookup_by_source_row_after_lost_response(self):
        """首次上传丢了响应，重发后用原文件行查已受理结果。"""
        entry = _import()
        ledger = entry["ledger"]
        response = client.get(
            "/api/abundance-import/lookup",
            params={"file_key": ledger["file_key"], "row_no": 1},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["row"]["sample_no"] == "HH-001"
        assert body["row"]["admission"] == "已受理"
        assert body["row"]["accepted_sample_id"] == f"{ledger['ledger_no']}-R1"

    def test_lookup_by_file_name_and_voyage(self):
        _import()
        response = client.get(
            "/api/abundance-import/lookup",
            params={"file_name": "黄海夏季丰度表.xlsx", "voyage_no": "VOY-2026001", "row_no": 2},
        )
        body = response.json()
        assert body["ok"] is True
        assert body["row"]["zero_measured"] is True


class TestCorrection:
    def test_fill_unit_keeps_original_sample_no(self):
        entry = _import()
        ledger = entry["ledger"]
        response = client.post(
            f"/api/abundance-import/ledgers/{ledger['id']}/rows/4/corrections",
            json={"unit": "cells/L"},
        )
        assert response.status_code == 200
        body = response.json()
        assert body["ok"] is True
        assert body["entry"]["sample_no_preserved"] is True
        row = body["entry"]["row"]
        assert row["sample_no"] == "HH-004"
        assert row["admission"] == "已受理"
        assert row["unit_canonical"] == "cells/L"

    def test_fill_unit_rejects_changed_sample_no(self):
        ledger = _import()["ledger"]
        body = client.post(
            f"/api/abundance-import/ledgers/{ledger['id']}/rows/4/corrections",
            json={"unit": "cells/L", "sample_no": "HH-999"},
        ).json()
        assert body["ok"] is False
        assert "沿用原有样本编号" in body["message"]

    def test_retry_acceptance_after_correction(self):
        ledger = _import()["ledger"]
        client.post(
            f"/api/abundance-import/ledgers/{ledger['id']}/rows/4/corrections",
            json={"unit": "cells/L"},
        )
        body = client.post(
            f"/api/abundance-import/ledgers/{ledger['id']}/retry-acceptance"
        ).json()
        assert body["ok"] is True
        assert body["entry"]["summary"]["accepted"] == 3
        assert body["entry"]["summary"]["pending_correction"] == 1


class TestRecheck:
    def test_recheck_can_continue_with_accepted_rows(self):
        entry = _import()
        ledger = entry["ledger"]
        body = client.post(
            f"/api/abundance-import/ledgers/{ledger['id']}/rechecks",
            json={"assessor": "李评估", "station": "黄海监测站"},
        ).json()
        assert body["ok"] is True
        recheck = body["entry"]["recheck"]
        assert recheck["can_proceed"] is True
        assert recheck["wait_required"] is False
        assert recheck["accepted_sample_count"] == 2
        assert recheck["richness"] == 2
        assert recheck["pending_correction_count"] == 2

        used_rows = {sample["row_no"] for sample in recheck["used_samples"]}
        assert used_rows == {1, 2}
        # 实测零丰度照常进入复核。
        assert any(sample["zero_measured"] for sample in recheck["used_samples"])
        # 待修正行明确说明不能用于哪次复核。
        for excluded in recheck["excluded_rows"]:
            assert recheck["recheck_no"] in excluded["message"]
            assert excluded["row_no"] in (3, 4)

    def test_recheck_after_correction_uses_accepted_rows(self):
        ledger = _import()["ledger"]
        client.post(
            f"/api/abundance-import/ledgers/{ledger['id']}/rows/4/corrections",
            json={"unit": "cells/L"},
        )
        client.post(f"/api/abundance-import/ledgers/{ledger['id']}/retry-acceptance")
        recheck = client.post(
            f"/api/abundance-import/ledgers/{ledger['id']}/rechecks",
            json={"assessor": "李评估"},
        ).json()["entry"]["recheck"]
        assert recheck["accepted_sample_count"] == 3
        assert recheck["richness"] == 3
        assert {sample["row_no"] for sample in recheck["used_samples"]} == {1, 2, 4}
        assert recheck["pending_correction_count"] == 1
        assert recheck["excluded_rows"][0]["row_no"] == 3

    def test_recheck_rejects_other_station(self):
        ledger = _import()["ledger"]
        body = client.post(
            f"/api/abundance-import/ledgers/{ledger['id']}/rechecks",
            json={"station": "东海监测站"},
        ).json()
        assert body["ok"] is False
        assert "选定站点" in body["message"]

    def test_recheck_ignores_unaccepted_rows_even_if_numeric(self):
        """同一次复核只算明确受理且可追到原文件行的样本。"""
        ledger = _import()["ledger"]
        recheck = client.post(
            f"/api/abundance-import/ledgers/{ledger['id']}/rechecks", json={}
        ).json()["entry"]["recheck"]
        accepted_ids = {
            row["row_no"] for row in ledger["rows"] if row["admission"] == "已受理"
        }
        used_ids = {sample["row_no"] for sample in recheck["used_samples"]}
        assert used_ids == accepted_ids
        assert all(sample["traceable_to_original_row"] for sample in recheck["used_samples"])


class TestWorkbenchEndpoint:
    def test_biodiversity_workbench_lists_ledgers(self):
        _import()
        body = client.get(
            "/api/abundance-import/biodiversity-workbench",
            params={"station": "黄海监测站"},
        ).json()
        assert body["ledger_count"] == 1
        ledger = body["ledgers"][0]
        assert ledger["voyage_no"] == "VOY-2026001"
        assert ledger["summary"]["accepted"] == 2
