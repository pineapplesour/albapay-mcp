"""실제 Streamable HTTP 서버를 띄우고 MCP 클라이언트로 7개 도구를 모두 부른다."""
import asyncio
import json
import os
import socket
import subprocess
import sys
import time

import httpx
import pytest
from fastmcp import Client

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


@pytest.fixture(scope="module")
def url():
    ext = os.environ.get("ALBAPAY_URL")
    if ext:
        yield ext
        return
    port = free_port()
    p = subprocess.Popen([sys.executable, "-m", "albapay.server"], cwd=HERE, env={**os.environ, "PORT": str(port), "HOST": "127.0.0.1"},
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(100):
        try:
            if httpx.get(f"http://127.0.0.1:{port}/healthz").status_code == 200:
                break
        except Exception:
            time.sleep(0.1)
    yield f"http://127.0.0.1:{port}/mcp"
    p.terminate(); p.wait(5)


SHIFTS = [dict(date=f"2026-11-{d:02d}", start="18:00", end="23:00", break_minutes=30) for d in (2, 3, 4, 5, 9, 10, 11, 12, 16, 17, 18, 19, 23, 24, 25, 26)]

CALLS = {
    "check_shifts": {"shifts": SHIFTS},
    "calculate_pay": {"shifts": SHIFTS, "hourly_wage": 10320, "workplace_size": "5plus", "already_paid": 825600, "period_end": "2026-11-30"},
    "check_weekly_allowance": {"weekly_hours": 18, "hourly_wage": 10320},
    "check_minimum_wage": {"year": 2026, "monthly_pay": 2100000, "contract_weekly_hours": 40},
    "compare_deductions": {"gross_monthly_pay": 974208, "year": 2026, "month": 11, "monthly_hours": 78},
    "write_pay_message": {"shifts": SHIFTS, "hourly_wage": 10320, "workplace_size": "5plus", "already_paid": 825600, "period_end": "2026-11-30"},
    "get_pay_rules": {"year": 2026},
}


def run(coro):
    return asyncio.run(coro)


def test_tools_listed(url):
    async def go():
        async with Client(url) as c:
            return await c.list_tools()
    tools = run(go())
    names = {t.name for t in tools}
    assert names == set(CALLS)
    for t in tools:
        assert len(t.description) > 60 and "kakao" not in t.name.lower()


@pytest.mark.parametrize("name", list(CALLS))
def test_each_tool(url, name):
    async def go():
        async with Client(url) as c:
            return await c.call_tool(name, CALLS[name])
    r = run(go())
    text = r.content[0].text
    assert len(text) < 24000, f"{name} 응답 {len(text)}자"
    data = json.loads(text)
    assert data
    if name == "calculate_pay":
        assert data["gross_pay"] == 974208 and data["paid_check"]["likely_missing"] == ["주휴수당"]
    if name == "write_pay_message":
        assert "148,608원" in data["text"]


def test_tool_error_is_korean(url):
    async def go():
        async with Client(url) as c:
            return await c.call_tool("calculate_pay", {"shifts": [{"date": "2026-12-01", "start": "25:00", "end": "12:00"}],
                                                       "hourly_wage": 10320, "workplace_size": "under5"}, raise_on_error=False)
    r = run(go())
    assert r.is_error and "시각" in r.content[0].text


def test_large_month_under_limit(url):
    big = [dict(date=f"2026-12-{d:02d}", start="09:00", end="22:00", break_minutes=60) for d in range(1, 32)]
    async def go():
        async with Client(url) as c:
            return await c.call_tool("calculate_pay", {"shifts": big, "hourly_wage": 10320, "workplace_size": "5plus"})
    r = run(go())
    assert len(r.content[0].text) < 24000


def test_200_shifts_under_limit(url):
    sh = [dict(date=f"2026-{m:02d}-{d:02d}", start="09:00", end="18:00", break_minutes=60) for m in range(1, 9) for d in range(1, 26)][:200]
    async def go():
        async with Client(url) as c:
            a = await c.call_tool("check_shifts", {"shifts": sh})
            b = await c.call_tool("calculate_pay", {"shifts": sh, "hourly_wage": 10320, "workplace_size": "5plus"})
            return a, b
    a, b = run(go())
    assert len(a.content[0].text) < 24000 and len(b.content[0].text) < 24000


def test_message_matches_calculation(url):
    args = {"shifts": SHIFTS, "hourly_wage": 10320, "workplace_size": "5plus", "contract_daily_hours": 4,
            "final_settlement": True, "period_end": "2026-11-26", "already_paid": 800000}
    async def go():
        async with Client(url) as c:
            a = await c.call_tool("calculate_pay", args)
            b = await c.call_tool("write_pay_message", args)
            return json.loads(a.content[0].text), json.loads(b.content[0].text)
    a, b = run(go())
    assert a["gross_pay"] == b["gross_pay"]


def test_labor_day_via_http(url):
    async def go():
        async with Client(url) as c:
            r = await c.call_tool("calculate_pay", {"shifts": [{"date": "2026-05-01", "start": "09:00", "end": "18:00", "break_minutes": 60}],
                                                    "hourly_wage": 10500, "workplace_size": "5plus", "contract_daily_hours": 8,
                                                    "holidays": [{"date": "2026-05-01", "kind": "labor_day"}]})
            return json.loads(r.content[0].text)
    assert run(go())["gross_pay"] == 210000


def test_size_error_korean_via_http(url):
    async def go():
        async with Client(url) as c:
            return await c.call_tool("calculate_pay", {"shifts": [{"date": "2026-11-09", "start": "09:00", "end": "13:00"}],
                                                       "hourly_wage": 10320, "workplace_size": "다섯명"}, raise_on_error=False)
    r = run(go())
    assert r.is_error and "workplace_size" in r.content[0].text and "under5" in r.content[0].text and "Input should" not in r.content[0].text


def test_validation_error_korean_and_overpaid_via_http(url):
    async def go():
        async with Client(url) as c:
            bad = await c.call_tool("calculate_pay", {"shifts": [{"date": "2026-11-02", "start": "09:00", "end": "13:00"}],
                                                      "hourly_wage": "만원", "workplace_size": "5plus"}, raise_on_error=False)
            over = await c.call_tool("write_pay_message", {"shifts": [{"date": "2026-11-02", "start": "09:00", "end": "13:00", "break_minutes": 30}],
                                                           "hourly_wage": 10500, "workplace_size": "5plus", "already_paid": 40000}, raise_on_error=False)
            return bad, over
    bad, over = run(go())
    assert bad.is_error and "시급" in bad.content[0].text and "Input should" not in bad.content[0].text
    assert not over.is_error and "많습니다" in json.loads(over.content[0].text)["text"]
