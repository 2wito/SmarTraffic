FROM python:3.13-slim AS build
WORKDIR /source
COPY pyproject.toml README.md ./
COPY src ./src
RUN python -m venv /app && /app/bin/pip install --no-cache-dir .

FROM python:3.13-slim
RUN useradd --system --uid 10001 --no-create-home traffic
COPY --from=build /app /app
ENV PATH=/app/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
USER 10001
EXPOSE 8000
ENTRYPOINT ["python", "-m", "smart_traffic"]
# The same image runs every service. See compose.yaml.
CMD ["dashboard"]
