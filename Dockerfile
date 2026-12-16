# syntax=docker/dockerfile:1

FROM python:3.12-slim AS builder
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
RUN pip install --no-cache-dir uv==0.13.13
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

FROM python:3.12-slim AS runtime
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"
# The bot needs no package installer and no setuid programs at run time.
RUN python -m pip uninstall --yes --root-user-action=ignore pip \
    && rm -rf /usr/local/lib/python3.12/ensurepip \
    && find / -xdev -type f -perm /6000 -exec chmod a-s {} +
RUN groupadd --system --gid 10001 puszek \
    && useradd --system --uid 10001 --gid puszek --no-create-home --shell /usr/sbin/nologin puszek
WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY alembic.ini ./
COPY bot ./bot
RUN mkdir -p /app/data && chown puszek:puszek /app/data
USER puszek
CMD ["sh", "-c", "python -m bot.tools.check_config && python -m alembic upgrade heads && exec python -m bot.main"]
