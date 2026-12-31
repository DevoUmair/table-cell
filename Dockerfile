# One image for the API and the agent. The compose file picks the command.
FROM python:3.12-slim
RUN pip install --no-cache-dir uv==0.14.0
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PATH=/app/.venv/bin:$PATH HF_HOME=/models
WORKDIR /app
RUN useradd --create-home app && mkdir /models && chown app /models

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY README.md ./
COPY src ./src
COPY config ./config
RUN uv sync --frozen --no-dev --no-editable

USER app
CMD ["tablecall", "api", "--host", "0.0.0.0"]
