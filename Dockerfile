FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app ./app
COPY scripts ./scripts
RUN mkdir -p /srv/data && useradd -r -u 1001 mv && chown -R mv /srv
USER mv
EXPOSE 8000
# one worker: the enforcement loop must run exactly once
# The app reads X-Forwarded-* itself and only from MV_TRUSTED_PROXIES. Don't add --forwarded-allow-ips "*":
# visitors could then fake their address and get around the login lockout.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
