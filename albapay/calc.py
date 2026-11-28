"""알바 급여 정산 계산 엔진 (LLM 없음, 결정적).

시간은 모두 '분' 정수로 계산하고, 금액은 Decimal 로 계산한 뒤 항목별로 원 단위 반올림한다.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal as D

from . import rules

WEEKDAY_KO = "월화수목금토일"
NIGHT_START, NIGHT_END = 22 * 60, 6 * 60  # 22:00 ~ 06:00


class InputError(ValueError):
    """사람이 읽을 수 있는 한국어 입력 오류."""


# ---------------------------------------------------------------- 공통 유틸
def won(x: D | int) -> int:
    return int(D(x).quantize(D("1"), rounding=ROUND_HALF_UP))


def floor10(x: D | int) -> int:
    return int((D(x) / 10).to_integral_value(rounding=ROUND_FLOOR) * 10)


def fmt_won(x: int) -> str:
    return f"{x:,}원"


def fmt_min(m: int) -> str:
    h, r = divmod(int(m), 60)
    if r == 0:
        return f"{h}시간"
    if h == 0:
        return f"{r}분"
    return f"{h}시간 {r}분"


def hours(m: int) -> float:
    return round(m / 60, 2)


def parse_date(s: str, what: str = "날짜") -> date:
    try:
        return date.fromisoformat(str(s).strip())
    except Exception:
        raise InputError(f"{what} '{s}' 를 읽을 수 없습니다. 'YYYY-MM-DD' 형식으로 넣어 주세요(예: 2026-12-01).")


def parse_hm(s: str, what: str) -> int:
    t = str(s).strip().replace("시", ":").replace("분", "").replace(" ", "")
    if t.endswith(":"):
        t += "00"
    if ":" not in t and t.isdigit():
        t = t + ":00" if len(t) <= 2 else t[:-2] + ":" + t[-2:]
    try:
        h, m = t.split(":")
        if len(m) != 2:
            raise ValueError
        h, m = int(h), int(m)
    except Exception:
        raise InputError(f"{what} '{s}' 를 읽을 수 없습니다. 'HH:MM' 24시간 형식으로 넣어 주세요(예: 18:30).")
    if not (0 <= h <= 24 and 0 <= m < 60) or (h == 24 and m != 0):
        raise InputError(f"{what} '{s}' 가 올바른 시각이 아닙니다(00:00~24:00).")
    return h * 60 + m


def overlap(a0: int, a1: int, b0: int, b1: int) -> int:
    return max(0, min(a1, b1) - max(a0, b0))


def night_minutes(start: int, end: int) -> int:
    """start/end 는 근무일 00:00 기준 분(end 는 1440 을 넘을 수 있음). 22~06시와 겹치는 분."""
    total = 0
    for day in range(-1, 3):
        base = day * 1440
        total += overlap(start, end, base + NIGHT_START, base + 1440 + NIGHT_END)
    return total


# ---------------------------------------------------------------- 근무 기록
@dataclass
class Shift:
    idx: int
    day: date
    start: int          # 근무일 00:00 기준 분
    end: int            # start 보다 큼(자정 넘으면 +1440)
    break_min: int
    is_holiday: bool
    breaks: list[tuple[int, int]] = field(default_factory=list)
    note: str = ""

    @property
    def span(self) -> int:
        return self.end - self.start

    @property
    def worked(self) -> int:
        return self.span - self.break_min

    @property
    def night(self) -> int:
        n = night_minutes(self.start, self.end)
        if self.breaks:
            for b0, b1 in self.breaks:
                n -= night_minutes(b0, b1)
            return max(0, n)
        # 휴게 시각을 모르면 주간 시간에서 먼저 뺀다고 본다(근로자에게 불리하지 않은 가정).
        day_part = self.span - n
        return max(0, n - max(0, self.break_min - day_part))

    def label(self) -> str:
        e = self.end % 1440
        nxt = " (다음날)" if self.end > 1440 else ""
        return (f"{self.day.isoformat()}({WEEKDAY_KO[self.day.weekday()]}) "
                f"{self.start // 60:02d}:{self.start % 60:02d}~{e // 60:02d}:{e % 60:02d}{nxt}")


def parse_shifts(raw: list[dict]) -> list[Shift]:
    if not isinstance(raw, list) or not raw:
        raise InputError("근무 기록(shifts)이 비어 있습니다. [{\"date\":\"2026-12-01\",\"start\":\"18:00\",\"end\":\"23:00\",\"break_minutes\":30}] 형식으로 넣어 주세요.")
    if len(raw) > 200:
        raise InputError("근무 기록은 한 번에 200건까지 넣을 수 있습니다. 기간을 나눠 계산해 주세요.")
    out = []
    for i, r in enumerate(raw, 1):
        if not isinstance(r, dict):
            raise InputError(f"{i}번째 근무 기록이 객체 형식이 아닙니다.")
        d = parse_date(r.get("date", ""), f"{i}번째 근무의 날짜")
        s = parse_hm(r.get("start", ""), f"{i}번째 근무의 시작 시각")
        e = parse_hm(r.get("end", ""), f"{i}번째 근무의 종료 시각")
        if e == s:
            raise InputError(f"{i}번째 근무의 시작과 종료 시각이 같습니다({r.get('start')}). 24시간 근무라면 두 번으로 나눠 넣어 주세요.")
        if e < s:
            e += 1440  # 자정을 넘긴 근무
        breaks = []
        for j, b in enumerate(r.get("breaks") or [], 1):
            b0 = parse_hm(b.get("start", ""), f"{i}번째 근무 {j}번째 휴게 시작")
            b1 = parse_hm(b.get("end", ""), f"{i}번째 근무 {j}번째 휴게 종료")
            if b0 < s:
                b0 += 1440
            if b1 <= b0:
                b1 += 1440
            if b0 < s or b1 > e:
                raise InputError(f"{i}번째 근무의 휴게시간({b.get('start')}~{b.get('end')})이 근무시간 밖에 있습니다.")
            breaks.append((b0, b1))
        if breaks:
            bm = sum(b1 - b0 for b0, b1 in breaks)
        else:
            try:
                bm = int(r.get("break_minutes") or 0)
            except Exception:
                raise InputError(f"{i}번째 근무의 휴게시간(break_minutes)은 분 단위 정수로 넣어 주세요.")
        if bm < 0:
            raise InputError(f"{i}번째 근무의 휴게시간이 음수입니다.")
        if bm >= e - s:
            raise InputError(f"{i}번째 근무의 휴게시간({bm}분)이 근무시간({e - s}분)보다 깁니다.")
        out.append(Shift(i, d, s, e, bm, bool(r.get("is_holiday", False)), breaks, str(r.get("note", ""))[:40]))
    out.sort(key=lambda x: (x.day, x.start))
    return out


def shift_warnings(shifts: list[Shift]) -> list[str]:
    w = _shift_warnings(shifts)
    brk = [x for x in w if "법정 휴게" in x]
    if len(brk) > 3:
        days = [x.split(":")[0].split(" ")[0] for x in brk]
        w = [x for x in w if "법정 휴게" not in x]
        w.insert(0, f"휴게시간이 법정 기준(4시간 근무에 30분, 8시간에 1시간, 근로기준법 제54조)보다 짧은 근무가 {len(brk)}건 있습니다: "
                    + ", ".join(days[:8]) + (" 등" if len(days) > 8 else "") + ". 실제로 쉬었다면 휴게를 넣어 다시 계산하세요(쉰 시간은 무급).")
    return w


def _shift_warnings(shifts: list[Shift]) -> list[str]:
    w = []
    for s in shifts:
        if s.worked >= 480 and s.break_min < 60:
            w.append(f"{s.label()}: 8시간 이상 근무인데 휴게가 {s.break_min}분입니다. 법정 휴게는 1시간 이상입니다(근로기준법 제54조).")
        elif s.worked >= 240 and s.break_min < 30:
            w.append(f"{s.label()}: 4시간 이상 근무인데 휴게가 {s.break_min}분입니다. 법정 휴게는 30분 이상입니다(근로기준법 제54조).")
        if s.span > 24 * 60:
            w.append(f"{s.label()}: 한 번 근무가 24시간을 넘습니다. 시각을 다시 확인해 주세요.")
    # 겹침 점검(절대 분)
    abs_iv = sorted(((datetime.combine(s.day, datetime.min.time()) + timedelta(minutes=s.start),
                      datetime.combine(s.day, datetime.min.time()) + timedelta(minutes=s.end), s) for s in shifts),
                    key=lambda x: x[0])
    for (a0, a1, sa), (b0, b1, sb) in zip(abs_iv, abs_iv[1:]):
        if b0 < a1:
            w.append(f"근무 시간이 겹칩니다: {sa.label()} 와 {sb.label()}. 같은 근무를 두 번 넣었는지 확인해 주세요.")
    return w


# ---------------------------------------------------------------- 급여 계산
def week_start_of(d: date, start_weekday: int) -> date:
    return d - timedelta(days=(d.weekday() - start_weekday) % 7)


def _size(workplace_size: str) -> bool:
    v = str(workplace_size).strip().lower()
    if v in ("5plus", "5인이상", "5인 이상", "over5", "5+"):
        return True
    if v in ("under5", "5인미만", "5인 미만", "4인이하", "4인 이하"):
        return False
    raise InputError("workplace_size 는 'under5'(상시 근로자 4명 이하) 또는 '5plus'(5명 이상) 중 하나로 넣어 주세요. "
                     "모르면 사장님을 포함하지 않은 상시 근로자 수를 기준으로 판단합니다.")


WEEKDAY_MAP = {"mon": 0, "monday": 0, "월": 0, "sun": 6, "sunday": 6, "일": 6, "sat": 5, "saturday": 5, "토": 5}
DAY_MAP = {**{k: i for i, k in enumerate(["mon", "tue", "wed", "thu", "fri", "sat", "sun"])},
           **{k: i for i, k in enumerate("월화수목금토일")},
           **{k: i for i, k in enumerate(["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"])}}
KIND_MAP = {"weekly": "weekly", "주휴일": "weekly", "public": "public", "공휴일": "public", "대체공휴일": "public", "선거일": "public",
            "labor_day": "labor", "labor": "labor", "근로자의날": "labor", "근로자의 날": "labor", "노동절": "labor"}
KIND_KO = {"weekly": "주휴일", "public": "공휴일", "labor": "근로자의날(노동절)"}


def calculate_pay(shifts: list[dict], hourly_wage: int, workplace_size: str, year: int | None = None,
                  contract_weekly_hours: float | None = None, contract_daily_hours: float | None = None,
                  absent_dates: list[str] | None = None, period_start: str | None = None,
                  period_end: str | None = None, final_settlement: bool = False,
                  already_paid: int | None = None, week_starts_on: str = "mon",
                  holiday_dates: list[str] | None = None, holidays: list[dict] | None = None,
                  scheduled_days: list[str] | None = None) -> dict:
    ss = parse_shifts(shifts)
    big = _size(workplace_size)
    try:
        wage = D(str(hourly_wage))
    except Exception:
        raise InputError("hourly_wage(시급)는 숫자로 넣어 주세요(예: 10320).")
    if wage <= 0:
        raise InputError("hourly_wage(시급)는 0보다 커야 합니다.")
    if wage > 1_000_000:
        raise InputError("hourly_wage(시급)가 100만 원을 넘습니다. 월급이나 총액을 시급 칸에 넣지 않았는지 확인해 주세요.")
    if year:
        rules.min_wage(int(year))
    for s_ in ss:
        rules.min_wage(s_.day.year)
    wsd = WEEKDAY_MAP.get(str(week_starts_on).strip().lower())
    if wsd is None:
        raise InputError("week_starts_on 은 'mon'(월요일 시작, 기본값) 또는 'sun' 으로 넣어 주세요.")
    p0 = parse_date(period_start, "period_start") if period_start else None
    p1 = parse_date(period_end, "period_end") if period_end else None
    if p0 and p1 and p1 < p0:
        raise InputError("period_end 가 period_start 보다 앞섭니다.")
    absents = {parse_date(a, "결근일(absent_dates)") for a in (absent_dates or [])}
    cw = float(contract_weekly_hours) if contract_weekly_hours not in (None, "") else None
    cd = float(contract_daily_hours) if contract_daily_hours not in (None, "") else None
    if cw is not None and not (0 < cw <= 52):
        raise InputError("contract_weekly_hours(주 소정근로시간)는 0보다 크고 52 이하로 넣어 주세요.")
    if cd is not None and not (0 < cd <= 12):
        raise InputError("contract_daily_hours(1일 소정근로시간)는 0보다 크고 12 이하로 넣어 주세요.")

    warnings = shift_warnings(ss)
    if p1 and any(s.day > p1 for s in ss):
        raise InputError(f"period_end({p1}) 뒤 날짜의 근무가 있습니다. 기간을 확인해 주세요.")
    overl = [w for w in warnings if w.startswith("근무 시간이 겹칩니다")]
    if overl:
        raise InputError(overl[0] + " 겹친 시간은 한 번만 일한 것이므로 기록을 고친 뒤 다시 계산해 주세요.")
    worked_days = {s.day for s in ss}
    clash = sorted(a for a in absents if a in worked_days)
    if clash:
        raise InputError(f"결근일로 넣은 {', '.join(c.isoformat() for c in clash)}에 근무 기록도 있습니다. 결근인지 근무인지 확인해 주세요.")
    hol_kind: dict[date, str] = {}
    for h in (holiday_dates or []):
        hol_kind[parse_date(h, "휴일(holiday_dates)")] = "public"
    for h in (holidays or []):
        if not isinstance(h, dict):
            raise InputError("holidays 는 [{\"date\":\"2026-05-01\",\"kind\":\"labor_day\"}] 형식으로 넣어 주세요.")
        k = KIND_MAP.get(str(h.get("kind", "")).strip().lower())
        if not k:
            raise InputError("holidays 의 kind 는 'weekly'(주휴일), 'public'(공휴일·대체공휴일·선거일), 'labor_day'(근로자의날) 중 하나입니다.")
        hol_kind[parse_date(h.get("date", ""), "휴일(holidays)")] = k
    unspecified = sorted({s_.day for s_ in ss if s_.is_holiday and s_.day not in hol_kind})
    for d_ in unspecified:
        hol_kind[d_] = "weekly"
    if unspecified:
        warnings.append(f"휴일 근무({', '.join(x.isoformat() for x in unspecified)})의 종류를 몰라 주휴일 근무로 계산했습니다. 공휴일·근로자의날이었다면 holidays 에 kind 를 넣어 주세요(유급휴일 수당이 더 붙을 수 있습니다).")
    # 초단시간 근로자(4주 평균 주 15시간 미만)는 근로기준법 제55조(휴일)가 적용되지 않아(제18조 제3항)
    # 주휴일·공휴일·근로자의날 유급휴일이 없고, 그날 일해도 휴일근로 가산 대상이 아니다.
    wk_tot: dict[date, int] = defaultdict(int)
    for s_ in ss:
        wk_tot[week_start_of(s_.day, wsd)] += s_.worked
    # 근무 패턴 추정: 계약 시간을 모를 때 1일 근로시간이 일정하면(10분 이내) '주 근무 요일 수 x 1일 시간'을 주 소정근로시간으로 본다.
    # (공휴일이 낀 주나 기간 앞뒤로 잘린 주 때문에 주 평균이 낮아져 모든 주의 주휴가 줄거나 없어지는 것을 막는다)
    plain_min: dict[date, int] = defaultdict(int)
    for s_ in ss:
        if s_.day in hol_kind:
            continue
        plain_min[s_.day] += s_.worked
    wk_wds: dict[date, set] = defaultdict(set)
    for d_ in plain_min:
        wk_wds[week_start_of(d_, wsd)].add(d_.weekday())
    est_week, est_note, pattern = None, "", None
    if cw is None and len(plain_min) >= 4:
        dv = sorted(plain_min.values())
        if dv[-1] - dv[0] <= 10:
            daily = dv[len(dv) // 2]
            inner = [w for w in wk_wds if w not in (min(wk_wds), max(wk_wds))] or list(wk_wds)
            cnt: dict[int, int] = defaultdict(int)
            for w in inner:
                for x in wk_wds[w]:
                    cnt[x] += 1
            pattern = {x for x, c in cnt.items() if c * 2 >= len(inner)}
            if scheduled_days:
                pattern = {DAY_MAP[str(x).strip().lower()] for x in scheduled_days if str(x).strip().lower() in DAY_MAP}
            elif len(wk_wds) < 2:
                pattern = None
            else:
                # 가운데 주들의 근무 요일이 패턴과 같아야 한다(빠진 요일은 공휴일·결근으로 설명될 때만 허용)
                for w in inner:
                    for x in pattern - wk_wds[w]:
                        dd = w + timedelta(days=(x - w.weekday()) % 7)
                        if not (dd in hol_kind or dd in absents or dd.isoformat() in rules.KNOWN_HOLIDAYS):
                            pattern = None
                            break
                    if pattern is None or wk_wds[w] - pattern:
                        pattern = None
                        break
            if pattern:
                est_week = min(len(pattern) * daily, 2400)
                est_note = (f"근무 패턴(주 {len(pattern)}일 {'·'.join(WEEKDAY_KO[x] for x in sorted(pattern, key=lambda x: (x - wsd) % 7))}, "
                            f"1일 {fmt_min(daily)})으로 추정한 주 소정근로시간")
    first_w = week_start_of(ss[0].day, wsd)
    last_w = max(wk_tot)
    head_partial = False
    if len(wk_tot) >= 2:
        if p0 and first_w < p0 and not any(s_.day < p0 for s_ in ss):
            head_partial = True   # 기간이 주 중간에 시작하고 앞 달 기록이 없음
        elif p0 is None and pattern and any((x - wsd) % 7 < (ss[0].day.weekday() - wsd) % 7 for x in pattern):
            head_partial = True   # 기록이 패턴상 근무 요일보다 늦게 시작
    tail_cut = len(wk_tot) >= 2 and ((p1 is None and ss[-1].day < last_w + timedelta(days=6)) or (p1 and last_w + timedelta(days=6) > p1))
    core_tot = [v for w, v in wk_tot.items() if not (head_partial and w == first_w) and not (tail_cut and w == last_w)] or list(wk_tot.values())
    ultra_short = False
    if cw is not None:
        ultra_short = cw < 15
    elif est_week is not None:
        ultra_short = est_week < 900
    elif len(wk_tot) >= 2:
        ultra_short = sum(core_tot) / len(core_tot) < 900
    ultra_note = None
    if ultra_short and hol_kind:
        why = (f"계약 주 {cw:g}시간" if cw is not None else
               (f"{est_note} {fmt_min(int(est_week))}" if est_week is not None else f"기록상 주 평균 {fmt_min(int(sum(core_tot) / len(core_tot)))}"))
        ultra_note = (f"{why}으로 주 15시간 미만(초단시간)이라 근로기준법 제55조(휴일)가 적용되지 않습니다(제18조 제3항). "
                      f"휴일({', '.join(d.isoformat() for d in sorted(hol_kind))})의 유급휴일 수당과 휴일근로 가산 없이 일한 시간만 계산했습니다.")
        hol_kind = {}
    hol_dates = set(hol_kind)
    sched = None
    if scheduled_days:
        sched = set()
        for x in scheduled_days:
            v = DAY_MAP.get(str(x).strip().lower())
            if v is None:
                raise InputError(f"scheduled_days 의 '{x}' 를 읽을 수 없습니다. 'mon'~'sun' 또는 '월'~'일'로 넣어 주세요.")
            sched.add(v)
    sched_inferred = False

    def year_mw(y: int) -> int:
        return rules.min_wage(int(year) if year else y)

    daily_thr = 480
    short_time_daily = False
    if big and cd is not None and cd * 60 < 480:
        daily_thr = int(round(cd * 60))
        short_time_daily = True
    weekly_thr = 2400
    short_time_weekly = False
    if big and cw is not None and cw * 60 < 2400:
        weekly_thr = int(round(cw * 60))
        short_time_weekly = True

    # 근무를 달력 날짜(0~24시)로 나눠 휴일 여부를 정한다. 일 단위 연장은 근무를 시작한 날(근로일) 기준.
    def split(sh: Shift) -> tuple[int, int]:
        """(휴일 근로 분, 휴일 아닌 근로 분)"""
        segs = [(sh.start, min(sh.end, 1440), sh.day), (1440, sh.end, sh.day + timedelta(days=1))] if sh.end > 1440 else [(sh.start, sh.end, sh.day)]
        mins = []
        for a0, a1, d in segs:
            m = max(0, a1 - a0)
            if sh.breaks:
                m -= sum(overlap(a0, a1, b0, b1) for b0, b1 in sh.breaks)
            mins.append([m, d])
        if not sh.breaks:  # 휴게 시각을 모르면 앞 구간에서 먼저 뺀다
            left = sh.break_min
            for x in mins:
                t = min(left, x[0]); x[0] -= t; left -= t
        hol = sum(m for m, d in mins if d in hol_dates)
        hol_sched = sum(m for m, d in mins if d in hol_dates and hol_kind[d] != "weekly")
        return hol, sum(m for m, _ in mins) - hol, hol_sched

    by_day: dict[date, list[Shift]] = defaultdict(list)
    for s_ in ss:
        by_day[s_.day].append(s_)

    yb = defaultdict(lambda: defaultdict(int))  # 연도별 가중 분(최저임금 부족액 계산용)
    weeks: dict[date, dict] = {}
    for d, lst in sorted(by_day.items()):
        wk = week_start_of(d, wsd)
        W = weeks.setdefault(wk, dict(worked=0, nonhol=0, night=0, ot_daily=0, hol8=0, hol_over8=0,
                                      paid_worked=0, paid_night=0, paid_ot_daily=0, paid_hol8=0, paid_hol_over8=0,
                                      paid_nonhol_after_daily=0, days=[], context_only=0, last_day=d, hol_sched=0, ph=0))
        in_period = (p0 is None or d >= p0)
        worked = sum(x.worked for x in lst)
        night = sum(x.night for x in lst)
        hol = nonhol = hsched = 0
        for x in lst:
            h_, n_, hs_ = split(x)
            hol += h_; nonhol += n_; hsched += hs_
        h8, ho = min(hol, 480), max(0, hol - 480)
        excess = max(0, worked - (480 if hol else daily_thr))
        otd = min(nonhol, max(0, excess - ho)) if hol else max(0, nonhol - daily_thr)
        W["worked"] += worked; W["night"] += night; W["days"].append(d); W["last_day"] = d
        W["hol8"] += h8; W["hol_over8"] += ho
        W["nonhol"] += nonhol; W["ot_daily"] += otd; W["hol_sched"] += hsched
        if in_period:
            W["paid_worked"] += worked; W["paid_night"] += night
            W["paid_hol8"] += h8; W["paid_hol_over8"] += ho
            W["paid_ot_daily"] += otd
            W["paid_nonhol_after_daily"] += nonhol - otd
            y = yb[d.year]
            y["base"] += worked; y["night"] += night if big else 0
            y["hol8"] += h8 if big else 0; y["holo"] += ho if big else 0
            y["ot"] += otd if big else 0
        else:
            W["context_only"] += worked

    # 유급휴일 수당: 근로자의날(모든 사업장)·공휴일(5명 이상, 근로기준법 제55조 제2항)이 소정근로일이거나 그날 일했으면
    # 1일 소정근로시간분을 일한 임금과 별도로 준다(시급제 기준).
    notes: list[str] = []
    if ultra_note:
        notes.append(ultra_note)
    lo_d = p0 or ss[0].day
    hi_d = p1 or ss[-1].day
    if p1 is None:  # 기간 끝을 안 주면 마지막 근무 주에 선언된 휴일(예: 12/24 근무 후 12/25 공휴일)까지 본다
        lw = week_start_of(ss[-1].day, wsd)
        hi_d = max([hi_d] + [d for d in hol_kind if week_start_of(d, wsd) == lw])
    day_worked = {d: sum(x.worked for x in lst) for d, lst in by_day.items()}
    ph_rows = []
    ph_total = 0
    off_hols = [d for d, k in hol_kind.items() if k != "weekly" and lo_d <= d <= hi_d and d not in day_worked]
    if sched is None and off_hols and cw is not None and cd:
        # 계약 주 시간 / 1일 시간 = 주 근무일 수. 일한 요일 + 쉰 휴일 요일이 그 수와 맞으면 근무 요일로 본다.
        n_days = cw / cd
        guess = {d.weekday() for d in day_worked} | {d.weekday() for d in off_hols}
        if abs(n_days - round(n_days)) < 1e-9 and len(guess) == int(round(n_days)):
            sched, sched_inferred = guess, True
            notes.append(f"계약 주 {cw:g}시간 / 1일 {cd:g}시간 = 주 {int(round(n_days))}일이고 근무 기록과 휴일 요일이 맞아, 원래 근무 요일을 "
                         + "·".join(WEEKDAY_KO[x] for x in sorted(guess)) + "요일로 추정했습니다. 다르면 scheduled_days 를 넣어 주세요.")
    if sched is None and off_hols:
        # 근무 요일을 안 알려 주면 기록에서 추정: 근무가 있는 주의 절반 이상에서 일한 요일
        wk_days: dict[date, set[int]] = defaultdict(set)
        for d in day_worked:
            wk_days[week_start_of(d, wsd)].add(d.weekday())
        if len(wk_days) >= 2:
            cnt = defaultdict(int)
            for v in wk_days.values():
                for x in v:
                    cnt[x] += 1
            guess = {x for x, c in cnt.items() if c * 2 >= len(wk_days)}
            if guess:
                sched, sched_inferred = guess, True
                notes.append("원래 근무 요일을 근무 기록에서 " + "·".join(WEEKDAY_KO[x] for x in sorted(guess))
                             + "요일로 추정해 쉬는 공휴일·근로자의날 유급휴일을 판정했습니다. 다르면 scheduled_days 를 넣어 주세요.")
    plain_days = [x for x in day_worked if x not in hol_kind]
    for d, k in sorted(hol_kind.items()):
        if k == "weekly" or not (lo_d <= d <= hi_d):
            continue
        if k == "public" and not big:
            if d in day_worked:
                notes.append(f"{d} 공휴일: 상시 4명 이하 사업장은 공휴일 유급휴일(근로기준법 제55조 제2항)이 적용되지 않아 일한 시간만 계산했습니다.")
            continue
        worked_that = d in day_worked
        sched_day = sched is not None and d.weekday() in sched
        if not worked_that and not sched_day:
            if sched is None:
                notes.append(f"{d} {KIND_KO[k]}: 원래 일하는 요일이었다면 유급휴일 수당이 붙습니다. scheduled_days(근무 요일)를 넣으면 계산합니다.")
            continue
        if cd is not None:
            mins, how = int(round(min(cd, 8) * 60)), f"1일 소정근로시간 {min(cd, 8):g}시간"
        elif cw is not None and sched:
            mins, how = int(round(min(cw / len(sched), 8) * 60)), f"주 {cw:g}시간 / 근무 {len(sched)}일"
        elif len(plain_days) >= 2:
            avg_d = int(round(sum(day_worked[x] for x in plain_days) / len(plain_days)))
            mins, how = min(avg_d, 480), f"1일 소정근로시간을 몰라 휴일이 아닌 근무일 {len(plain_days)}일의 평균 근로시간으로 계산"
        else:
            warnings.append(f"{d} {KIND_KO[k]}: 1일 소정근로시간을 몰라 유급휴일 수당을 넣지 않았습니다. contract_daily_hours 를 알려 주면 계산합니다.")
            continue
        wk_ = week_start_of(d, wsd)
        if wk_ in weeks:
            weeks[wk_]["ph"] += mins
            if not worked_that:
                weeks[wk_]["hol_sched"] += mins
        ph_total += mins
        ph_rows.append({"date": d.isoformat(), "kind": KIND_KO[k], "worked_that_day": worked_that, "hours": hours(mins),
                        "amount": won(wage * mins / 60), "basis": how})
        yb[d.year]["base"] += mins

    # 계약 소정근로시간을 모르면, 주마다 시간이 다를 때 정산 기간의 주 평균(결근 주·이월 주 제외)을 소정근로시간으로 본다
    # (근로기준법 제18조 제3항의 4주 평균 취지, 고용노동부 불규칙 근무 산정 방식).
    # 기간 끝(period_end)을 안 주고 기록이 주 중간에 끝나면 그 마지막 주는 '미완료 주'다. 주가 둘 이상이면
    # 미완료 주는 주 평균에서 빼고, 그 주 자체도 15시간 미만이면 주휴를 판정하지 않는다(뒤 근무가 더 있을 수 있음).
    last_wk = max(weeks) if weeks else None
    tail_open = (p1 is None and last_wk is not None and len(weeks) >= 2 and ss[-1].day < last_wk + timedelta(days=6))

    def _week_open(wk: date) -> bool:
        we_ = wk + timedelta(days=6)
        if tail_open and wk == last_wk:
            return False
        if head_partial and wk == first_w:
            return False
        if any(wk <= a_ <= we_ for a_ in absents):
            return False
        return not (p1 and we_ > p1)
    eval_weeks = [w for w in weeks if _week_open(w)]
    vals = [weeks[w]["nonhol"] + weeks[w]["hol_sched"] for w in eval_weeks]
    varying = bool(vals) and (max(vals) - min(vals) >= 60)
    avg_all = int(round(sum(vals) / len(vals))) if vals else None

    week_rows = []
    tot = defaultdict(int)
    amt = defaultdict(D)
    carried = []
    for wk in sorted(weeks):
        W = weeks[wk]
        we = wk + timedelta(days=6)
        ot_weekly_all = max(0, (W["nonhol"] - W["ot_daily"]) - weekly_thr)
        ot_weekly_paid = min(ot_weekly_all, W["paid_nonhol_after_daily"])
        ot_paid = (W["paid_ot_daily"] + ot_weekly_paid) if big else 0
        if big:
            yb[W["last_day"].year]["ot"] += ot_weekly_paid
        if cw is not None:
            basis, basis_note = min(cw * 60, 2400), "계약 주 소정근로시간"
        elif head_partial and wk == first_w:
            basis = min(W["nonhol"] + W["hol_sched"], 2400)
            basis_note = "이 주 기록된 근로시간(주 앞부분 기록이 없어 주 평균에서 뺌)"
            if est_week is not None and basis >= 900:
                basis, basis_note = est_week, est_note + "(이 주 앞부분 출근 여부는 확인 필요)"
        elif tail_open and wk == last_wk:
            basis = min(W["nonhol"] + W["hol_sched"], 2400)
            basis_note = "이 주 근로시간(기록이 주 중간에 끝나 주 평균에서 뺌)"
        elif est_week is not None:
            basis, basis_note = est_week, est_note
        elif varying and avg_all is not None:
            basis = min(avg_all, 2400)
            basis_note = f"정산 기간 주 평균 근로시간({len(vals)}주 평균, 주마다 시간이 달라 제18조 제3항의 4주 평균 취지로 적용, 계약 소정근로시간을 알면 그 값을 넣으세요)"
        else:
            basis = min(W["nonhol"] + W["hol_sched"], 2400)
            basis_note = "이 주 근로시간(계약 소정근로시간을 몰라 대신 사용)"
        wa_status, wa_reason, wa_min = "paid", "", 0
        absent_in_week = sorted(a for a in absents if wk <= a <= we)
        if absent_in_week:
            wa_status = "not_eligible"
            wa_reason = f"소정근로일 결근({', '.join(a.isoformat() for a in absent_in_week)})이 있어 이 주는 개근이 아닙니다(근로기준법 제55조, 시행령 제30조)."
        elif p1 and we > p1:
            if final_settlement:
                wa_status, wa_reason = "not_eligible", f"퇴사로 이 주({wk}~{we})의 근로관계가 1주 동안 유지되지 않아 주휴가 생기지 않습니다."
            else:
                wa_status, wa_reason = "carried_over", f"이 주는 {we}에 끝나 정산 기간({p1}) 밖입니다. 다음 정산 때 주휴를 판정합니다."
        elif tail_open and wk == last_wk and cw is None and basis < 900:
            wa_status, wa_reason = "carried_over", (f"기록이 {ss[-1].day}에 끝나 이 주({wk}~{we}) 근무가 더 있을 수 있어 주휴를 판정하지 않았습니다. "
                                                    "정산 기간이 여기서 끝나면 period_end 를, 퇴사면 final_settlement 를 넣어 주세요.")
        elif head_partial and wk == first_w and cw is None and basis < 900:
            wa_status = "not_eligible"
            wa_reason = (f"확인 필요: {wk}~{we} 주는 {ss[0].day} 이전 근무 기록이 없어 기록된 {fmt_min(int(basis))}만 보았습니다. "
                         "앞 달(이전) 근무를 함께 넣고 period_start 를 지정하면 이 주 주휴를 다시 판정합니다.")
            warnings.append(f"{wk}~{we} 주는 앞부분 근무 기록이 없어 주휴를 판정하지 못했습니다. 이전 근무를 넣어 다시 계산해 주세요.")
        elif basis < 900:
            wa_status = "not_eligible"
            wa_reason = f"{basis_note} {fmt_min(int(basis))}이 15시간 미만이라 주휴수당이 없습니다(근로기준법 제18조 제3항)."
        if wa_status == "paid":
            wa_min = int(round(basis * 8 / 40))
            wa_reason = f"{basis_note} {fmt_min(int(basis))} 기준, 주휴시간 = {hours(int(basis)):g}/40 x 8 = {fmt_min(wa_min)}"
            if cw is None and W["nonhol"] < 900 <= basis:
                wa_reason += f". 이 주만 보면 {fmt_min(W['nonhol'])}이지만 주 평균이 15시간 이상이라 주휴 대상입니다"
            if p0 and wk < p0 and W["context_only"] == 0:
                warnings.append(f"{wk}~{we} 주는 정산 기간 시작 전 날짜가 포함되어 있는데 그 날짜의 근무 기록이 없습니다. 앞 달 근무까지 넣어야 주휴 판정이 정확합니다.")
            yb[W["last_day"].year]["wa"] += wa_min
        elif wa_status == "carried_over":
            carried.append(f"{wk}~{we}")
        if cw is not None and wa_status == "paid" and W["context_only"] == 0:
            done_min = W["nonhol"] + W["hol_sched"]
            hol_off_in_week = [d for d, k in hol_kind.items() if k != "weekly" and wk <= d <= we and d not in by_day]
            if done_min < cw * 60 - 60 and hol_off_in_week:
                wa_reason += f". 이 주에는 쉰 휴일({', '.join(d.isoformat() for d in hol_off_in_week)})이 있어 계약보다 적은 근로시간은 결근으로 보지 않았습니다"
            elif done_min < cw * 60 - 60:
                wa_reason += f". 확인 필요: 이 주 근로 {fmt_min(done_min)}이 계약 {cw:g}시간보다 적습니다. 결근한 날이 있었다면 absent_dates 에 넣어 주세요(결근 주는 주휴 없음)"
                warnings.append(f"{wk}~{we}: 근로 {fmt_min(done_min)}이 계약 주 {cw:g}시간보다 적습니다. 결근이 있었는지 확인해 주세요(결근 주는 주휴수당 없음).")
        base = wage * (W["paid_worked"]) / 60
        wa_amt = wage * wa_min / 60
        ot_amt = wage * D("0.5") * ot_paid / 60
        night_amt = (wage * D("0.5") * W["paid_night"] / 60) if big else D(0)
        hol_amt = (wage * D("0.5") * W["paid_hol8"] / 60 + wage * W["paid_hol_over8"] / 60) if big else D(0)
        row = {
            "week": f"{wk.isoformat()}~{we.isoformat()}",
            "work_days": len([d for d in W["days"] if p0 is None or d >= p0]),
            "worked": fmt_min(W["paid_worked"]),
            "worked_hours": hours(W["paid_worked"]),
            "weekly_allowance": {"status": wa_status, "hours": hours(wa_min), "amount": won(wa_amt), "reason": wa_reason},
            "overtime_hours": hours(ot_paid),
            "night_hours": hours(W["paid_night"]),
            "holiday_hours": hours(W["paid_hol8"] + W["paid_hol_over8"]),
            "subtotal": won(base) + won(wa_amt) + won(ot_amt) + won(night_amt) + won(hol_amt) + won(wage * W["ph"] / 60),
        }
        if W["ph"]:
            row["paid_holiday_hours"] = hours(W["ph"])
        if W["context_only"]:
            row["context_hours"] = hours(W["context_only"])
            row["note"] = f"정산 기간 전 근무 {fmt_min(W['context_only'])}은 주휴·주 연장 판정에만 쓰고 이번 금액에는 넣지 않았습니다."
        week_rows.append(row)
        tot["worked"] += W["paid_worked"]; tot["night"] += W["paid_night"]; tot["ot"] += ot_paid
        tot["hol8"] += W["paid_hol8"]; tot["hol_over8"] += W["paid_hol_over8"]; tot["wa"] += wa_min
        amt["base"] += D(won(base)); amt["wa"] += D(won(wa_amt)); amt["ot"] += D(won(ot_amt))
        amt["night"] += D(won(night_amt)); amt["hol"] += D(won(hol_amt))
        wk_total = W["nonhol"] + W["hol8"] + W["hol_over8"]
        if big and wk_total > 52 * 60:
            warnings.append(f"{row['week']} 주 근로시간이 {fmt_min(wk_total)}로 1주 52시간 한도를 넘습니다(근로기준법 제53조).")

    amt["ph"] = D(sum(r_["amount"] for r_ in ph_rows))
    gross = sum(int(v) for v in amt.values())
    items = [
        {"item": "기본급", "amount": int(amt["base"]), "calc": f"{fmt_min(tot['worked'])} x {fmt_won(won(wage))}"},
        {"item": "주휴수당", "amount": int(amt["wa"]), "calc": f"주휴시간 합계 {fmt_min(tot['wa'])} x {fmt_won(won(wage))}"},
    ]
    if ph_rows:
        items.append({"item": "유급휴일 수당(공휴일·근로자의날)", "amount": int(amt["ph"]),
                      "calc": " + ".join(f"{r_['date']} {r_['kind']} {r_['hours']:g}시간" for r_ in ph_rows) + f" x {fmt_won(won(wage))}"})
    if big:
        lbl = "연장근로 가산(50%)"
        if short_time_daily or short_time_weekly:
            lbl = "연장·소정근로시간 초과 가산(50%)"
        items += [
            {"item": lbl, "amount": int(amt["ot"]), "calc": f"{fmt_min(tot['ot'])} x {fmt_won(won(wage))} x 0.5"},
            {"item": "야간근로 가산(50%, 22~06시)", "amount": int(amt["night"]), "calc": f"{fmt_min(tot['night'])} x {fmt_won(won(wage))} x 0.5"},
            {"item": "휴일근로 가산(8시간 이내 50%, 초과 100%)", "amount": int(amt["hol"]),
             "calc": f"{fmt_min(tot['hol8'])} x 0.5 + {fmt_min(tot['hol_over8'])} x 1.0 (시급 {fmt_won(won(wage))})"},
        ]
    else:
        premium_like = tot["night"] or tot["hol8"] or tot["hol_over8"] or any(max(0, sum(x.worked for x in v) - 480) for v in by_day.values())
        if premium_like:
            warnings.append("상시 4명 이하 사업장이라 연장·야간·휴일 가산수당(근로기준법 제56조)은 법적 의무가 아니어서 넣지 않았습니다. 실제 근로시간만큼의 기본급과 주휴수당은 지급 대상입니다.")

    years = sorted(yb) or [ss[0].day.year]
    yr = int(year) if year else years[0]
    mw = year_mw(yr)
    result = {
        "summary": "",
        "period": {"from": (p0 or ss[0].day).isoformat(), "to": (p1 or ss[-1].day).isoformat()},
        "conditions": {
            "hourly_wage": won(wage), "workplace_size": "상시 5명 이상" if big else "상시 4명 이하",
            "year": yr if (year or len(years) == 1) else years, "minimum_wage": mw if (year or len(years) == 1) else {y: year_mw(y) for y in years},
            "contract_weekly_hours": cw, "contract_daily_hours": cd,
            "week": "월~일" if wsd == 0 else ("일~토" if wsd == 6 else "토~금"),
            **({"holiday_dates": sorted(h.isoformat() for h in hol_dates)} if hol_dates else {}),
        },
        "gross_pay": gross,
        "items": items,
        "hours": {"worked": hours(tot["worked"]), "weekly_allowance": hours(tot["wa"]), "overtime": hours(tot["ot"]) if big else 0,
                  "night": hours(tot["night"]), "holiday": hours(tot["hol8"] + tot["hol_over8"])},
        "weeks": week_rows,
        "warnings": warnings,
        "notes": notes,
    }
    if ph_rows and cw is None and len(wk_tot) < 2:
        notes.append("근무 기록이 한 주뿐이라 주 15시간 이상인지 알 수 없습니다. 주 15시간 미만(초단시간)이면 유급휴일 수당과 휴일 가산이 없으니 contract_weekly_hours 로 확인해 주세요.")
    if ph_rows:
        result["paid_holidays"] = ph_rows
        result["paid_holiday_basis"] = ("시급제(일급제) 근로자는 유급휴일 임금이 시급에 들어 있지 않아, 유급휴일에는 1일 소정근로시간분을 따로 받습니다. "
                                        "그날 일했다면 근로 임금(기본급에 포함)과 5명 이상 사업장의 휴일근로 가산 50%가 더해집니다"
                                        "(근로자의날 제정에 관한 법률, 근로기준법 제55·56조, 고용노동부 근로자의날 안내: 시급제 근로자가 근로자의날 일하면 통상임금의 250%, 4명 이하 200%). "
                                        "월급제는 월급에 유급휴일분이 들어 있어 이 항목 대신 일한 임금·가산만 더합니다.")
    # 최저임금: 근무일의 연도별로 확인(year 를 넣으면 그 연도로 통일)
    short = D(0)
    bad = []
    for y in years:
        m = year_mw(y)
        if wage < m:
            Y = yb[y]
            weighted = D(Y["base"] + Y["wa"] + Y["holo"]) + D("0.5") * (Y["ot"] + Y["night"] + Y["hol8"])
            short += (m - wage) * weighted / 60
            bad.append(f"{int(year) if year else y}년 최저임금 {fmt_won(m)}보다 {fmt_won(m - won(wage))} 적습니다")
            worst = m
    if bad:
        result["minimum_wage_check"] = {
            "ok": False, "hourly_wage": won(wage), "minimum_wage": worst,
            "message": f"시급 {fmt_won(won(wage))}은 " + ", ".join(bad) + "(최저임금법 제6조).",
            "shortfall": won(short),
            "shortfall_calc": "부족액 = (최저임금 - 시급) x (근로시간 + 주휴시간 + 가산시간 x 가산율)",
        }
    else:
        result["minimum_wage_check"] = {"ok": True, "hourly_wage": won(wage), "minimum_wage": mw,
                                        "message": "시급이 " + "·".join(f"{y}년" for y in ([yr] if year else years)) + " 최저임금 이상입니다."}
    if carried:
        result["carried_over_weeks"] = carried
    if already_paid is not None:
        try:
            paid = int(already_paid)
        except Exception:
            raise InputError("already_paid(이미 받은/지급한 금액)는 원 단위 정수로 넣어 주세요.")
        if paid < 0:
            raise InputError("already_paid(이미 받은/지급한 금액)는 0 이상이어야 합니다.")
        diff = gross - paid
        result["paid_check"] = {
            "already_paid": paid, "calculated": gross, "difference": diff,
            "message": (f"계산액이 지급액보다 {fmt_won(diff)} 많습니다. 덜 받은 돈일 수 있습니다." if diff > 0 else
                        (f"지급액이 계산액보다 {fmt_won(-diff)} 많습니다." if diff < 0 else "지급액과 계산액이 같습니다.")),
        }
        if diff > 0:
            from itertools import combinations
            parts = [(k, int(v)) for k, v in (("주휴수당", amt["wa"]), ("연장 가산", amt["ot"]), ("야간 가산", amt["night"]),
                                               ("휴일 가산", amt["hol"]), ("유급휴일 수당", amt["ph"])) if int(v) > 0]
            tol = max(100, diff // 200)
            best = None
            for n in range(1, len(parts) + 1):
                for combo in combinations(parts, n):
                    gap = abs(diff - sum(v for _, v in combo))
                    if gap <= tol and (best is None or gap < best[0]):
                        best = (gap, combo)
                if best:
                    break
            if best:
                names = " + ".join(f"{k} {fmt_won(v)}" for k, v in best[1])
                result["paid_check"]["likely_missing"] = [k for k, _ in best[1]]
                result["paid_check"]["likely_cause"] = f"차액이 {names} 합계와 같습니다. 이 항목이 빠졌을 가능성이 큽니다."
            elif abs(paid - int(amt["base"])) <= tol:
                result["paid_check"]["likely_cause"] = "받은 금액이 기본급(근로시간 x 시급)과 거의 같습니다. 주휴수당·유급휴일 수당·가산수당이 빠졌을 수 있습니다."
        if not result["minimum_wage_check"]["ok"]:
            sh = result["minimum_wage_check"]["shortfall"]
            pc = result["paid_check"]
            pc["minimum_wage_shortfall"] = sh
            pc["total_underpaid"] = max(diff, 0) + sh
            pc["message"] += (f" 시급이 최저임금보다 낮아 최저임금 부족액 {fmt_won(sh)}도 받아야 합니다. "
                              f"합하면 덜 받은 돈은 {fmt_won(pc['total_underpaid'])}입니다(위 계산액은 약속한 시급 기준).")
    if p0 is None and p1 is None:
        last = ss[-1].day
        we = week_start_of(last, wsd) + timedelta(days=6)
        if last < we and week_rows and week_rows[-1]["weekly_allowance"]["status"] != "paid":
            warnings.append(f"마지막 주는 {last}에 기록이 끝납니다. 월 단위 정산이라면 period_end 를 넣으면 주휴를 다음 정산으로 넘깁니다.")
    if big:
        rest_wd = (wsd - 1) % 7
        sundays = sorted({x.day for x in ss if x.day.weekday() == rest_wd and x.day not in hol_kind})
        if sundays:
            warnings.append(f"{WEEKDAY_KO[rest_wd]}요일 근무({', '.join(d.isoformat() for d in sundays)})가 있습니다. 그날이 주휴일이었다면 holidays 에 kind='weekly' 로 넣어야 휴일 가산(50%)이 붙습니다. 주휴일이 다른 요일이면 무시하세요.")
        if not any(k != "weekly" for k in hol_kind.values()) and not all(y in rules.KNOWN_HOLIDAY_YEARS for y in range(lo_d.year, hi_d.year + 1)):
            notes.append("정산 기간에 공휴일·근로자의날이 있었다면 holidays 로 알려 주세요. 5명 이상 사업장은 쉬는 공휴일도 원래 근무일이면 유급입니다.")
    # 알려진 공휴일 표로 빠진 휴일 경고(자동 반영은 하지 않음: 사업장마다 쉬었는지·근무일인지가 다름)
    if True:
        cur = lo_d
        missing = []
        while cur <= hi_d:
            nm = rules.KNOWN_HOLIDAYS.get(cur.isoformat())
            if nm and cur not in hol_kind and (big or "근로자의날" in nm or "노동절" in nm):
                missing.append(f"{cur.isoformat()}({WEEKDAY_KO[cur.weekday()]}) {nm}")
            cur += timedelta(days=1)
        if missing:
            warnings.append("정산 기간에 공휴일이 있는데 holidays 에 없습니다: " + ", ".join(missing[:8])
                            + (f" 외 {len(missing) - 8}일" if len(missing) > 8 else "")
                            + (" (초단시간이면 유급휴일·휴일 가산은 해당 없음)" if ultra_short else "")
                            + ". 쉬었거나 일했다면 holidays 에 넣어 다시 계산해 주세요(원래 근무일이면 유급휴일 수당, 일했으면 휴일 가산이 붙을 수 있음).")
    s = [f"{result['period']['from']}~{result['period']['to']} 총 {fmt_min(tot['worked'])} 근무, 계산 급여 {fmt_won(gross)}"]
    s.append(f"(기본급 {fmt_won(int(amt['base']))} + 주휴수당 {fmt_won(int(amt['wa']))}"
             + (f" + 유급휴일 수당 {fmt_won(int(amt['ph']))}" if ph_rows else "")
             + (f" + 가산 {fmt_won(int(amt['ot'] + amt['night'] + amt['hol']))}" if big else "") + ")")
    if "paid_check" in result and "total_underpaid" in result["paid_check"] and result["paid_check"]["total_underpaid"] > max(result["paid_check"]["difference"], 0):
        s.append(f"최저임금 미달분까지 덜 받은 돈 {fmt_won(result['paid_check']['total_underpaid'])}")
    elif "paid_check" in result and result["paid_check"]["difference"] > 0:
        s.append(f"지급액보다 {fmt_won(result['paid_check']['difference'])} 많음")
        if result["paid_check"].get("likely_missing"):
            s.append("(" + ", ".join(result["paid_check"]["likely_missing"]) + " 누락 추정)")
    if not result["minimum_wage_check"]["ok"]:
        s.append("최저임금 미달")
    result["summary"] = " ".join(s)
    result["legal_basis"] = ["근로기준법 제50·55·56조, 시행령 제30조", "최저임금법 제6조"] + (
        ["기간제및단시간근로자법 제6조 제3항"] if (short_time_daily or short_time_weekly) else [])
    result["rules_checked_on"] = rules.CHECKED_ON
    result["disclaimer"] = rules.DISCLAIMER
    return result


# ---------------------------------------------------------------- 주휴수당 빠른 계산
def weekly_allowance(weekly_hours: float, hourly_wage: int, perfect_attendance: bool = True,
                     year: int | None = None) -> dict:
    try:
        h = D(str(weekly_hours))
        wage = D(str(hourly_wage))
    except Exception:
        raise InputError("weekly_hours 와 hourly_wage 는 숫자로 넣어 주세요.")
    if h <= 0 or h > 52:
        raise InputError("weekly_hours(주 소정근로시간)는 0보다 크고 52 이하로 넣어 주세요. 0시간이면 주휴수당도 없습니다.")
    yr = int(year) if year else 2026
    mw = rules.min_wage(yr)
    basis = min(h, D(40))
    out = {"weekly_hours": float(h), "hourly_wage": won(wage), "year": yr}
    if h < 15:
        out.update(eligible=False, amount=0, hours=0,
                   reason=f"주 소정근로시간 {h:g}시간은 15시간 미만이라 주휴수당이 없습니다(근로기준법 제18조 제3항).",
                   tip=f"주 15시간이 되면 주휴 3시간({fmt_won(won(wage * 3))})이 생깁니다.")
    elif not perfect_attendance:
        out.update(eligible=False, amount=0, hours=0,
                   reason="그 주 소정근로일에 결근이 있으면 주휴수당이 없습니다(지각·조퇴는 결근이 아님). 근로기준법 제55조, 시행령 제30조.")
    else:
        hh = basis / 40 * 8
        out.update(eligible=True, hours=float(hh.quantize(D("0.01"))), amount=won(wage * hh),
                   reason=f"주휴시간 = min({float(h):g}, 40)/40 x 8 = {float(hh):g}시간, 주휴수당 = {float(hh):g}시간 x {fmt_won(won(wage))}")
        out["weekly_total_with_allowance"] = won(wage * h) + won(wage * hh)
        out["effective_hourly_with_allowance"] = won(wage * (h + hh) / h)
    out["minimum_wage_ok"] = wage >= mw
    if wage < mw:
        out["minimum_wage_message"] = f"시급이 {yr}년 최저임금 {fmt_won(mw)}보다 적습니다."
        if out.get("eligible"):
            hh = basis / 40 * 8
            out["amount_at_minimum_wage"] = won(D(mw) * hh)
            out["minimum_wage_message"] += (f" 시급은 최저임금 이상이어야 하므로 주휴수당도 최저임금 기준 {fmt_won(won(D(mw) * hh))}"
                                            f"(주휴 포함 주급 {fmt_won(won(D(mw) * h) + won(D(mw) * hh))}) 이상이어야 합니다.")
    out["disclaimer"] = rules.DISCLAIMER
    return out


# ---------------------------------------------------------------- 최저임금
def monthly_paid_hours(weekly_hours: D) -> int:
    wa = (min(weekly_hours, D(40)) / 40 * 8) if weekly_hours >= 15 else D(0)
    return int(((weekly_hours + wa) * D(365) / D(7) / D(12)).quantize(D("1"), rounding=ROUND_HALF_UP))


def check_minimum_wage(year: int, hourly_wage: int | None = None, monthly_pay: int | None = None,
                       contract_weekly_hours: float | None = None) -> dict:
    yr = int(year)
    mw = rules.min_wage(yr)
    res: dict = {"year": yr, "minimum_wage": mw, "notice": rules.MINIMUM_WAGE[yr]["notice"]}
    if hourly_wage is not None and hourly_wage != "":
        w = int(hourly_wage)
        ok = w >= mw
        res["hourly"] = {"hourly_wage": w, "ok": ok, "shortfall_per_hour": max(0, mw - w),
                         "message": (f"시급 {fmt_won(w)}은 최저임금 이상입니다." if ok else
                                     f"시급 {fmt_won(w)}은 최저임금 {fmt_won(mw)}보다 시간당 {fmt_won(mw - w)} 적습니다.")}
        if contract_weekly_hours:
            mh = monthly_paid_hours(D(str(contract_weekly_hours)))
            res["hourly"]["monthly_paid_hours"] = mh
            res["hourly"]["monthly_shortfall"] = max(0, mw - w) * mh
    if monthly_pay is not None and monthly_pay != "":
        if not contract_weekly_hours:
            raise InputError("월급으로 최저임금을 확인하려면 contract_weekly_hours(주 소정근로시간)가 필요합니다.")
        h = D(str(contract_weekly_hours))
        mh = monthly_paid_hours(h)
        conv = D(int(monthly_pay)) / mh
        ok = conv >= mw
        res["monthly"] = {
            "monthly_pay": int(monthly_pay), "contract_weekly_hours": float(h), "monthly_paid_hours": mh,
            "hours_formula": f"(주 {h:g}시간 + 주휴 {(min(h, D(40)) / 40 * 8) if h >= 15 else 0:g}시간) x 365/7/12 = {mh}시간",
            "converted_hourly": float(conv.quantize(D("0.1"))), "ok": ok,
            "minimum_monthly": mw * mh,
            "monthly_shortfall": max(0, mw * mh - int(monthly_pay)),
            "hours_note": "월 환산 시간은 고용노동부 관행(주 40시간 = 209시간)처럼 소수점 첫째 자리에서 반올림한 값입니다. 환산 시급이 최저임금과 1% 이내로 가까우면 노동청 상담으로 확인하세요.",
            "message": (f"월 {fmt_won(int(monthly_pay))}을 {mh}시간으로 나눈 시급은 {conv.quantize(D('0.1')):,}원으로 최저임금 이상입니다." if ok else
                        f"월 {fmt_won(int(monthly_pay))}을 {mh}시간으로 나눈 시급은 {conv.quantize(D('0.1')):,}원으로 최저임금보다 낮습니다. "
                        f"최저 월급은 {fmt_won(mw * mh)}이라 {fmt_won(mw * mh - int(monthly_pay))} 모자랍니다."),
        }
    if "hourly" not in res and "monthly" not in res:
        raise InputError("hourly_wage(시급) 또는 monthly_pay(월급)+contract_weekly_hours 중 하나는 넣어 주세요.")
    res["note"] = ("2024년부터 매월 주는 정기상여금과 식대·교통비 같은 현금 복리후생비는 비과세 여부와 관계없이 전액 최저임금에 포함됩니다"
                   "(최저임금법 제6조 제4항). 연장·야간·휴일 가산수당은 포함되지 않습니다. 수습 감액(90%)은 이 계산에 넣지 않았습니다.")
    res["legal_basis"] = ["최저임금법 제6조", "최저임금법 시행령 제5조"]
    res["disclaimer"] = rules.DISCLAIMER
    return res


# ---------------------------------------------------------------- 공제 비교
def compare_deductions(gross_monthly_pay: int, year: int, month: int = 12, monthly_hours: float | None = None) -> dict:
    g = int(gross_monthly_pay)
    if g <= 0:
        raise InputError("gross_monthly_pay(세전 월 급여)는 0보다 커야 합니다.")
    if not 1 <= int(month) <= 12:
        raise InputError("month 는 1~12 로 넣어 주세요.")
    yr = int(year)
    r = rules.insurance(yr)
    on = date(yr, int(month), 1)
    lo, hi = rules.pension_base_limits(on)
    # 3.3%
    tax = floor10(D(g) * D("0.03"))
    small = tax < 1000
    if small:
        tax = 0
    local = floor10(D(tax) * D("0.1"))
    a_total = tax + local
    # 4대보험
    # 공단은 사업장 전체 보험료(근로자+사업주)를 10원 미만 절사해 산정하고 근로자는 절반을 부담한다.
    pbase = min(max((g // 1000) * 1000, lo), hi)
    pension = int(D(floor10(D(pbase) * r["pension"] * 2)) / 2)
    health_total = floor10(D(g) * r["health"] * 2)
    health = int(D(health_total) / 2)
    ltc = int(D(floor10(D(health_total) * r["ltc_ratio"])) / 2)
    emp = floor10(D(g) * r["employment"])
    b_total = pension + health + ltc + emp
    res = {
        "gross_monthly_pay": g, "year": yr, "month": int(month),
        "freelancer_3_3": {
            "income_tax_3pct": tax, "local_tax_0_3pct": local, "total": a_total, "net": g - a_total,
            "note": ("원천징수세액이 1천원 미만이라 떼지 않습니다(소득세법 제86조 소액부징수)." if small else
                     "사업소득 원천징수. 다음 해 5월 종합소득세 신고로 정산합니다."),
        },
        "four_insurances_employee_share": {
            "national_pension": pension, "pension_base": pbase,
            "pension_rate": f"{r['pension'] * 100:g}%",
            "health": health, "health_rate": f"{r['health'] * 100:g}%",
            "long_term_care": ltc, "long_term_care_rate": r["ltc_label"],
            "employment": emp, "employment_rate": f"{r['employment'] * 100:g}%",
            "total": b_total, "net": g - b_total,
            "note": "근로소득세(간이세액표)는 넣지 않았습니다. 월 급여가 낮으면 0원인 경우가 많습니다. 실제 고지액은 공단 보수월액 기준이라 수십 원 차이가 날 수 있습니다.",
        },
        "difference": b_total - a_total,
        "summary": (f"세전 {fmt_won(g)} 기준 3.3% 공제는 {fmt_won(a_total)}(실수령 {fmt_won(g - a_total)}), "
                    f"4대보험 근로자 부담은 {fmt_won(b_total)}(실수령 {fmt_won(g - b_total)})입니다."),
        "points": [
            "3.3%는 프리랜서(사업소득) 방식입니다. 출퇴근 시간·장소가 정해지고 지시를 받으면 근로자로 보아 4대보험 대상입니다.",
            "4대보험은 사업주도 같은 수준(산재보험은 사업주 전액)을 내고, 실업급여·건강보험 혜택이 생깁니다.",
            "4대보험 미가입 상태에서 3.3%만 떼면 실업급여를 받을 수 없을 수 있습니다.",
        ],
    }
    if r["employment_note"]:
        res["four_insurances_employee_share"]["employment_note"] = r["employment_note"]
    if pbase != (g // 1000) * 1000:
        res["four_insurances_employee_share"]["pension_note"] = f"국민연금 기준소득월액 하한 {fmt_won(lo)}·상한 {fmt_won(hi)}을 적용했습니다."
    mw_y = rules.MINIMUM_WAGE.get(yr, {}).get("hourly")
    if (monthly_hours is None or monthly_hours == "") and mw_y and g < 60 * mw_y:
        fi = res["four_insurances_employee_share"]
        fi.update(applicable=False, net_if_applicable=fi["net"], total_if_applicable=fi["total"], net=g, total=0, net_if_not_applicable=g)
        res["difference"] = 0 - a_total
        res["coverage_note"] = (f"월 급여 {fmt_won(g)}은 최저임금으로 60시간 일한 금액({fmt_won(60 * mw_y)})보다 적어 월 60시간 미만 근로로 보입니다. "
                                "원칙적으로 국민연금·건강보험·고용보험 적용 제외(공제 0원)이고 가입할 때의 공제액은 total_if_applicable 에 참고로 적었습니다. 실제 시간을 monthly_hours 로 넣으면 다시 판정합니다.")
        res["summary"] = (f"세전 {fmt_won(g)} 기준 3.3% 공제는 {fmt_won(a_total)}(실수령 {fmt_won(g - a_total)})입니다. "
                          f"월 60시간 미만으로 보여 4대보험은 원칙적으로 적용 제외(공제 0원)입니다.")
    elif (monthly_hours is None or monthly_hours == "") and g < lo:
        res["coverage_note"] = (f"월 급여가 국민연금 기준소득월액 하한({fmt_won(lo)})보다 적어 단시간 근로일 가능성이 큽니다. "
                                "월 60시간 미만이면 4대보험은 원칙적으로 적용 제외(공제 0원)이니 monthly_hours 를 넣어 확인하세요.")
    if monthly_hours is not None and monthly_hours != "":
        mh = float(monthly_hours)
        if mh < 60:
            fi = res["four_insurances_employee_share"]
            fi.update(applicable=False, net_if_applicable=fi["net"], total_if_applicable=fi["total"], net=g, total=0, net_if_not_applicable=g)
            res["difference"] = 0 - a_total
            res["coverage_note"] = (f"월 근로시간 {mh:g}시간은 60시간 미만이라 원칙적으로 국민연금·건강보험·고용보험 적용 제외입니다"
                                    "(3개월 이상 계속 근로 등 예외 있음). 이 경우 4대보험 공제는 0원이고 가입할 때의 공제액은 total_if_applicable 에 참고로 적었습니다. 산재보험은 근로시간과 관계없이 적용됩니다.")
            res["summary"] = (f"세전 {fmt_won(g)} 기준 3.3% 공제는 {fmt_won(a_total)}(실수령 {fmt_won(g - a_total)})입니다. "
                              f"월 {mh:g}시간이라 4대보험은 원칙적으로 적용 제외(공제 0원, 실수령 {fmt_won(g)})이고, 가입한다면 근로자 부담은 {fmt_won(b_total)}입니다.")
        else:
            res["four_insurances_employee_share"]["applicable"] = True
            res["coverage_note"] = f"월 근로시간 {mh:g}시간은 60시간 이상이라 4대보험 가입 대상입니다(근로자인 경우)."
    res["legal_basis"] = ["소득세법 제129조·제86조", "국민연금법 제88조", "국민건강보험법 시행령 제44조", "노인장기요양보험법 시행령 제4조", "고용보험료징수법 시행령 제12조"]
    res["disclaimer"] = rules.DISCLAIMER
    return res


# ---------------------------------------------------------------- 근무 기록 점검
def check_shifts(shifts: list[dict], week_starts_on: str = "mon") -> dict:
    ss = parse_shifts(shifts)
    wsd = WEEKDAY_MAP.get(str(week_starts_on).strip().lower(), 0)
    rows = []
    weeks: dict[date, int] = defaultdict(int)
    for s in ss:
        rows.append({"no": s.idx, "shift": s.label(), "break": fmt_min(s.break_min), "worked": fmt_min(s.worked),
                     "worked_hours": hours(s.worked), "night_hours": hours(s.night),
                     "holiday": s.is_holiday, **({"note": s.note} if s.note else {})})
        weeks[week_start_of(s.day, wsd)] += s.worked
    wk = [{"week": f"{w}~{w + timedelta(days=6)}", "worked": fmt_min(m), "worked_hours": hours(m),
           "weekly_allowance_threshold": "주 15시간 이상" if m >= 900 else "주 15시간 미만"} for w, m in sorted(weeks.items())]
    total = sum(s.worked for s in ss)
    sw = shift_warnings(ss)
    overl = [w for w in sw if w.startswith("근무 시간이 겹칩니다")]
    res = {
        "ok": not overl, "count": len(ss), "total_worked": fmt_min(total), "total_hours": hours(total),
        "total_night_hours": hours(sum(s.night for s in ss)),
        "shifts": rows[:62], "weeks": wk, "warnings": sw[:30],
        "next_step": ("겹친 근무를 고쳐야 calculate_pay 로 계산할 수 있습니다." if overl else
                      "이 기록으로 calculate_pay 를 부르면 주휴수당·가산수당까지 계산합니다."),
    }
    if len(rows) > 62:
        res["shifts_note"] = f"근무 {len(rows)}건 중 앞 62건만 표시했습니다(주별 합계는 전체 기준)."
    return res
