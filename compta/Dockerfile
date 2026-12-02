FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 TZ=Europe/Paris
RUN apt-get update && apt-get install -y --no-install-recommends tzdata && rm -rf /var/lib/apt/lists/* \
    && useradd -m -u 1000 compta
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app app
COPY create_user.py .
RUN mkdir -p /srv/data && chown -R compta /srv
USER compta
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers", "--forwarded-allow-ips", "*"]
