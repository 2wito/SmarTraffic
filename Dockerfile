FROM python:3.13-slim AS build
WORKDIR /source
COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m venv /app && /app/bin/pip install --no-cache-dir .

FROM python:3.13-slim
RUN useradd --system --uid 10001 --no-create-home traffic
COPY --from=build /app /app
ENV PATH=/app/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import urllib.request as r; r.urlopen('http://127.0.0.1:8000/api/health', timeout=4)"]
ENTRYPOINT ["python", "-m", "smart_traffic"]
# Only the container listens on all addresses. The published port decides who gets in.
CMD ["serve", "--host", "0.0.0.0"]
