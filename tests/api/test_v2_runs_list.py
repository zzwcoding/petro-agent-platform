"""V2-73 会话历史读口钉测——GET /api/v2/chat/runs?limit=N（最近任务面）。

被测件（V2-73 新增，只读零写面）：

- **列表行集与行投影的本层装配形状（RT-W5-02）**：run 号集＝本进程 SSE 帧桥注册表
  （`RunStreamRegistry.run_ids`），行投影＝persistence 读口 `RunStore.run`（既有读口
  组合——不改 persistence、不自造 SQL；跨进程历史面缺口随本票登记）；
- GET /api/v2/chat/runs → [{run_id,question,status,answer,followup_of,created_at,updated_at}]
  （RunListItem 合同形——answer 全文随行，时间为 ISO 字符串）；
- limit 夹取 1..100 静默（越界不 400——只读面宽容）；offset 翻页（V2-81：降序行集上
  跳过的行数，缺省 0、负数按 0、越界＝空页，三形皆静默不 400）。

接口级测试（modules.md api 卡 Seam 行——FastAPI TestClient，不起真实端口）；
runtime 装配照抄 tests/api/test_v2_asks.py（内存簿记表＋台账投影端口＋剧本 completer＋
假引擎——runtimev2 真链）；时间用 infra.clock.set_clock 冻结缝（B14——两问定序，
免依赖真实时钟微秒差）。
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from datetime import datetime
from typing import Any

import pytest
from fastapi.testclient import TestClient

from appv2.api.wire import FRAME_SESSION
from appv2.infra import clock
from appv2.infra.db import ConnectionManager
from tests.api.test_v2_asks import (
    ACTOR,
    HAPPY_QUESTION,
    _make_client,
    _parse_frames,
    _post_ask,
    _rows_outcome,
    _v2,
)


@pytest.fixture
async def env(tmp_path: Any) -> AsyncIterator[tuple[TestClient, ConnectionManager]]:
    """接口级装配（sqlite 底座＋runtimev2 真链＋真 api 层——两轮剧本可连续驱动两问）。"""
    v2 = _v2()
    note = v2.v2_ledger_note(v2.v2_ledger_dump(), "日产油量")
    script = {
        "understand": [v2.V2_UNDERSTAND],
        "decision": [
            v2.v2_decompose(
                subtask_id="s1",
                question="2025-09-01 到 09-03 各井日产油量",
                ledger_notes=note,
                chain="data",
            ),
            v2.v2_matches(
                v2.v2_data_match(
                    subtask_id="s1", slot="日产油量", start="2025-09-01", end="2025-09-03"
                )
            ),
        ] * 2,
        "answer": ["答案：N-01 井 2025-09-01 日产油量 21.16 吨 [1]。"],
    }
    async for pair in _make_client(
        tmp_path,
        engine=v2.V2QueueEngine([_rows_outcome(), _rows_outcome()]),
        script=script,
    ):
        yield pair


# ---------- 空库：零 run → [] ----------


def test_empty_store_returns_empty_list(env: Any) -> None:
    """空库 GET /api/v2/chat/runs → 200 且恰好 []（只读面零 run 合法空态）。"""
    client, _db = env
    resp = client.get("/api/v2/chat/runs", headers=ACTOR)
    assert resp.status_code == 200
    assert resp.json() == []


# ---------- 一问收口：列表含该 run（合同形逐字段） ----------


def test_list_contains_completed_run(env: Any) -> None:
    """跑一问到完成 → 列表恰含该 run：七键合同形、question 逐字、status=completed、
    answer 非空、created_at/updated_at 为 ISO 字符串（fromisoformat 可解析）。"""
    client, _db = env
    frames = _post_ask(client)
    run_id = frames[0][1]["run_id"]
    assert frames[0][0] == FRAME_SESSION and run_id.startswith("run-")

    resp = client.get("/api/v2/chat/runs", headers=ACTOR)
    assert resp.status_code == 200
    items = resp.json()
    assert len(items) == 1
    item = items[0]
    assert set(item) == {
        "run_id", "question", "status", "answer", "followup_of", "created_at", "updated_at",
        "supplements",
    }  # RunListItem 合同形（接口定义节——V2-74 加 followup_of 追问链列；EB3 D1 加增补面列）
    assert item["run_id"] == run_id
    assert item["question"] == HAPPY_QUESTION  # question 逐字
    assert item["status"] == "completed"
    assert item["answer"] and item["answer"].strip()  # answer 非空（全文随行）
    # 增补面随行（EB3 D1）：正文只留模型稿，引用清单走 `supplements`（本 happy path 恰一条）
    assert [entry["block"] for entry in item["supplements"]] == ["citations"]
    assert "引用：" in item["supplements"][0]["text"]
    assert "引用：" not in item["answer"]
    assert item["followup_of"] == ""  # 独立新问＝链根（空串）
    for stamp in (item["created_at"], item["updated_at"]):
        assert isinstance(stamp, str)
        datetime.fromisoformat(stamp)  # ISO 形可解析
        assert len(stamp) >= 19 and stamp[10] == "T"  # YYYY-MM-DDTHH:MM:SS 前缀形


# ---------- limit 行为：截 N 取最新；越界静默夹取不 400 ----------


def test_limit_one_returns_newest_and_large_limit_clamps(env: Any) -> None:
    """两问两 run（时钟冻结定序：08:00 → 09:00）——limit=1 恰 1 条且为最新；
    limit=500 静默夹取（200 不 400）且两条全在；缺省降序（最新在前）。"""
    client, _db = env
    previous = clock.set_clock(lambda: datetime(2026, 10, 12, 8, 0, 0))
    try:
        _post_ask(client, "第一问：9 月上旬日产油量")
        clock.set_clock(lambda: datetime(2026, 10, 12, 9, 0, 0))
        _post_ask(client, "第二问：9 月中旬日产油量")
    finally:
        clock.set_clock(previous)

    everything = client.get("/api/v2/chat/runs", headers=ACTOR)
    assert everything.status_code == 200
    assert [i["question"] for i in everything.json()] == [
        "第二问：9 月中旬日产油量",  # created_at 降序——最新在前
        "第一问：9 月上旬日产油量",
    ]
    assert [i["created_at"] for i in everything.json()] == [
        "2026-10-12T09:00:00", "2026-10-12T08:00:00",
    ]

    one = client.get("/api/v2/chat/runs", params={"limit": 1}, headers=ACTOR)
    assert one.status_code == 200
    body = one.json()
    assert len(body) == 1  # 恰 1 条
    assert body[0]["question"] == "第二问：9 月中旬日产油量"  # 且为最新

    large = client.get("/api/v2/chat/runs", params={"limit": 500}, headers=ACTOR)
    assert large.status_code == 200  # 越界静默夹取——不 400
    assert len(large.json()) == 2  # 夹到上限内全量仍在


# ---------- offset 翻页（V2-81）：逐页取、越界空页、负数按 0，皆静默不 400 ----------


@pytest.fixture
async def env_three(tmp_path: Any) -> AsyncIterator[tuple[TestClient, ConnectionManager]]:
    """三问底座（`env` 剧本只够两问——本用例需三 run 才能覆盖 offset 0/1/2）。
    剧本按轮倍增（决策段每问两发：澄清分解＋工具匹配）；引擎末位驻留
    （`V2QueueEngine`：`len > 1` 出列，否则驻留——故两条出数可驱动三问）。"""
    v2 = _v2()
    note = v2.v2_ledger_note(v2.v2_ledger_dump(), "日产油量")
    script = {
        "understand": [v2.V2_UNDERSTAND],
        "decision": [
            v2.v2_decompose(
                subtask_id="s1",
                question="2025-09-01 到 09-03 各井日产油量",
                ledger_notes=note,
                chain="data",
            ),
            v2.v2_matches(
                v2.v2_data_match(
                    subtask_id="s1", slot="日产油量", start="2025-09-01", end="2025-09-03"
                )
            ),
        ] * 3,
        "answer": ["答案：N-01 井 2025-09-01 日产油量 21.16 吨 [1]。"],
    }
    async for pair in _make_client(
        tmp_path,
        engine=v2.V2QueueEngine([_rows_outcome(), _rows_outcome()]),
        script=script,
    ):
        yield pair


def test_offset_pages_through_rows_and_clamps_silently(env_three: Any) -> None:
    """三问三 run（时钟冻结定序：08:00 → 09:00 → 10:00）——limit=1 配 offset 0/1/2
    逐页取到最新/次新/最旧（降序行集上的跳过语义）；offset=3 越界＝[]；offset=-5
    按 0 处理＝同首页；三形皆 200 不 400（只读面宽容——合同 V2-81 改后行逐字）。"""
    client, _db = env_three
    previous = clock.set_clock(lambda: datetime(2026, 10, 12, 8, 0, 0))
    try:
        _post_ask(client, "第一问：9 月上旬日产油量")
        clock.set_clock(lambda: datetime(2026, 10, 12, 9, 0, 0))
        _post_ask(client, "第二问：9 月中旬日产油量")
        clock.set_clock(lambda: datetime(2026, 10, 12, 10, 0, 0))
        _post_ask(client, "第三问：9 月下旬日产油量")
    finally:
        clock.set_clock(previous)

    def page(offset: int) -> list[dict[str, Any]]:
        resp = client.get(
            "/api/v2/chat/runs", params={"limit": 1, "offset": offset}, headers=ACTOR
        )
        assert resp.status_code == 200  # 只读面宽容——越界/负数静默不 400
        return resp.json()

    assert [p[0]["question"] for p in (page(0), page(1), page(2))] == [
        "第三问：9 月下旬日产油量",  # offset=0＝最新
        "第二问：9 月中旬日产油量",  # offset=1＝次新
        "第一问：9 月上旬日产油量",  # offset=2＝最旧
    ]
    assert page(3) == []  # 越界＝合法空页
    assert page(-5) == page(0)  # 负数按 0 处理＝同首页

    # 缺省形不变（V2-73 契约向后兼容）：不传 offset 即 offset=0
    bare = client.get("/api/v2/chat/runs", params={"limit": 1}, headers=ACTOR)
    assert [i["question"] for i in bare.json()] == ["第三问：9 月下旬日产油量"]


# ---------- 追问链：followup_of 落 run 行并随列表读口带出（V2-74 对话任务面） ----------


def test_followup_run_carries_followup_of(env: Any) -> None:
    """追问 run（question＋followup_run_id）→ 列表项 followup_of＝前轮 run_id；
    前轮（链根）followup_of＝空串——前端按此把两 run 归入同一对话任务。"""
    client, _db = env
    root_frames = _post_ask(client, "链根问：9 月上旬日产油量")
    root_id = root_frames[0][1]["run_id"]

    resp = client.post(
        "/api/v2/chat/asks",
        json={"question": "追问：那中旬呢？", "followup_run_id": root_id},
        headers=ACTOR,
    )
    assert resp.status_code == 200
    follow_frames = _parse_frames(resp.text)
    follow_id = follow_frames[0][1]["run_id"]

    items = client.get("/api/v2/chat/runs", headers=ACTOR).json()
    by_id = {i["run_id"]: i for i in items}
    assert by_id[follow_id]["followup_of"] == root_id  # 追问轮指向链根
    assert by_id[root_id]["followup_of"] == ""  # 链根＝空串
