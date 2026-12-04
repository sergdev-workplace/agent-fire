FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Зависимости отдельным слоем — пересобираются только при изменении lock-файлов.
COPY requirements.txt requirements-dev.txt ./
RUN pip install -r requirements-dev.txt

COPY Dockerfile pyproject.toml README.md CHANGELOG.md run_tests.sh ./
COPY src ./src
COPY tests ./tests
COPY config ./config
COPY prompts ./prompts
COPY data/eval ./data/eval
# Заявки 1–11: на них тесты сверяют страховку кода с эталоном (run_tests.sh в контейнере).
COPY data/input.json ./data/input.json
RUN pip install --no-deps . && chmod +x run_tests.sh

# Ресурсы — по абсолютным путям: агент работает при любой рабочей папке (`docker run -w …`).
ENV REGULATION_PATH=/app/config/regulation.yaml \
    PROMPTS_DIR=/app/prompts \
    EVAL_CASES_PATH=/app/data/eval/cases.yaml

VOLUME ["/data"]

# Контракт: читает /data/input.json, пишет /data/output.json и журнал в /data/journal/.
# Процесс — от root: иначе в bind-mount /data на Linux может не хватить прав на запись.
# Коды выхода: 0 — готово; 2 — плохой вход/конфигурация; 3 — журнал не записан (см. cli.py).
ENTRYPOINT ["python", "-m", "fire_permit"]
CMD ["run", "--input", "/data/input.json", "--output", "/data/output.json", "--journal", "/data/journal"]
