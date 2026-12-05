"""알바 급여 정산기 - 원격 MCP 서버 (Streamable HTTP, 무상태, 무인증, LLM 호출 없음).

실행: python -m albapay.server   (PORT 환경변수, 기본 8000, 경로 /mcp)
"""
from __future__ import annotations

import os
from typing import Annotated, Literal, Optional

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.exceptions import ValidationError as FastMCPValidationError
from pydantic import BaseModel, Field, ValidationError
from fastmcp.server.middleware import Middleware, MiddlewareContext
from starlette.requests import Request
from starlette.responses import JSONResponse

from . import calc, rules, statement

INSTRUCTIONS = """알바 급여 정산기: 한국 근로기준법·최저임금법 기준으로 시급 알바의 급여(기본급, 주휴수당, 연장·야간·휴일 가산)를 계산하고,
최저임금 미달과 덜 받은 돈을 찾아 주며, 3.3%와 4대보험 공제를 비교하고, 카카오톡에 보낼 정중한 정산 요청 문안을 만든다.
사용 순서 권장:
1) 사용자가 말한 근무 내역(달력, 메모, 문장)을 날짜·시작·종료·휴게(분) JSON 배열로 바꾼다. 자정을 넘긴 근무는 종료 시각을 그대로 쓴다(예: 22:00~02:00).
   정산 기간에 주휴일 근무·공휴일·근로자의날(5/1)이 있으면 calculate_pay 의 holidays 에 날짜와 kind 를 넣는다(일하지 않은 공휴일도).
   원래 근무 요일과 1일 소정근로시간을 알면 scheduled_days, contract_daily_hours 도 넣는다. 연도가 없으면 사용자에게 확인한다.
2) check_shifts 로 기록을 점검(겹침·휴게 부족)하고, 사업장 규모(상시 5명 이상/4명 이하)와 시급을 확인한다. 모르면 사용자에게 묻는다.
3) calculate_pay 로 계산한다. 이미 받은 금액을 알면 already_paid 에 넣으면 차액과 원인(주휴수당 누락 등)을 알려 준다.
4) 필요하면 compare_deductions(실수령액), write_pay_message(카톡 문안)를 이어 부른다.
숫자는 도구 결과를 그대로 전하고, 도구 결과의 warnings 와 disclaimer 를 사용자에게 함께 알려 준다. 계산식은 도구가 준 calc/reason 문장을 인용한다."""


FIELD_KO = {"shifts": "근무 기록(shifts)", "hourly_wage": "시급(hourly_wage)", "workplace_size": "사업장 규모(workplace_size: under5/5plus)",
            "date": "날짜(date, YYYY-MM-DD)", "start": "시작 시각(start, HH:MM)", "end": "종료 시각(end, HH:MM)", "year": "연도(year)",
            "weekly_hours": "주 근로시간(weekly_hours)", "gross_monthly_pay": "세전 월 급여(gross_monthly_pay)", "kind": "휴일 종류(kind)"}
TYPE_KO = {"missing_argument": "빠졌습니다", "missing": "빠졌습니다", "int_parsing": "숫자(정수)로 넣어 주세요", "int_type": "숫자(정수)로 넣어 주세요",
           "float_parsing": "숫자로 넣어 주세요", "float_type": "숫자로 넣어 주세요", "literal_error": "정해진 값 중 하나로 넣어 주세요",
           "bool_parsing": "true/false 로 넣어 주세요", "list_type": "목록으로 넣어 주세요", "string_type": "문자열로 넣어 주세요",
           "unexpected_keyword_argument": "이 도구에 없는 인자입니다"}


class KoreanValidation(Middleware):
    """입력 형식 오류(pydantic)를 한국어 안내로 바꾼다."""

    async def on_call_tool(self, context: MiddlewareContext, call_next):
        try:
            return await call_next(context)
        except (ValidationError, FastMCPValidationError) as e:
            # fastmcp 4 는 pydantic 오류를 fastmcp ValidationError 로 감싸 던진다(원본은 __cause__)
            if not isinstance(e, ValidationError):
                if not isinstance(e.__cause__, ValidationError):
                    raise
                e = e.__cause__
            msgs = []
            for er in e.errors()[:5]:
                loc = [str(x) for x in er.get("loc", ()) if not isinstance(x, int)]
                name = loc[-1] if loc else "입력"
                msgs.append(f"{FIELD_KO.get(name, name)}: {TYPE_KO.get(er.get('type', ''), '형식이 맞지 않습니다')}")
            raise ToolError("입력 형식 오류 - " + "; ".join(msgs) + ". 고친 뒤 다시 호출해 주세요.")

mcp = FastMCP(name="알바 급여 정산기 (albapay)", instructions=INSTRUCTIONS)
mcp.add_middleware(KoreanValidation())


class ShiftIn(BaseModel):
    date: str = Field(description="근무 시작 날짜 YYYY-MM-DD (자정을 넘겨도 시작한 날짜)")
    start: str = Field(description="시작 시각 HH:MM (24시간제)")
    end: str = Field(description="종료 시각 HH:MM. 시작보다 이르거나 같으면 다음날로 본다(예: 22:00~06:00)")
    break_minutes: int = Field(0, description="휴게시간(분). 시각을 모르면 이 값만 넣는다")
    breaks: Optional[list[dict]] = Field(None, description="휴게 시각을 알면 [{\"start\":\"20:00\",\"end\":\"20:30\"}] (이때 break_minutes 무시)")
    is_holiday: bool = Field(False, description="휴일에 일한 근무면 true(종류를 알면 calculate_pay 의 holidays 에 kind 와 함께 넣는 것이 더 정확)")
    note: str = Field("", description="메모(선택, 40자)")


class HolidayIn(BaseModel):
    date: str = Field(description="휴일 날짜 YYYY-MM-DD")
    kind: Literal["weekly", "public", "labor_day"] = Field(description="weekly=주휴일, public=공휴일·대체공휴일·선거일, labor_day=근로자의날(노동절)")


def _hol(h):
    return [x.model_dump() if isinstance(x, BaseModel) else dict(x) for x in (h or [])]


def _shifts(shifts: list[ShiftIn]) -> list[dict]:
    return [s.model_dump() if isinstance(s, BaseModel) else dict(s) for s in shifts]


MAX_CHARS = 20000  # PlayMCP 정책: 응답 24,000자 초과 시 오류


def _fit(out: dict) -> dict:
    import json as _j
    for key in ("shifts", "weeks", "warnings"):
        while len(_j.dumps(out, ensure_ascii=False)) > MAX_CHARS and isinstance(out.get(key), list) and len(out[key]) > 3:
            out[key] = out[key][: max(3, len(out[key]) * 2 // 3)]
            out[f"{key}_truncated"] = True
    return out


def _run(fn, *a, **kw):
    try:
        return _fit(fn(*a, **kw))
    except calc.InputError as e:
        raise ToolError(str(e))
    except ValueError as e:
        raise ToolError(f"입력 값을 확인해 주세요: {e}")


Size = str  # under5 / 5plus (한국어 표기도 받아 calc._size 에서 한국어 오류로 안내)


@mcp.tool(annotations={"title": "근무 기록 점검", "readOnlyHint": True, "idempotentHint": True})
def check_shifts(
    shifts: Annotated[list[ShiftIn], Field(description="근무 기록 목록(최대 200건)")],
    week_starts_on: Annotated[Literal["mon", "sun"], Field(description="주 시작 요일. 기본 월요일(주휴일 일요일)")] = "mon",
) -> dict:
    """근무 기록을 정규화하고 점검한다. 각 근무의 실근로시간(휴게 제외), 야간(22~06시) 시간, 주별 합계와
    주 15시간(주휴수당 기준) 충족 여부, 그리고 겹치는 근무·법정 휴게 부족(4시간 30분, 8시간 1시간) 같은 경고를 돌려준다.
    급여 계산 전에 기록이 맞는지 사용자와 확인할 때 쓴다."""
    return _run(calc.check_shifts, _shifts(shifts), week_starts_on)


@mcp.tool(annotations={"title": "급여 계산(주휴·가산 포함)", "readOnlyHint": True, "idempotentHint": True})
def calculate_pay(
    shifts: Annotated[list[ShiftIn], Field(description="정산할 근무 기록. 월 정산에서 첫 주가 앞 달에 걸치면 앞 달 근무도 넣고 period_start 를 지정")],
    hourly_wage: Annotated[int, Field(description="시급(원)")],
    workplace_size: Annotated[Size, Field(json_schema_extra={"enum": ["under5", "5plus"]}, description="상시 근로자 수: 'under5'(4명 이하) 또는 '5plus'(5명 이상). 5명 이상만 연장·야간·휴일 50% 가산")],
    year: Annotated[Optional[int], Field(description="최저임금 적용 연도(2025~2027). 비우면 첫 근무 날짜의 연도")] = None,
    contract_weekly_hours: Annotated[Optional[float], Field(description="근로계약서의 주 소정근로시간. 알면 주휴 계산에 이 값을 쓰고, 모르면 각 주의 실제 근로시간(최대 40)을 쓴다")] = None,
    contract_daily_hours: Annotated[Optional[float], Field(description="1일 소정근로시간(단시간근로자, 5명 이상 사업장이면 초과분 50% 가산)")] = None,
    absent_dates: Annotated[Optional[list[str]], Field(description="소정근로일인데 결근한 날짜 목록(YYYY-MM-DD). 그 주는 주휴수당 없음. 지각·조퇴는 결근 아님")] = None,
    period_start: Annotated[Optional[str], Field(description="정산 기간 시작일. 이보다 앞 근무는 주휴 판정에만 쓰고 금액에 넣지 않음")] = None,
    period_end: Annotated[Optional[str], Field(description="정산 기간 마지막 날. 이날 뒤에 끝나는 주의 주휴는 다음 정산으로 넘김")] = None,
    final_settlement: Annotated[bool, Field(description="퇴사 정산이면 true. 마지막 주가 기간 안에 끝나지 않으면 그 주 주휴 없음")] = False,
    already_paid: Annotated[Optional[int], Field(description="이미 받은(지급한) 세전 금액. 넣으면 차액과 원인을 알려 줌")] = None,
    week_starts_on: Annotated[Literal["mon", "sun"], Field(description="주 시작 요일. 기본 월요일")] = "mon",
    holiday_dates: Annotated[Optional[list[str]], Field(description="공휴일 날짜 목록(holidays 의 kind='public' 과 같음)")] = None,
    holidays: Annotated[Optional[list[HolidayIn]], Field(description="정산 기간의 휴일 목록. kind: 'weekly'(주휴일), 'public'(공휴일·대체공휴일·선거일), 'labor_day'(근로자의날). 공휴일(5명 이상)·근로자의날(모든 사업장)은 유급휴일 수당을 계산")] = None,
    scheduled_days: Annotated[Optional[list[str]], Field(description="원래 일하는 요일(예: ['mon','tue','wed','thu','fri']). 쉬는 공휴일·근로자의날이 근무 요일이면 유급휴일 수당 계산")] = None,
) -> dict:
    """근로기준법 기준으로 시급 근로자의 세전 급여를 계산한다: 기본급(실근로시간 x 시급), 주휴수당(주 15시간 이상·개근한 주,
    주휴시간 = 주 소정근로시간/40 x 8, 최대 8시간. 계약 시간을 모르고 주마다 시간이 다르면 기간 주 평균으로 판정),
    5명 이상 사업장의 연장(1일 8시간·1주 40시간 초과)·야간(22~06시)·휴일(휴일 날짜 0~24시 근무) 가산.
    공휴일(5명 이상)·근로자의날(모든 사업장)은 일했거나 원래 근무 요일이면 1일 소정근로시간분 유급휴일 수당을 따로 계산한다.
    정산 기간의 2026·2027년 공휴일이 holidays 에 없으면 경고한다. 주 15시간 미만(초단시간)은 유급휴일·휴일 가산이 없다.
    최저임금은 근무일의 연도별로 확인하고, 미달이면 paid_check.total_underpaid 에 차액과 최저임금 부족액을 합산한다. 계약 시간보다 적게 일한 주, 휴일 표시 없는 일요일 근무는 경고한다. 겹친 근무, 시작=종료 근무, 결근일과 근무 기록 충돌은 오류로 돌려준다.
    항목별 금액과 계산식, 주별 주휴 판정 이유, 최저임금 미달 여부와 부족액, already_paid 와의 차액(주휴수당 누락 추정 포함),
    경고와 법 조문을 돌려준다. 같은 입력이면 항상 같은 결과가 나온다."""
    return _run(calc.calculate_pay, _shifts(shifts), hourly_wage, workplace_size, year, contract_weekly_hours,
                contract_daily_hours, absent_dates, period_start, period_end, final_settlement, already_paid, week_starts_on,
                holiday_dates, _hol(holidays), scheduled_days)


@mcp.tool(annotations={"title": "주휴수당 빠른 계산", "readOnlyHint": True, "idempotentHint": True})
def check_weekly_allowance(
    weekly_hours: Annotated[float, Field(description="1주 소정근로시간(시간)")],
    hourly_wage: Annotated[int, Field(description="시급(원)")],
    perfect_attendance: Annotated[bool, Field(description="그 주 소정근로일을 모두 출근했으면 true")] = True,
    year: Annotated[Optional[int], Field(description="최저임금 비교 연도(기본 2026)")] = None,
) -> dict:
    """근무 기록 없이 '주 몇 시간, 시급 얼마'만으로 주휴수당이 생기는지와 금액을 계산한다.
    주 15시간 미만이면 없음, 결근 주는 없음, 15시간 이상이면 min(주 시간, 40)/40 x 8 시간분.
    주휴 포함 주급과 주휴를 포함한 실질 시급도 함께 준다. 채용 공고·근무 조건 비교에 쓴다."""
    return _run(calc.weekly_allowance, weekly_hours, hourly_wage, perfect_attendance, year)


@mcp.tool(annotations={"title": "최저임금 확인", "readOnlyHint": True, "idempotentHint": True})
def check_minimum_wage(
    year: Annotated[int, Field(description="적용 연도(2025, 2026, 2027)")],
    hourly_wage: Annotated[Optional[int], Field(description="시급(원). 시급제면 이것만 넣는다")] = None,
    monthly_pay: Annotated[Optional[int], Field(description="월급(원). 월급제면 contract_weekly_hours 와 함께 넣는다")] = None,
    contract_weekly_hours: Annotated[Optional[float], Field(description="주 소정근로시간. 월급 환산 시간 = (주 시간 + 주휴시간) x 365/7/12")] = None,
) -> dict:
    """시급 또는 월급이 해당 연도 최저임금(2025 10,030원, 2026 10,320원, 2027 10,700원) 이상인지 확인한다.
    월급은 최저임금법 시행령 제5조 방식으로 '월 소정근로시간 + 유급주휴시간'(주 40시간이면 209시간)으로 나눠 시급으로 환산하고,
    모자라는 금액을 알려 준다."""
    return _run(calc.check_minimum_wage, year, hourly_wage, monthly_pay, contract_weekly_hours)


@mcp.tool(annotations={"title": "3.3% vs 4대보험 실수령액 비교", "readOnlyHint": True, "idempotentHint": True})
def compare_deductions(
    gross_monthly_pay: Annotated[int, Field(description="세전 월 급여(원), 비과세 수당 제외")],
    year: Annotated[int, Field(description="적용 연도(2026 또는 2027)")],
    month: Annotated[int, Field(description="급여 귀속 월(1~12). 국민연금 기준소득월액 상·하한이 7월에 바뀜")] = 12,
    monthly_hours: Annotated[Optional[float], Field(description="월 근로시간(선택). 60시간 미만이면 4대보험 적용 제외 안내")] = None,
) -> dict:
    """같은 세전 월급에서 (A) 3.3% 원천징수(사업소득세 3% + 지방소득세 0.3%, 1천원 미만 소액부징수)와
    (B) 4대보험 근로자 부담분(국민연금·건강보험·장기요양·고용보험, 해당 연도 요율과 국민연금 상·하한 적용)을 각각 계산해
    실수령액을 비교하고, 근로자성·실업급여 관련 유의점을 알려 준다. 근로소득세(간이세액)는 포함하지 않는다."""
    return _run(calc.compare_deductions, gross_monthly_pay, year, month, monthly_hours)


@mcp.tool(annotations={"title": "카톡 정산 문안 만들기", "readOnlyHint": True, "idempotentHint": True})
def write_pay_message(
    shifts: Annotated[list[ShiftIn], Field(description="calculate_pay 와 같은 근무 기록")],
    hourly_wage: Annotated[int, Field(description="시급(원)")],
    workplace_size: Annotated[Size, Field(json_schema_extra={"enum": ["under5", "5plus"]}, description="'under5' 또는 '5plus'")],
    audience: Annotated[Literal["worker_request", "employer_statement"], Field(description="worker_request: 알바생이 사장님께 보내는 정중한 정산 확인 요청 / employer_statement: 사장님이 알바생에게 보내는 급여 명세")] = "worker_request",
    already_paid: Annotated[Optional[int], Field(description="이미 받은(지급한) 금액")] = None,
    worker_name: Annotated[str, Field(description="이름(선택, 10자). 실명 대신 호칭도 가능")] = "",
    workplace: Annotated[str, Field(description="가게 이름(선택, 20자)")] = "",
    year: Annotated[Optional[int], Field(description="적용 연도(비우면 근무일 연도별)")] = None,
    contract_weekly_hours: Annotated[Optional[float], Field(description="주 소정근로시간(선택)")] = None,
    contract_daily_hours: Annotated[Optional[float], Field(description="1일 소정근로시간(선택)")] = None,
    absent_dates: Annotated[Optional[list[str]], Field(description="결근일(선택)")] = None,
    period_start: Annotated[Optional[str], Field(description="정산 시작일(선택)")] = None,
    period_end: Annotated[Optional[str], Field(description="정산 마지막 날(선택)")] = None,
    final_settlement: Annotated[bool, Field(description="퇴사 정산이면 true")] = False,
    week_starts_on: Annotated[Literal["mon", "sun"], Field(description="주 시작 요일")] = "mon",
    holiday_dates: Annotated[Optional[list[str]], Field(description="공휴일 날짜 목록(선택)")] = None,
    holidays: Annotated[Optional[list[HolidayIn]], Field(description="정산 기간의 휴일 목록. kind: 'weekly'(주휴일), 'public'(공휴일·대체공휴일·선거일), 'labor_day'(근로자의날). 공휴일(5명 이상)·근로자의날(모든 사업장)은 유급휴일 수당을 계산")] = None,
    scheduled_days: Annotated[Optional[list[str]], Field(description="원래 일하는 요일(예: ['mon','tue','wed','thu','fri']). 쉬는 공휴일·근로자의날이 근무 요일이면 유급휴일 수당 계산")] = None,
) -> dict:
    """calculate_pay 와 같은 인자로 같은 계산을 한 뒤(결과가 calculate_pay 와 항상 같다), 카카오톡에 그대로 붙여 넣을 수 있는 짧은 문안을 만든다.
    알바생용은 항목별 금액·차액과 함께 정중하게 확인을 부탁하는 말투, 사장님용은 급여 명세 형식이다. 문안의 숫자는 모두 계산 결과에서 온다."""
    def go():
        r = calc.calculate_pay(_shifts(shifts), hourly_wage, workplace_size, year, contract_weekly_hours, contract_daily_hours,
                               absent_dates, period_start, period_end, final_settlement, already_paid, week_starts_on, holiday_dates,
                               _hol(holidays), scheduled_days)
        out = statement.render(r, audience, worker_name, workplace)
        out["calculation_summary"] = r["summary"]
        out["warnings"] = r["warnings"]
        return out
    return _run(go)


@mcp.tool(annotations={"title": "적용 기준·출처 보기", "readOnlyHint": True, "idempotentHint": True})
def get_pay_rules(
    year: Annotated[int, Field(description="연도(2025~2027)")] = 2026,
) -> dict:
    """이 도구들이 쓰는 법정 기준값(최저임금, 4대보험 근로자 요율, 국민연금 기준소득월액 상·하한),
    근거 법 조문과 출처, 확인 날짜, 지원하지 않는 계산 목록을 돌려준다. 사용자가 '근거가 뭐야', '올해 최저임금' 같은 질문을 할 때 쓴다."""
    def go():
        mw = rules.MINIMUM_WAGE.get(year)
        ins = rules.INSURANCE.get(year)
        out = {"year": year, "checked_on": rules.CHECKED_ON,
               "minimum_wage": mw or "지원하지 않는 연도",
               "monthly_minimum_209h": (mw["hourly"] * 209) if mw else None}
        if ins:
            from datetime import date as _d
            lo, hi = rules.pension_base_limits(_d(year, 12, 1))
            out["insurance_employee_share"] = {
                "national_pension": f"{ins['pension'] * 100:g}%", "health": f"{ins['health'] * 100:g}%",
                "long_term_care": ins["ltc_label"], "employment": f"{ins['employment'] * 100:g}%",
                "pension_base_limits_dec": {"min": lo, "max": hi},
                **({"note": ins["employment_note"]} if ins["employment_note"] else {}),
            }
        out["sources"] = rules.SOURCES
        out["not_supported"] = rules.UNSUPPORTED
        out["disclaimer"] = rules.DISCLAIMER
        return out
    return _run(go)


@mcp.custom_route("/", methods=["GET"])
async def root(_: Request) -> JSONResponse:
    return JSONResponse({"name": "albapay", "mcp_endpoint": "/mcp", "transport": "streamable-http",
                         "tools": 7, "auth": "none", "llm": "none", "egress": "blocked"})


@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(_: Request) -> JSONResponse:
    return JSONResponse({"ok": True})


def create_app():
    return mcp.http_app(path="/mcp", stateless_http=True)


app = create_app()

if __name__ == "__main__":
    from . import egress_guard
    egress_guard.install()  # 서버 프로세스는 루프백 밖으로 연결·이름 풀이를 못 한다(외부 전송 없음을 코드로 강제)
    import uvicorn
    uvicorn.run(app, host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")), log_level="info")
