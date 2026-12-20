FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOME=/tmp \
    MEAL_MODE=demo LANGSMITH_TRACING=false LANGCHAIN_TRACING_V2=false \
    OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
WORKDIR /app
COPY requirements.txt ./
RUN python -m pip install --disable-pip-version-check --no-cache-dir --only-binary=:all: -r requirements.txt \
    && python -m pip check
# 固定非特权身份。空额度卷首次创建时继承这个目录的权限。
RUN mkdir -p /app/.demo-data /app/deploy/secrets \
    && chown 10001:10001 /app/.demo-data && chmod 700 /app/.demo-data
COPY app.py ./
COPY .streamlit/config.toml .streamlit/config.toml
COPY yican/ yican/
USER 10001:10001
HEALTHCHECK --interval=15s --timeout=5s --start-period=35s --retries=4 \
    CMD ["python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8501/_stcore/health',timeout=3).read()"]
CMD ["python","-m","streamlit","run","app.py","--server.address=0.0.0.0","--server.port=8501","--server.fileWatcherType=none","--server.disconnectedSessionTTL=60","--server.maxMessageSize=12","--server.enableCORS=true","--server.enableXsrfProtection=true","--client.toolbarMode=minimal","--client.showErrorDetails=none","--logger.level=error"]
