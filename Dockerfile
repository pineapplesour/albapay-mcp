FROM python:3.12-slim
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY albapay ./albapay
ENV PORT=8000 HOST=0.0.0.0
EXPOSE 8000
CMD ["python", "-m", "albapay.server"]
