"""골든 테스트: 기대값은 모두 손계산(주석에 식)으로 정했다."""
import json
import pytest
from albapay import calc
from albapay.calc import InputError

W = 10320  # 2026 최저임금


def week(dates, start, end, brk=0, **kw):
    return [dict(date=d, start=start, end=end, break_minutes=brk, **kw) for d in dates]


MON_FRI = ["2026-12-07", "2026-12-08", "2026-12-09", "2026-12-10", "2026-12-11"]


def item(r, name):
    return next(i["amount"] for i in r["items"] if i["item"].startswith(name))


# 1 주 20시간(4h x 5일), 4명 이하: 기본 20h, 주휴 20/40*8=4h
def test_20h_week_under5():
    r = calc.calculate_pay(week(MON_FRI, "10:00", "14:00"), W, "under5")
    assert item(r, "기본급") == 20 * W == 206400
    assert item(r, "주휴수당") == 4 * W == 41280
    assert r["gross_pay"] == 247680


# 2 주 14시간 -> 주휴 없음
def test_14h_no_allowance():
    r = calc.calculate_pay(week(MON_FRI[:2], "10:00", "17:00"), W, "under5")
    assert r["weeks"][0]["weekly_allowance"]["status"] == "not_eligible"
    assert item(r, "주휴수당") == 0


# 3 주 15시간 정확히 -> 주휴 3h
def test_15h_exact():
    r = calc.calculate_pay(week(MON_FRI[:3], "10:00", "15:00"), W, "under5")
    assert item(r, "주휴수당") == 3 * W


# 4 주 40시간 -> 주휴 8h
def test_40h():
    r = calc.calculate_pay(week(MON_FRI, "09:00", "18:00", 60), W, "5plus")
    assert item(r, "주휴수당") == 8 * W
    assert item(r, "연장근로") == 0


# 5 결근이 있는 주 -> 주휴 없음
def test_absent_week():
    r = calc.calculate_pay(week(MON_FRI[:4], "10:00", "15:00"), W, "under5", absent_dates=["2026-12-11"])
    assert r["weeks"][0]["weekly_allowance"]["status"] == "not_eligible"
    assert "결근" in r["weeks"][0]["weekly_allowance"]["reason"]


# 6 야간 22~06 휴게 60분, 5명 이상: 근로 7h, 야간 7h(휴게를 주간에서 못 빼므로 야간에서 뺌)
def test_overnight_5plus():
    r = calc.calculate_pay([dict(date="2026-12-07", start="22:00", end="06:00", break_minutes=60)], W, "5plus")
    assert r["hours"]["worked"] == 7 and r["hours"]["night"] == 7
    assert item(r, "야간근로") == int(7 * W * 0.5) == 36120


# 7 같은 근무, 4명 이하: 야간 가산 없음 + 경고
def test_overnight_under5():
    r = calc.calculate_pay([dict(date="2026-12-07", start="22:00", end="06:00", break_minutes=60)], W, "under5")
    assert all(not i["item"].startswith("야간") for i in r["items"])
    assert any("4명 이하" in w for w in r["warnings"])


# 8 1일 10시간(09~20, 휴게 60) -> 연장 2h
def test_daily_overtime():
    r = calc.calculate_pay([dict(date="2026-12-07", start="09:00", end="20:00", break_minutes=60)], W, "5plus")
    assert r["hours"]["overtime"] == 2
    assert item(r, "연장근로") == 2 * W // 2


# 9 주 6일 x 8h = 48h -> 주 연장 8h
def test_weekly_overtime():
    days = MON_FRI + ["2026-12-12"]
    r = calc.calculate_pay(week(days, "09:00", "18:00", 60), W, "5plus")
    assert r["hours"]["overtime"] == 8
    assert item(r, "연장근로") == 8 * W // 2
    assert item(r, "주휴수당") == 8 * W


# 10 휴일 10시간 -> 8h x 50% + 2h x 100%, 주 연장에는 안 넣음
def test_holiday_10h():
    r = calc.calculate_pay([dict(date="2026-12-13", start="08:00", end="19:00", break_minutes=60, is_holiday=True)], W, "5plus")
    assert item(r, "휴일근로") == 8 * W // 2 + 2 * W
    assert r["hours"]["overtime"] == 0


# 11 휴일 + 야간 중복 가산
def test_holiday_and_night():
    r = calc.calculate_pay([dict(date="2026-12-13", start="18:00", end="24:00", is_holiday=True)], W, "5plus")
    assert item(r, "휴일근로") == 6 * W // 2
    assert item(r, "야간근로") == 2 * W // 2


# 12 단시간: 1일 소정 4h, 실제 6h, 5명 이상 -> 초과 2h 가산
def test_short_time_daily():
    r = calc.calculate_pay([dict(date="2026-12-07", start="10:00", end="16:00")], W, "5plus", contract_daily_hours=4)
    assert r["hours"]["overtime"] == 2
    assert item(r, "연장·소정근로시간 초과") == W


# 13 같은 조건 4명 이하 -> 가산 없음
def test_short_time_under5():
    r = calc.calculate_pay([dict(date="2026-12-07", start="10:00", end="16:00")], W, "under5", contract_daily_hours=4)
    assert r["gross_pay"] == 6 * W  # 주 6h라 주휴 없음


# 14 주 소정 20h 계약, 실제 25h(5plus) -> 초과 5h 가산, 주휴는 계약 20h 기준 4h
def test_short_time_weekly():
    r = calc.calculate_pay(week(MON_FRI, "10:00", "15:00"), W, "5plus", contract_weekly_hours=20)
    assert r["hours"]["overtime"] == 5
    assert item(r, "주휴수당") == 4 * W


# 15 2026년에 시급 9,860원 -> 최저임금 미달, 부족액 = 시급 차 x (근로+주휴)
def test_min_wage_violation():
    r = calc.calculate_pay(week(MON_FRI, "10:00", "14:00"), 9860, "under5", year=2026)
    m = r["minimum_wage_check"]
    assert m["ok"] is False
    assert m["shortfall"] == (W - 9860) * 24 == 11040
    assert "최저임금 미달" in r["summary"]


# 16 월급 2,156,880 (주40) = 10,320 x 209 -> 통과, 2,100,000 -> 56,880 부족
def test_monthly_min_wage_2026():
    ok = calc.check_minimum_wage(2026, monthly_pay=2156880, contract_weekly_hours=40)["monthly"]
    assert ok["monthly_paid_hours"] == 209 and ok["ok"]
    bad = calc.check_minimum_wage(2026, monthly_pay=2100000, contract_weekly_hours=40)["monthly"]
    assert bad["monthly_shortfall"] == 56880 and not bad["ok"]


# 17 2027 최저 월급 = 10,700 x 209 = 2,236,300 (고용노동부 발표값과 같음)
def test_2027_monthly_minimum():
    r = calc.check_minimum_wage(2027, monthly_pay=2236300, contract_weekly_hours=40)["monthly"]
    assert r["minimum_monthly"] == 2236300 and r["ok"]


# 18 주 20시간 월 환산 = (20+4) x 365/7/12 = 104.29 -> 104시간
def test_monthly_hours_20():
    r = calc.check_minimum_wage(2026, hourly_wage=10000, contract_weekly_hours=20)["hourly"]
    assert r["monthly_paid_hours"] == 104 and r["monthly_shortfall"] == 320 * 104


# 19 300만원 4대보험(2026.12): 연금 142,500 건강 107,850 장기요양 14,170 고용 27,000 = 291,520
def test_four_insurance_3m():
    r = calc.compare_deductions(3000000, 2026, 12)["four_insurances_employee_share"]
    assert (r["national_pension"], r["health"], r["long_term_care"], r["employment"]) == (142500, 107850, 14170, 27000)
    assert r["total"] == 291520


# 20 3.3%: 300만 -> 90,000 + 9,000
def test_33_3m():
    r = calc.compare_deductions(3000000, 2026)["freelancer_3_3"]
    assert (r["income_tax_3pct"], r["local_tax_0_3pct"], r["total"]) == (90000, 9000, 99000)


# 21 소액부징수: 3만원 -> 소득세 900원 < 1천원 -> 0
def test_33_small():
    r = calc.compare_deductions(30000, 2026)["freelancer_3_3"]
    assert r["total"] == 0


# 22 국민연금 하한: 30만원 -> 12월 기준 41만원 적용, 2월은 40만원
def test_pension_floor():
    dec = calc.compare_deductions(300000, 2026, 12)["four_insurances_employee_share"]
    feb = calc.compare_deductions(300000, 2026, 2)["four_insurances_employee_share"]
    assert dec["pension_base"] == 410000 and dec["national_pension"] == 19475  # 410,000 x 9.5% = 38,950 / 2
    assert feb["pension_base"] == 400000 and feb["national_pension"] == 19000


# 23 국민연금 상한: 800만원 -> 659만 x 9.5% = 626,050 / 2 = 313,025
def test_pension_cap():
    r = calc.compare_deductions(8000000, 2026, 12)["four_insurances_employee_share"]
    assert r["national_pension"] == 313025


# 24 2027 국민연금 5%: 300만 -> 150,000, 장기요양 13.90%
def test_2027_rates():
    r = calc.compare_deductions(3000000, 2027, 1)["four_insurances_employee_share"]
    assert r["national_pension"] == 150000
    assert r["long_term_care"] == 14990  # 215,700 x 0.9994/7.19 = 29,982.7 -> 29,980 / 2


# 25 자정 넘김 22:00~02:00 -> 4h 모두 야간
def test_cross_midnight():
    r = calc.check_shifts([dict(date="2026-12-07", start="22:00", end="02:00")])
    assert r["total_hours"] == 4 and r["total_night_hours"] == 4


# 26 24:00 종료 허용
def test_end_2400():
    r = calc.check_shifts([dict(date="2026-12-07", start="16:00", end="24:00", break_minutes=30)])
    assert r["total_hours"] == 7.5


# 27 휴게 시각을 알려 주면 야간에서 정확히 뺌: 18~02, 휴게 23:00~23:30 -> 근로 7.5h, 야간 3.5h
def test_explicit_break_in_night():
    r = calc.check_shifts([dict(date="2026-12-07", start="18:00", end="02:00", breaks=[{"start": "23:00", "end": "23:30"}])])
    assert r["total_hours"] == 7.5 and r["total_night_hours"] == 3.5


# 28 겹치는 근무 경고
def test_overlap_warning():
    r = calc.check_shifts([dict(date="2026-12-07", start="10:00", end="14:00"), dict(date="2026-12-07", start="13:00", end="15:00")])
    assert any("겹칩니다" in w for w in r["warnings"])


# 29 8시간 근무에 휴게 30분 -> 법정 휴게 부족 경고
def test_break_warning():
    r = calc.check_shifts([dict(date="2026-12-07", start="09:00", end="17:30", break_minutes=30)])
    assert any("1시간 이상" in w for w in r["warnings"])


# 30 정산 기간 밖에서 끝나는 주 -> 주휴 이월
def test_carry_over():
    r = calc.calculate_pay(week(["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"], "10:00", "15:00"), W, "under5",
                           period_start="2026-12-01", period_end="2026-12-31")
    assert r["weeks"][0]["weekly_allowance"]["status"] == "carried_over"
    assert r["carried_over_weeks"] == ["2026-12-28~2027-01-03"]


# 31 퇴사 정산이면 같은 주는 주휴 없음
def test_final_settlement():
    r = calc.calculate_pay(week(["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"], "10:00", "15:00"), W, "under5",
                           period_end="2026-12-31", final_settlement=True)
    assert r["weeks"][0]["weekly_allowance"]["status"] == "not_eligible"


# 32 앞 달 근무는 주휴 판정에만: 11/30(월)~12/4(금) 4h씩, 12월 정산 -> 기본급 16h, 주휴 4h(주 20h 기준)
def test_context_previous_month():
    sh = week(["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"], "10:00", "14:00")
    r = calc.calculate_pay(sh, W, "under5", period_start="2026-12-01", period_end="2026-12-31")
    assert item(r, "기본급") == 16 * W
    assert item(r, "주휴수당") == 4 * W


# 33 입력 오류는 한국어로
@pytest.mark.parametrize("bad,msg", [
    (dict(date="2026-13-01", start="10:00", end="12:00"), "날짜"),
    (dict(date="2026-12-01", start="25:00", end="12:00"), "시각"),
    (dict(date="2026-12-01", start="10:00", end="12:00", break_minutes=200), "휴게"),
])
def test_input_errors(bad, msg):
    with pytest.raises(InputError) as e:
        calc.calculate_pay([bad], W, "under5")
    assert msg in str(e.value)


def test_size_error():
    with pytest.raises(InputError):
        calc.calculate_pay(week(MON_FRI, "10:00", "14:00"), W, "big")


# 34 같은 입력 -> 같은 출력
def test_deterministic():
    sh = week(MON_FRI, "18:00", "23:30", 30)
    a = json.dumps(calc.calculate_pay(sh, W, "5plus", already_paid=100000), ensure_ascii=False, sort_keys=True)
    b = json.dumps(calc.calculate_pay(sh, W, "5plus", already_paid=100000), ensure_ascii=False, sort_keys=True)
    assert a == b


# 35 주휴 빠른 계산: 14.5h 없음, 52h -> 8h
def test_weekly_allowance_quick():
    assert calc.weekly_allowance(14.5, W)["eligible"] is False
    r = calc.weekly_allowance(52, W)
    assert r["hours"] == 8 and r["amount"] == 8 * W
    r = calc.weekly_allowance(20, W)
    assert r["effective_hourly_with_allowance"] == 12384  # 10,320 x 24/20


# 36 누락 항목 추정: 기본급만 받음 -> 주휴 + 야간 누락
def test_likely_missing_combo():
    sh = week(MON_FRI, "18:00", "23:00", 30)  # 하루 4.5h, 야간 1h
    r = calc.calculate_pay(sh, W, "5plus", already_paid=int(22.5 * W))
    pc = r["paid_check"]
    assert set(pc["likely_missing"]) == {"주휴수당", "야간 가산"}
    assert pc["difference"] == int(4.5 * W) + int(5 * W * 0.5)


# 37 일요일 시작 주
def test_sunday_week():
    r = calc.calculate_pay(week(["2026-12-06", "2026-12-07", "2026-12-08"], "10:00", "15:00"), W, "under5", week_starts_on="sun")
    assert len(r["weeks"]) == 1 and r["weeks"][0]["week"].startswith("2026-12-06")


# 38 결근 주는 기간 끝에 걸려도 이월이 아니라 주휴 없음
def test_absent_beats_carry_over():
    sh = week(["2026-12-14", "2026-12-16", "2026-12-17", "2026-12-18"], "13:00", "17:00")
    r = calc.calculate_pay(sh, 10500, "under5", absent_dates=["2026-12-15"], period_end="2026-12-18")
    assert r["weeks"][0]["weekly_allowance"]["status"] == "not_eligible"


# ---- r02 추가 (평가자 지적 재현) ----
# 39 휴일 20:00~04:00(다음날은 평일): 휴일근로는 휴일 0~24시 4시간만. 10,000원: 기본 80,000 + 휴일 20,000 + 야간 6h 30,000
def test_holiday_crossing_midnight():
    r = calc.calculate_pay([dict(date="2026-12-25", start="20:00", end="04:00", is_holiday=True)], 10000, "5plus", year=2026)
    assert r["hours"]["holiday"] == 4 and r["hours"]["night"] == 6
    assert item(r, "기본급") + item(r, "휴일근로") + item(r, "야간근로") == 130000
    assert r["hours"]["overtime"] == 0


# 40 평일 밤에 시작해 휴일로 넘어가는 근무: holiday_dates 로 지정하면 0시 이후만 휴일
def test_holiday_dates_param():
    r = calc.calculate_pay([dict(date="2026-12-24", start="20:00", end="04:00")], 10000, "5plus", year=2026, holiday_dates=["2026-12-25"])
    assert r["hours"]["holiday"] == 4 and item(r, "휴일근로") == 20000


# 41 휴일 14:00~04:00, 휴게 60분(앞 구간): 휴일 9h(8h 50% + 1h 100%), 다음날 4h는 연장
def test_holiday_long_cross():
    r = calc.calculate_pay([dict(date="2026-12-25", start="14:00", end="04:00", break_minutes=60, is_holiday=True)], 10000, "5plus", year=2026)
    assert item(r, "휴일근로") == 8 * 5000 + 1 * 10000
    assert r["hours"]["overtime"] == 4


# 42 주마다 20·10·20·10시간(계약시간 모름, 4명 이하) -> 주 평균 15시간 -> 매주 주휴 3시간
def test_varying_weeks_average():
    def wk(mon, n):
        from datetime import date, timedelta
        d0 = date.fromisoformat(mon)
        return [dict(date=(d0 + timedelta(days=i)).isoformat(), start="10:00", end="15:00") for i in range(n)]
    sh = wk("2026-11-02", 4) + wk("2026-11-09", 2) + wk("2026-11-16", 4) + wk("2026-11-23", 2)
    r = calc.calculate_pay(sh, W, "under5", period_start="2026-11-02", period_end="2026-11-29")
    assert [w["weekly_allowance"]["hours"] for w in r["weeks"]] == [3, 3, 3, 3]
    assert item(r, "주휴수당") == 12 * W == 123840


# 43 해가 바뀌는 근무: 2027년 근무분은 2027년 최저임금으로 판정
def test_min_wage_year_boundary():
    sh = [dict(date="2026-12-31", start="10:00", end="14:00"), dict(date="2027-01-04", start="10:00", end="14:00"),
          dict(date="2027-01-05", start="10:00", end="14:00")]
    r = calc.calculate_pay(sh, 10500, "under5")
    m = r["minimum_wage_check"]
    assert m["ok"] is False and "2027년" in m["message"]
    assert m["shortfall"] == 200 * 8  # 2027년 8시간 x 200원 (주 8시간이라 주휴 없음)


# 44 겹친 근무·24시간·결근일 충돌은 계산 전에 오류
def test_conflicts_are_errors():
    with pytest.raises(InputError, match="겹칩니다"):
        calc.calculate_pay([dict(date="2026-12-07", start="10:00", end="14:00"), dict(date="2026-12-07", start="12:00", end="16:00")], W, "under5")
    with pytest.raises(InputError, match="같습니다"):
        calc.calculate_pay([dict(date="2026-12-07", start="10:00", end="10:00")], W, "under5")
    with pytest.raises(InputError, match="결근"):
        calc.calculate_pay([dict(date="2026-12-08", start="10:00", end="14:00")], W, "under5", absent_dates=["2026-12-08"])


# 45 0시간 오류 메시지가 모순되지 않음
def test_zero_hours_message():
    with pytest.raises(InputError, match="0보다 크고"):
        calc.weekly_allowance(0, W)


# 46 월 60시간 미만이면 4대보험 적용 제외로 요약
def test_under60_coverage():
    r = calc.compare_deductions(300000, 2026, 12, monthly_hours=40)
    assert r["four_insurances_employee_share"]["applicable"] is False
    assert "적용 제외" in r["summary"] and "실수령 300,000원" in r["summary"]


# ---- r03 추가 ----
LD = [{"date": "2026-05-01", "kind": "labor_day"}]


# 47 근로자의날 9~18시(휴게 1h) 근무, 5명 이상, 시급 10,500, 1일 소정 8h: 근로 84,000 + 휴일가산 42,000 + 유급휴일 84,000 = 210,000
def test_labor_day_5plus():
    r = calc.calculate_pay([dict(date="2026-05-01", start="09:00", end="18:00", break_minutes=60)], 10500, "5plus",
                           holidays=LD, contract_daily_hours=8)
    assert r["gross_pay"] == 210000
    assert item(r, "유급휴일") == 84000


# 48 같은 근무, 4명 이하: 근로자의날 유급은 모든 사업장 -> 84,000 + 84,000 = 168,000
def test_labor_day_under5():
    r = calc.calculate_pay([dict(date="2026-05-01", start="09:00", end="18:00", break_minutes=60)], 10500, "under5",
                           holidays=LD, contract_daily_hours=8)
    assert r["gross_pay"] == 168000


# 49 4명 이하 공휴일 근무: 유급휴일·가산 없음(제55조 제2항 미적용), 안내만
def test_public_holiday_under5():
    r = calc.calculate_pay([dict(date="2026-10-09", start="09:00", end="13:00")], 10500, "under5",
                           holidays=[{"date": "2026-10-09", "kind": "public"}], contract_daily_hours=4)
    assert r["gross_pay"] == 4 * 10500 and any("4명 이하" in n for n in r["notes"])


# 50 5명 이상, 쉬는 공휴일이 원래 근무 요일(금)이면 유급 4시간
def test_public_holiday_not_worked_scheduled():
    sh = week(["2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08"], "10:00", "14:00")  # 10/9(금) 한글날 휴무
    r = calc.calculate_pay(sh, W, "5plus", holidays=[{"date": "2026-10-09", "kind": "public"}],
                           scheduled_days=["mon", "tue", "wed", "thu", "fri"], contract_daily_hours=4, period_end="2026-10-11")
    assert item(r, "유급휴일") == 4 * W
    # 주휴: 계약 시간을 몰라 실근로 16h + 유급휴일 4h = 20h 기준 -> 4h
    assert item(r, "주휴수당") == 4 * W


# 51 계약 주 20시간인데 7시간만 일하고 결근 표시 없음 -> 확인 경고
def test_contract_shortfall_warning():
    r = calc.calculate_pay(week(["2026-11-23", "2026-11-24"], "13:00", "16:30"), 10500, "under5", contract_weekly_hours=20, period_end="2026-11-30")
    assert any("결근이 있었는지" in w for w in r["warnings"])
    assert "확인 필요" in r["weeks"][0]["weekly_allowance"]["reason"]


# 52 5명 이상, 일요일 근무를 휴일 표시 없이 넣으면 주휴일 확인 경고
def test_sunday_warning():
    r = calc.calculate_pay([dict(date="2026-11-08", start="09:00", end="18:00", break_minutes=60)], W, "5plus")
    assert any("일요일 근무" in w for w in r["warnings"])


# 53 휴일 종류 없이 is_holiday 만 -> 주휴일로 계산하고 종류 확인 경고
def test_unspecified_holiday_kind():
    r = calc.calculate_pay([dict(date="2026-05-01", start="09:00", end="13:00", is_holiday=True)], W, "5plus")
    assert any("종류를 몰라" in w for w in r["warnings"]) and "유급휴일" not in json.dumps(r["items"], ensure_ascii=False)


# 54 최저임금 미달 필드는 미달인 연도의 값
def test_min_wage_field_year():
    sh = [dict(date="2026-12-31", start="10:00", end="14:00"), dict(date="2027-01-04", start="10:00", end="14:00")]
    assert calc.calculate_pay(sh, 10500, "under5")["minimum_wage_check"]["minimum_wage"] == 10700


# 55 휴게 경고는 4건 넘으면 한 줄로 묶음
def test_break_warning_grouped():
    r = calc.check_shifts(week(MON_FRI, "13:00", "17:00"))
    assert sum("휴게" in w for w in r["warnings"]) == 1


# 56 저소득·시간 미입력 공제 비교 안내
def test_low_income_note():
    assert "60시간" in calc.compare_deductions(30000, 2026)["coverage_note"]


# 57 요약 문장의 항목 합 = 총액 (근로자의날 시나리오5: 420,000 + 84,000 + 84,000 + 42,000 = 630,000)
def test_summary_sum_matches_total():
    sh = week(["2026-04-27", "2026-04-28", "2026-04-29", "2026-04-30", "2026-05-01"], "09:00", "18:00", 60)
    r = calc.calculate_pay(sh, 10500, "5plus", contract_daily_hours=8, contract_weekly_hours=40,
                           holidays=[{"date": "2026-05-01", "kind": "labor_day"}], already_paid=420000)
    assert r["gross_pay"] == 630000
    assert "유급휴일 수당 84,000원" in r["summary"] and "가산 42,000원" in r["summary"]
    assert "유급휴일" in r["paid_check"]["likely_cause"]


# 58 최저임금 미달이면 받은 돈과의 차액에 부족액을 더해 안내
# 4명 이하, 시급 9,500, 11/2~27 평일 09~14시 휴게 30분(4.5h x 20일 = 90h), 주휴 4.5h x 4주 = 18h
# 계산액 108h x 9,500 = 1,026,000, 차액 126,000, 부족액 (10,320 - 9,500) x 108 = 88,560, 합 214,560
def test_min_wage_shortfall_in_paid_check():
    import datetime as dt
    days = [dt.date(2026, 11, d).isoformat() for d in range(2, 28) if dt.date(2026, 11, d).weekday() < 5]
    r = calc.calculate_pay(week(days, "09:00", "14:00", 30), 9500, "under5", already_paid=900000)
    pc = r["paid_check"]
    assert (r["gross_pay"], pc["difference"], pc["minimum_wage_shortfall"], pc["total_underpaid"]) == (1026000, 126000, 88560, 214560)
    from albapay import statement
    assert "214,560원" in statement.render(r)["text"]


# 59 근무 요일을 안 알려 줘도 기록(2주 월~금)으로 추정해 쉬는 공휴일(12/25 금) 유급휴일 8h x 10,320 = 82,560, 결근 확인 경고 없음
def test_infer_scheduled_days():
    days = ["2026-12-14", "2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18",
            "2026-12-21", "2026-12-22", "2026-12-23", "2026-12-24"]
    r = calc.calculate_pay(week(days, "09:00", "18:00", 60), W, "5plus", contract_weekly_hours=40, contract_daily_hours=8,
                           holidays=[{"date": "2026-12-25", "kind": "public"}])
    assert item(r, "유급휴일") == 82560
    assert not any("결근이 있었는지" in w for w in r["warnings"])
    assert any("추정" in n for n in r["notes"])


# 60 check_shifts 도 겹친 근무는 ok=false
def test_check_shifts_overlap_not_ok():
    r = calc.check_shifts([dict(date="2026-11-08", start="22:00", end="06:00"), dict(date="2026-11-09", start="05:00", end="09:00")])
    assert r["ok"] is False


# 61 비현실적 시급, 알 수 없는 사업장 규모는 한국어 오류
def test_input_guards():
    sh = [dict(date="2026-11-09", start="09:00", end="13:00")]
    with pytest.raises(InputError, match="100만"):
        calc.calculate_pay(sh, 1_000_000_000_000, "5plus")
    with pytest.raises(InputError, match="workplace_size"):
        calc.calculate_pay(sh, W, "다섯명")


# 62 월 3만 원(시간 미입력)은 60시간 미만으로 보아 4대보험 적용 제외
def test_tiny_pay_not_applicable():
    r = calc.compare_deductions(30000, 2026)
    assert r["four_insurances_employee_share"]["applicable"] is False


# 63 기간 끝 없이 기록이 주 중간에 끝나면 그 주는 주 평균에서 빼고 판정 보류
# 12/28·29·31 각 5h(첫 주 15h) + 2027-01-04 5h, 시급 10,500 -> 첫 주 주휴 15/40x8 = 3h = 31,500, 총 20h x 10,500 + 31,500 = 241,500
def test_tail_week_excluded_from_average():
    sh = [dict(date=d, start="09:00", end="14:00") for d in ["2026-12-28", "2026-12-29", "2026-12-31", "2027-01-04"]]
    r = calc.calculate_pay(sh, 10500, "5plus")
    assert r["gross_pay"] == 241500
    assert [w["weekly_allowance"]["status"] for w in r["weeks"]] == ["paid", "carried_over"]


# 64 11/2~27 평일 4.5h(주 22.5h) + 11/30 하루 -> 1~4주 각 4.5h, 11/30 주는 판정 보류 (주휴 합 18h)
def test_month_tail_day():
    import datetime as dt
    days = [dt.date(2026, 11, d).isoformat() for d in range(2, 31) if dt.date(2026, 11, d).weekday() < 5]
    r = calc.calculate_pay(week(days, "09:00", "13:30"), 9500, "5plus")
    assert r["hours"]["weekly_allowance"] == 18 and r["weeks"][-1]["weekly_allowance"]["status"] == "carried_over"


# 65 계약 주 40h·1일 8h, 4/27~4/30 근무, 5/1 근로자의날 휴무(scheduled_days 없음) -> 주 5일로 추정, 유급휴일 8h x 10,320 = 82,560, 결근 경고 없음
def test_labor_day_off_inferred_from_contract():
    sh = week(["2026-04-27", "2026-04-28", "2026-04-29", "2026-04-30"], "09:00", "18:00", 60)
    r = calc.calculate_pay(sh, W, "5plus", contract_weekly_hours=40, contract_daily_hours=8,
                           holidays=[{"date": "2026-05-01", "kind": "labor_day"}])
    assert item(r, "유급휴일") == 82560
    assert not any("결근이 있었는지" in w for w in r["warnings"])


# 66 4명 이하, 계약 40h, 10/9 공휴일 휴무 -> 공휴일 유급 없음(정상), 결근 오경고 없음
def test_under5_public_holiday_no_absence_warning():
    sh = week(["2026-10-05", "2026-10-06", "2026-10-07", "2026-10-08"], "09:00", "18:00", 60)
    r = calc.calculate_pay(sh, W, "under5", contract_weekly_hours=40, contract_daily_hours=8,
                           holidays=[{"date": "2026-10-09", "kind": "public"}])
    assert "유급휴일" not in json.dumps(r["items"], ensure_ascii=False)
    assert not any("결근이 있었는지" in w for w in r["warnings"])


# 67 4대보험 비적용이면 대표 실수령액(net)은 세전 그대로
def test_not_applicable_net_is_gross():
    fi = calc.compare_deductions(30000, 2026)["four_insurances_employee_share"]
    assert (fi["net"], fi["total"]) == (30000, 0)


# 68 최저임금 미만 시급의 주휴수당은 최저임금 기준액도 제시: 주 20h -> 4h x 10,320 = 41,280
def test_weekly_allowance_at_min_wage():
    assert calc.weekly_allowance(20, 9000)["amount_at_minimum_wage"] == 41280


# 69 받은 돈이 계산액보다 많아도(과지급) 정상 응답: 3.5h x 10,500 = 36,750, 받은 40,000 -> 3,250원 많음
def test_overpaid_no_crash():
    from albapay import statement
    sh = [dict(date="2026-11-02", start="09:00", end="13:00", break_minutes=30)]
    r = calc.calculate_pay(sh, 10500, "5plus", already_paid=40000)
    assert r["paid_check"]["difference"] == -3250 and "3,250원" in r["paid_check"]["message"]
    assert "많습니다" in statement.render(r, "worker_request")["text"]
    assert "많습니다" in statement.render(r, "employer_statement")["text"]
    r2 = calc.calculate_pay(sh, 10500, "5plus", already_paid=36750)
    assert r2["paid_check"]["difference"] == 0 and "맞습니다" in statement.render(r2)["text"]


# 70 최저임금 미달 + 과지급(받은 돈이 약속 시급 계산보다 많음): 부족액만큼 덜 받은 돈
# 9,000원 x 4h = 36,000, 받은 40,000(4,000 많음), 최저임금 부족 (10,320-9,000) x 4 = 5,280 -> 덜 받은 돈 5,280 - 0
def test_min_wage_with_overpay():
    r = calc.calculate_pay([dict(date="2026-11-02", start="09:00", end="13:00")], 9000, "under5", already_paid=40000)
    assert r["paid_check"]["minimum_wage_shortfall"] == 5280 and r["paid_check"]["total_underpaid"] == 5280


# 71 초단시간(계약 주 9h) 근로자는 공휴일 유급휴일·휴일 가산 없음 (근로기준법 제18조 제3항)
# 10/5·10/7 각 10~15시 휴게 30분 = 9h x 10,500 = 94,500
def test_ultra_short_no_paid_holiday():
    sh = week(["2026-10-05", "2026-10-07"], "10:00", "15:00", 30)
    r = calc.calculate_pay(sh, 10500, "5plus", contract_weekly_hours=9, contract_daily_hours=4.5,
                           holidays=[{"date": "2026-10-05", "kind": "public"}])
    assert r["gross_pay"] == 94500 and any("초단시간" in n for n in r["notes"])


# 72 1일 소정근로시간을 모르고 휴일 하루만 기록 -> 8시간 가정하지 않고 경고
def test_unknown_daily_hours_not_assumed():
    r = calc.calculate_pay([dict(date="2026-10-09", start="09:00", end="20:00", break_minutes=60)], 10500, "5plus",
                           holidays=[{"date": "2026-10-09", "kind": "public"}])
    assert "유급휴일" not in json.dumps(r["items"], ensure_ascii=False)
    assert any("1일 소정근로시간을 몰라" in w for w in r["warnings"])


# 73 음수 지급액은 오류
def test_negative_paid():
    with pytest.raises(InputError, match="0 이상"):
        calc.calculate_pay([dict(date="2026-11-02", start="09:00", end="13:00")], W, "5plus", already_paid=-100)


# 74 정산 기간의 공휴일(10/5 개천절 대체공휴일, 10/9 한글날)을 holidays 에 안 넣으면 경고(5명 이상)
def test_known_holiday_warning():
    sh = week(["2026-10-06", "2026-10-07", "2026-10-08"], "09:00", "18:00", 60)
    r = calc.calculate_pay(sh, W, "5plus", period_start="2026-10-05", period_end="2026-10-11")
    w = [x for x in r["warnings"] if "holidays 에 없습니다" in x]
    assert w and "2026-10-05" in w[0] and "2026-10-09" in w[0]
    r2 = calc.calculate_pay(sh, W, "under5", period_start="2026-10-05", period_end="2026-10-11")
    assert not any("holidays 에 없습니다" in x for x in r2["warnings"])


# 75 10월 월 정산(10/1 목 시작), 월~목 10~14시(4h), 5명 이상, 시급 10,500, 10/5·10/9 공휴일
# 패턴 주 4일 x 4h = 16h -> 주휴 3.2h. 10/5·10/12·10/19 주 = 3 x 33,600 = 100,800. 10/5(월) 유급휴일 4h = 42,000.
# 첫 주(9/28~)는 앞 기록이 없어 판정 보류(경고), 10/26 주는 10/31 밖으로 이월
def test_month_starting_midweek():
    import datetime as dt
    days = [dt.date(2026, 10, d) for d in range(1, 32)]
    days = [d.isoformat() for d in days if d.weekday() < 4 and d.isoformat() != "2026-10-05"]
    r = calc.calculate_pay(week(days, "10:00", "14:00"), 10500, "5plus", period_start="2026-10-01", period_end="2026-10-31",
                           holidays=[{"date": "2026-10-05", "kind": "public"}, {"date": "2026-10-09", "kind": "public"}])
    assert item(r, "주휴수당") == 100800 and item(r, "유급휴일") == 42000
    assert [w["weekly_allowance"]["status"] for w in r["weeks"]] == ["not_eligible", "paid", "paid", "paid", "carried_over"]


# 76 12월 평일 8h, 12/25 휴무(표시 안 함), 계약 모름 -> 패턴 주 40h -> 4주 x 8h 주휴 = 32 x 10,320 = 330,240, 12/25 누락 경고
def test_december_pattern_and_missing_holiday():
    import datetime as dt
    days = [dt.date(2026, 12, d) for d in range(1, 32)]
    days = [d.isoformat() for d in days if d.weekday() < 5 and d.day != 25]
    r = calc.calculate_pay(week(days, "09:00", "18:00", 60), W, "5plus", period_start="2026-12-01", period_end="2026-12-31")
    assert item(r, "주휴수당") == 32 * W
    assert any("2026-12-25" in w for w in r["warnings"])


# 77 2027년 2~3월 평일 3h(설 연휴 2/8·2/9, 3/1 휴무) -> 패턴 주 15h -> 가운데 주는 모두 주휴 3h
def test_2027_short_weeks_not_ultra_short():
    import datetime as dt
    off = {"2027-02-08", "2027-02-09", "2027-03-01"}
    days = [dt.date(2027, 2, 1) + dt.timedelta(days=i) for i in range(56)]
    days = [d.isoformat() for d in days if d.weekday() < 5 and d.isoformat() not in off]
    r = calc.calculate_pay(week(days, "10:00", "13:00"), 10700, "5plus", period_start="2027-02-01", period_end="2027-03-28")
    assert all(w["weekly_allowance"]["hours"] == 3 for w in r["weeks"])
