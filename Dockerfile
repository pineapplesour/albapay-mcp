FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY albapay ./albapay
# 외부 전송 없음: fastmcp 업데이트 확인·OpenTelemetry 끔, 서버 프로세스는 egress_guard 로 루프백 밖 연결 차단
ENV PORT=8000 HOST=0.0.0.0 FASTMCP_CHECK_FOR_UPDATES=off FASTMCP_TELEMETRY_MODE=off PYTHONDONTWRITEBYTECODE=1
RUN useradd --system --no-create-home albapay
USER albapay
EXPOSE 8000
CMD ["python", "-m", "albapay.server"]
