# 알바 급여 정산기 (albapay) - 원격 MCP 서버

한국 근로기준법·최저임금법 기준으로 시급 알바의 급여(기본급, 주휴수당, 연장·야간·휴일 가산)를 계산하고,
덜 받은 돈·최저임금 미달을 찾아 주며, 3.3%와 4대보험 실수령액을 비교하고, 카카오톡 정산 문안을 만든다.

- 전송: MCP Streamable HTTP (`/mcp`, 프로토콜 2025-03-26 이상), 무상태(stateless), 인증 없음
- LLM 호출 없음(계산은 규칙 엔진), 외부 API 호출 없음, 저장소·DB 없음(입력은 저장하지 않음)
- 도구 7개: check_shifts, calculate_pay, check_weekly_allowance, check_minimum_wage, compare_deductions, write_pay_message, get_pay_rules
- **외부 전송 없음(코드로 강제)**: 서버 프로세스는 시작할 때 `albapay/egress_guard.py`가 소켓 계층을 막아 루프백(127.0.0.1, ::1) 밖으로 연결·UDP 전송·DNS 이름 풀이를 하지 못한다(끄는 스위치 없음). 호출 인자와 결과는 로그·파일에 남기지 않는다. 결과의 법령 주소는 출처 표시용 글자이며 서버가 접속하지 않는다. fastmcp 업데이트 확인·OpenTelemetry는 Dockerfile 환경 변수로 끄고, 컨테이너는 비루트 사용자로 돈다. 확인: `tests/test_egress_guard.py`
- 모든 응답 24,000자 이하(초과 시 목록을 줄이고 `*_truncated` 표시)

## 실행
```bash
pip install -r requirements.txt
PORT=8000 python -m albapay.server      # http://localhost:8000/mcp
# 또는
docker build -t albapay . && docker run -p 8000:8000 albapay
```
상태 확인: `GET /healthz` → `{"ok": true}`

## 테스트
```bash
pip install pytest httpx
python -m pytest -q tests                          # 골든 80건 + HTTP E2E 15건 (서버 자동 기동) + 외부 전송 차단 1건
ALBAPAY_URL=https://<배포주소>/mcp python -m pytest -q tests/test_e2e_http.py   # 배포본 점검
```

## 기준값
`albapay/rules.py` (확인일 2026-11-28): 최저임금 2025~2027, 4대보험 근로자 요율 2026·2027, 국민연금 기준소득월액 상·하한, 근거 조문.
