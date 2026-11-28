FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY albapay ./albapay
ENV PORT=8080 HOST=0.0.0.0
EXPOSE 8080
CMD ["python", "-m", "albapay.server"]
