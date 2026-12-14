FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    DB_PATH=/data/listings.db \
    WEB_HOST=0.0.0.0 \
    WEB_PORT=8090

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd --system --create-home radar \
    && mkdir -p /data \
    && chown -R radar:radar /data /app

USER radar
VOLUME ["/data"]
EXPOSE 8090

CMD ["python", "main.py", "--serve"]
