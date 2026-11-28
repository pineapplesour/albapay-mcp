"""카카오톡에 붙여 넣을 짧은 급여 명세·요청 문안 (템플릿, LLM 없음)."""
from __future__ import annotations

from .calc import fmt_won


def render(result: dict, audience: str = "worker_request", worker_name: str = "", workplace: str = "") -> dict:
    a = str(audience).strip().lower()
    if a not in ("worker_request", "employer_statement"):
        a = "worker_request"
    period = f"{result['period']['from']} ~ {result['period']['to']}"
    lines_items = [f"- {it['item']}: {fmt_won(it['amount'])}" for it in result["items"] if it["amount"] or it["item"] in ("기본급", "주휴수당")]
    wa_weeks = [w for w in result["weeks"] if w["weekly_allowance"]["status"] == "paid"]
    pc = result.get("paid_check")
    name = (worker_name or "").strip()[:10]
    place = (workplace or "").strip()[:20]
    if a == "employer_statement":
        head = f"[급여 명세] {place + ' ' if place else ''}{name + '님 ' if name else ''}{period}"
        body = [head, f"근무 {result['hours']['worked']:g}시간 / 시급 {fmt_won(result['conditions']['hourly_wage'])}", *lines_items,
                f"합계(세전): {fmt_won(result['gross_pay'])}"]
        if pc and pc["difference"] > 0:
            body.append(f"이미 지급한 {fmt_won(pc['already_paid'])} 외에 {fmt_won(pc.get('total_underpaid', pc['difference']))}을 추가로 지급합니다.")
        elif pc and pc["difference"] < 0:
            body.append(f"이미 지급한 {fmt_won(pc['already_paid'])}이 계산 합계보다 {fmt_won(-pc['difference'])} 많습니다.")
        if wa_weeks:
            body.append(f"주휴수당은 주 15시간 이상 개근한 {len(wa_weeks)}주에 대해 넣었습니다.")
        for w in result["weeks"]:
            st = w["weekly_allowance"]
            if st["status"] == "not_eligible" and "결근" in st["reason"]:
                d = st["reason"].split("결근(")[1].split(")")[0]
                body.append(f"{w['week'][5:10].replace('-', '/')} 주는 {d.replace('2026-', '').replace('2027-', '')} 결근으로 주휴수당이 없습니다.")
            elif st["status"] == "carried_over":
                body.append(f"{w['week'][5:10].replace('-', '/')} 주 주휴수당은 다음 정산 때 드립니다.")
        body.append("공제(3.3% 또는 4대보험)는 별도로 안내드립니다.")
    else:
        head = f"사장님 안녕하세요{', ' + name + '입니다' if name else ''}. {period} 급여를 근무 기록으로 다시 계산해 보았습니다."
        body = [head, f"근무 {result['hours']['worked']:g}시간 / 시급 {fmt_won(result['conditions']['hourly_wage'])}", *lines_items,
                f"계산 합계(세전): {fmt_won(result['gross_pay'])}"]
        if pc and pc.get("total_underpaid", 0) > max(pc["difference"], 0):
            body.append(f"받은 금액 {fmt_won(pc['already_paid'])}과 계산 합계의 차이 {fmt_won(max(pc['difference'], 0))}에 "
                        f"최저임금 부족액 {fmt_won(pc['minimum_wage_shortfall'])}을 더하면 {fmt_won(pc['total_underpaid'])}입니다.")
            body.append("혹시 제가 잘못 계산한 부분이 있으면 알려 주시고, 맞다면 다음 급여 때 함께 정산해 주실 수 있을까요? 감사합니다.")
        elif pc and pc["difference"] > 0:
            body.append(f"받은 금액 {fmt_won(pc['already_paid'])}과 {fmt_won(pc['difference'])} 차이가 있습니다.")
            if pc.get("likely_missing"):
                body.append(f"{', '.join(pc['likely_missing'])} 부분이 빠진 것 같습니다.")
            body.append("혹시 제가 잘못 계산한 부분이 있으면 알려 주시고, 맞다면 다음 급여 때 함께 정산해 주실 수 있을까요? 감사합니다.")
        elif pc and pc["difference"] == 0:
            body.append("받은 금액과 계산 금액이 맞습니다. 확인 감사합니다.")
        elif pc and pc["difference"] < 0:
            body.append(f"받은 금액 {fmt_won(pc['already_paid'])}이 계산 합계보다 {fmt_won(-pc['difference'])} 많습니다. 덜 받은 돈은 없습니다.")
        else:
            body.append("확인 부탁드립니다. 감사합니다.")
    if not result["minimum_wage_check"]["ok"]:
        body.append(f"참고: {result['minimum_wage_check']['message']}")
    body.append("(계산: 알바 급여 정산기, 근로기준법 기준 참고용)")
    text = "\n".join(body)
    return {"audience": a, "text": text, "chars": len(text), "gross_pay": result["gross_pay"],
            "difference": pc["difference"] if pc else None,
            **({"total_underpaid": pc["total_underpaid"]} if pc and "total_underpaid" in pc else {})}
