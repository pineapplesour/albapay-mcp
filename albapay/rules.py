"""연도별 법정 기준값과 출처.

값은 2026-11-28에 확인했다. 모든 응답에 기준일과 출처를 함께 내보낸다.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal as D

CHECKED_ON = "2026-11-28"

MINIMUM_WAGE = {
    2025: {"hourly": 10030, "notice": "고용노동부고시 제2024-47호", "source": "https://www.minimumwage.go.kr"},
    2026: {"hourly": 10320, "notice": "고용노동부고시(2026년 적용 최저임금)", "source": "https://www.minimumwage.go.kr"},
    2027: {"hourly": 10700, "notice": "고용노동부 2026-08-05 고시(2027년 적용 최저임금)",
           "source": "https://www.korea.kr/news/reporterView.do?newsId=148969730"},
}

# 4대보험 근로자 부담분. 장기요양은 '건강보험료 x 비율'로 계산한다.
# pension_base: 국민연금 기준소득월액 하한·상한 (매년 7월 바뀜)
INSURANCE = {
    2026: {
        "pension": D("0.0475"),
        "health": D("0.03595"),
        "ltc_ratio": D("0.9448") / D("7.19"),   # 장기요양보험료율 0.9448% / 건강보험료율 7.19% = 13.14%
        "ltc_label": "건강보험료의 13.14%(소득의 0.9448%)",
        "employment": D("0.009"),
        "employment_note": "",
    },
    2027: {
        "pension": D("0.05"),
        "health": D("0.03595"),
        "ltc_ratio": D("0.9994") / D("7.19"),   # 2027 장기요양 0.9994% / 7.19% = 13.90%
        "ltc_label": "건강보험료의 13.90%(소득의 0.9994%)",
        "employment": D("0.009"),
        "employment_note": "2027년 고용보험 근로자 요율은 정부안 1.0%가 시행령 개정 전이라 현행 0.9%로 계산했다.",
    },
}


def pension_base_limits(on: date) -> tuple[int, int]:
    """국민연금 기준소득월액 (하한, 상한). 7월 1일 기준으로 1년 적용."""
    if on >= date(2026, 7, 1):
        return 410_000, 6_590_000
    if on >= date(2025, 7, 1):
        return 400_000, 6_370_000
    return 390_000, 6_170_000


SOURCES = [
    {"what": "주휴일(1주 개근 시 유급휴일 1일)", "law": "근로기준법 제55조 제1항, 시행령 제30조",
     "url": "https://www.law.go.kr/법령/근로기준법"},
    {"what": "주 15시간 미만 근로자 주휴·연차 미적용", "law": "근로기준법 제18조 제3항", "url": "https://www.law.go.kr/법령/근로기준법"},
    {"what": "근로자의날 유급휴일(모든 사업장)", "law": "근로자의날 제정에 관한 법률", "url": "https://www.law.go.kr/법령/근로자의날제정에관한법률"},
    {"what": "관공서 공휴일 유급휴일(상시 5명 이상)", "law": "근로기준법 제55조 제2항, 시행령 제30조 제2항", "url": "https://www.law.go.kr/법령/근로기준법"},
    {"what": "연장·야간·휴일근로 가산(50%, 휴일 8시간 초과 100%)", "law": "근로기준법 제56조",
     "url": "https://www.law.go.kr/법령/근로기준법"},
    {"what": "1일 8시간·1주 40시간", "law": "근로기준법 제50조", "url": "https://www.law.go.kr/법령/근로기준법"},
    {"what": "휴게시간(4시간에 30분, 8시간에 1시간 이상)", "law": "근로기준법 제54조", "url": "https://www.law.go.kr/법령/근로기준법"},
    {"what": "상시 4명 이하 사업장: 제56조 가산·제50조 법정근로시간·제53조 연장 한도·제55조 제2항 공휴일 미적용(주휴 제55조 제1항, 휴게 제54조, 최저임금은 적용)", "law": "근로기준법 제11조, 시행령 제7조 별표1",
     "url": "https://www.law.go.kr/법령/근로기준법시행령"},
    {"what": "단시간근로자 소정근로시간 초과분 50% 가산", "law": "기간제 및 단시간근로자 보호 등에 관한 법률 제6조 제3항",
     "url": "https://www.law.go.kr/법령/기간제및단시간근로자보호등에관한법률"},
    {"what": "최저임금 효력·환산(월 소정근로시간+유급주휴시간)", "law": "최저임금법 제6조, 시행령 제5조",
     "url": "https://www.law.go.kr/법령/최저임금법시행령"},
    {"what": "단시간근로자 주휴시간 = 주 소정근로시간/40 x 8", "law": "근로기준법 시행령 제9조 별표2(단시간근로자 근로조건)",
     "url": "https://www.law.go.kr/법령/근로기준법시행령"},
    {"what": "사업소득 원천징수 3% + 지방소득세 0.3%, 소액부징수 1천원 미만", "law": "소득세법 제129조, 제86조",
     "url": "https://www.law.go.kr/법령/소득세법"},
    {"what": "월 60시간 미만 단시간근로자 국민연금·건강·고용보험 적용 제외(3개월 이상 계속 근로 등 예외)",
     "law": "국민연금법 시행령 제2조, 국민건강보험법 시행령 제9조, 고용보험법 시행령 제3조",
     "url": "https://www.law.go.kr"},
    {"what": "2026 국민연금 9.5%(근로자 4.75%), 2027 10%(근로자 5%)", "law": "국민연금법 제88조 및 부칙(2025 개정)",
     "url": "https://www.law.go.kr/법령/국민연금법"},
    {"what": "건강보험료율 7.19%(2026·2027), 장기요양 0.9448%(2026)·0.9994%(2027)",
     "law": "국민건강보험법 시행령 제44조, 노인장기요양보험법 시행령 제4조, 2026-10-30 장기요양위원회",
     "url": "https://www.mohw.go.kr"},
    {"what": "국민연금 기준소득월액 하한 41만·상한 659만(2026.7~2027.6)", "law": "2026년 제1차 국민연금심의위원회(2026-01-09)",
     "url": "https://www.mohw.go.kr"},
]

DISCLAIMER = "참고용 계산이며 법률 자문이 아닙니다. 다툼이 있으면 고용노동부 고객상담센터(국번 없이 1350)에 문의하세요."

UNSUPPORTED = [
    "퇴직금, 연차휴가·연차수당",
    "근로소득세(간이세액표) - 4대보험과 3.3% 비교만 합니다",
    "교대제·탄력적/선택적 근로시간제·포괄임금제",
    "수습기간 최저임금 감액(90%)",
    "공휴일 자동 판정(해마다 바뀜) - 정산 기간의 공휴일·근로자의날은 holidays 로 알려 주세요",
]


def min_wage(year: int) -> int:
    if year not in MINIMUM_WAGE:
        raise ValueError(f"{year}년 최저임금은 아직 지원하지 않습니다. 지원 연도: {sorted(MINIMUM_WAGE)}")
    return MINIMUM_WAGE[year]["hourly"]


def insurance(year: int) -> dict:
    if year not in INSURANCE:
        raise ValueError(f"{year}년 4대보험 요율은 아직 지원하지 않습니다. 지원 연도: {sorted(INSURANCE)}")
    return INSURANCE[year]
