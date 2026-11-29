"""物种丰度导入账端到端验收：黄海三行正常 + 第四行缺单位，重发、复核、补填、重试。"""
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


ROWS = [
    {"行号": 1, "样本编号": "HH-001", "站号": "BH-001", "海域": "黄海",
     "物种": "圆筛藻", "丰度": "1250", "单位": "cells/L"},
    {"行号": 2, "样本编号": "HH-002", "站号": "BH-001", "海域": "黄海",
     "物种": "骨条藻", "丰度": "0", "单位": "cells/L"},
    {"行号": 3, "样本编号": "HH-003", "站号": "BH-001", "海域": "黄海",
     "物种": "夜光藻", "丰度": "860", "单位": "cells/L"},
    {"行号": 4, "样本编号": "HH-004", "站号": "BH-001", "海域": "黄海",
     "物种": "中华哲水蚤", "丰度": "350", "单位": ""},
]
PAYLOAD = {
    "voyage_no": "VOY-2026001",
    "station": "黄海监测站",
    "file_name": "黄海夏季浮游生物丰度表.xlsx",
    "file_key": "sha256-huanghai-summer",
    "rows": ROWS,
}


def test_huanghai_import_recheck_correction_flow():
    first = client.post("/api/abundance-import/batches", json=PAYLOAD).json()
    assert first["ok"] is True
    entry = first["entry"]
    ledger_id = entry["ledger"]["id"]
    assert entry["summary"]["accepted"] == 3
    assert entry["summary"]["pending_correction"] == 1
    assert entry["summary"]["zero_abundance"] == 1

    # 重复上传原件：只回放已受理行，不重复写入。
    second = client.post("/api/abundance-import/batches", json=PAYLOAD).json()
    assert second["ok"] is True and second["entry"]["reused"] is True
    assert second["entry"]["summary"]["newly_accepted"] == 0
    assert second["entry"]["summary"]["already_accepted"] == 3
    assert all(
        row["written"] is False
        for row in second["entry"]["rows"] if row["row_no"] <= 3
    )

    # 评估工作台发起该站复核：可先用已受理行继续。
    recheck = client.post(
        f"/api/abundance-import/ledgers/{ledger_id}/rechecks",
        json={"assessor": "李评估", "station": "黄海监测站"},
    ).json()["entry"]["recheck"]
    assert recheck["can_proceed"] is True
    assert recheck["accepted_sample_count"] == 3
    assert recheck["richness"] == 3
    assert recheck["used_samples"][1]["zero_measured"] is True
    assert recheck["pending_correction_count"] == 1
    assert "不能用于本次复核" in recheck["excluded_rows"][0]["message"]

    # 补上错误行单位（沿用样本编号）并重试受理。
    corrected = client.post(
        f"/api/abundance-import/ledgers/{ledger_id}/rows/4/corrections",
        json={"unit": "cells/L", "sample_no": "HH-004"},
    ).json()
    assert corrected["ok"] is True
    assert corrected["entry"]["row"]["sample_no"] == "HH-004"

    retried = client.post(
        f"/api/abundance-import/ledgers/{ledger_id}/retry-acceptance"
    ).json()
    assert retried["ok"] is True
    assert retried["entry"]["summary"]["accepted"] == 4
    assert retried["entry"]["summary"]["pending_correction"] == 0

    final = client.get(
        f"/api/abundance-import/ledgers/{ledger_id}/rechecks"
    ).json()["items"][0]
    assert final["accepted_sample_count"] == 4
    assert final["richness"] == 4
    assert {sample["row_no"] for sample in final["used_samples"]} == {1, 2, 3, 4}
    assert final["excluded_rows"] == []
