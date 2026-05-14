# vast_mcp — дизайн MCP сервера для управления Vast.ai

**Дата:** 2026-05-14
**Статус:** утверждён, готов к плану реализации

## Цель

MCP сервер, дающий агенту (Claude) набор инструментов для управления уже арендованными инстансами на Vast.ai: запуск/остановка/destroy, заливка файлов, запуск ноутбуков и скриптов в фоне, получение результатов. Создание новых инстансов и мониторинг биллинга — вне scope.

## Контекст

- Только для агента — слэш-команд и CLI не предусмотрено.
- Пользователь работает обычно с одним инстансом за раз → MCP поддерживает понятие «активный инстанс», сохраняемое в локальной БД.
- Управление инстансами идёт через Vast REST API, файлы и команды — через системный `ssh`/`scp` с явным ключом.

## Архитектура

```
Claude (агент)
   │ MCP (stdio)
   ▼
vast_mcp сервер (Python, FastMCP)
   ├── vast_api.py    — httpx обёртка над Vast REST
   ├── ssh.py         — subprocess обёртка над ssh/scp CLI
   ├── jobs.py        — fire-and-forget через tmux + state.db
   ├── state.py       — SQLite (active_instance + jobs)
   ├── config.py      — загрузка .env
   └── server.py      — регистрация tools
              │              │
              ▼              ▼
       Vast.ai REST API   GPU instance (ssh/scp/tmux)
```

**Источники правды:**
- Список инстансов и их статусы → Vast API (по запросу).
- Логи и output jobs → файлы на инстансе (`~/workspace/<job_id>/`).
- Журнал jobs + active_instance → локальная `state.db` (SQLite, WAL).

**Поток «запустить ноутбук»:**
1. Агент → `run_notebook(local_path="train.ipynb")`
2. MCP читает active_instance_id → получает SSH-параметры через Vast API → SCP файла в `~/workspace/<job_id>/in.ipynb` → пишет запись в state.db → стартует tmux-сессию с papermill → возвращает `job_id`.
3. Позже агент → `get_job_status(job_id)` → MCP проверяет `tmux has-session` и `exit_code` файл → возвращает `running|completed|failed|unknown`.
4. Агент → `fetch_job_artifacts(job_id)` → MCP качает `out.ipynb` обратно.

## MCP Tools (17 штук)

**Инстансы:**
| tool | назначение |
|------|------------|
| `list_instances()` | список всех арендованных инстансов из Vast API |
| `set_active_instance(instance_id)` | сохранить активный инстанс в state.db |
| `get_active_instance()` | текущий активный + его статус |
| `start_instance(instance_id?)` | старт; ждёт до `running` (таймаут 60с) |
| `stop_instance(instance_id?)` | остановить (диск сохраняется) |
| `destroy_instance(instance_id)` | **требует явный id**, нельзя по active |

**Файлы:**
| tool | назначение |
|------|------------|
| `upload_file(local_path, remote_path?)` | SCP, по умолчанию в `~/workspace/<basename>` |
| `download_file(remote_path, local_path?)` | скачать с инстанса |
| `list_remote(remote_path="~/workspace")` | `ls -la` через SSH |

**Команды:**
| tool | назначение |
|------|------------|
| `exec(command, timeout=120)` | синхронный SSH, возвращает `{stdout, stderr, exit_code}`. Для быстрых вещей (`nvidia-smi`, `pip install`, `df -h`) |

**Jobs (fire-and-forget):**
| tool | назначение |
|------|------------|
| `run_background(command, label?)` | запуск в tmux, возвращает `{job_id}`. Универсально для долгих команд/скриптов |
| `run_notebook(local_path, params?)` | upload + `papermill in.ipynb out.ipynb` в tmux |
| `list_jobs(status?)` | jobs из state.db с фильтром по статусу |
| `get_job_status(job_id)` | `{status, started_at, finished_at?, exit_code?, runtime_sec}` |
| `get_job_output(job_id, tail_lines=200)` | tail stdout.log — защита от вброса мегабайт в контекст |
| `fetch_job_artifacts(job_id)` | скачать output .ipynb / именованные файлы |
| `kill_job(job_id)` | `tmux kill-session` |

Разделение `get_job_status` / `get_job_output` / `fetch_job_artifacts` намеренное: дешёвая проверка статуса не тянет лог.

## Состояние (SQLite)

```sql
CREATE TABLE active_instance (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    instance_id INTEGER NOT NULL,
    set_at TEXT NOT NULL
);

CREATE TABLE jobs (
    job_id         TEXT PRIMARY KEY,        -- uuid4
    instance_id    INTEGER NOT NULL,
    kind           TEXT NOT NULL,           -- 'notebook' | 'background'
    label          TEXT,
    command        TEXT NOT NULL,
    tmux_session   TEXT NOT NULL,           -- 'job_<uuid8>'
    remote_workdir TEXT NOT NULL,           -- ~/workspace/<job_id>/
    remote_input   TEXT,                    -- in.ipynb (для notebook)
    remote_output  TEXT,                    -- out.ipynb или stdout.log
    started_at     TEXT NOT NULL,
    finished_at    TEXT,
    exit_code      INTEGER,                 -- NULL пока running
    status         TEXT NOT NULL            -- running|completed|failed|unknown
);

CREATE INDEX idx_jobs_status ON jobs(status);
CREATE INDEX idx_jobs_instance ON jobs(instance_id);
```

Миграции — один файл `vast_mcp/migrations.sql`, идемпотентный, прогоняется при старте.

**Структура файлов на инстансе:**
```
~/workspace/<job_id>/
   ├── stdout.log     # stdout+stderr из tmux
   ├── exit_code      # echo $? > exit_code
   ├── in.ipynb       # для notebook
   └── out.ipynb      # papermill output
```

## SSH через системный CLI

`vast_mcp/ssh.py` — тонкая обёртка над `subprocess.run` для `ssh` и `scp`. Все вызовы:

```
ssh -i $VAST_SSH_KEY_PATH \
    -p <port> \
    -o StrictHostKeyChecking=no \
    -o UserKnownHostsFile=/dev/null \
    -o LogLevel=ERROR \
    root@<host> -- <command>
```

```
scp -i $VAST_SSH_KEY_PATH -P <port> \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null \
    <local> root@<host>:<remote>
```

- Команды на удалённой стороне формируются с `shlex.quote`.
- `StrictHostKeyChecking=no` — IP/хост Vast меняется при стоп/старт; решение задокументировано в коде.
- `VAST_SSH_KEY_PATH` — обязательная env var. При старте проверяется `os.access(R_OK)` и permissions `0o600`; иначе fail-fast с подсказкой `chmod 600`.

## Конфигурация

`.env` в корне проекта (или env vars из MCP-конфига клиента):

| переменная | обязательна | назначение |
|-----------|-------------|------------|
| `VAST_API_KEY` | да | ключ Vast REST API |
| `VAST_SSH_KEY_PATH` | да | путь к приватному SSH-ключу (perms 600) |
| `VAST_DEFAULT_INSTANCE_ID` | нет | начальный active_instance, если в state.db ещё пусто |

## Обработка ошибок

**Vast API:**
- 5xx/сеть → один retry с паузой 1с → потом MCP-error с текстом.
- 401/403 → понятная ошибка «check VAST_API_KEY», без retry.
- Идемпотентные операции (`start` уже running) → возвращают текущий статус, не ошибка.

**SSH:**
- После `start_instance` ждём sshd: poll TCP connect к `ssh_port` до 60с. Не успели → возвращаем ошибку «starting, retry later».
- Connection refused mid-op → один реконнект → fail с указанием instance_id и host.
- Unknown host key → принимаем (см. выше).

**Jobs:**
- `run_*` без active_instance → ошибка «call set_active_instance first».
- `run_*` если active не `running` → ошибка с подсказкой «call start_instance», автостарт **не** делаем.
- `get_job_status` несуществующий job_id → 404-стиль.
- Инстанс destroyed между запуском и проверкой → `status="unknown"`, запись в БД сохраняется.

**Файлы:**
- Нет локального файла → fail до SSH.
- Нет remote файла → ошибка от scp прокидывается как есть.
- Длинные логи → `get_job_output` всегда tail-ит (по умолчанию 200 строк).

**Конкурентность:**
- SQLite в WAL.
- Каждый tool создаёт свежий SSH-вызов (overhead ~100мс, приемлемо).

**Намеренно не обрабатываем:**
- Восстановление jobs после рестарта сервера — `state.db` персистентен, статус ленивый.
- Cleanup старых job-папок — на усмотрение агента через `exec("rm -rf ...")`.
- Multi-user сценарии.

## Тестирование

**Unit (основная масса, мок httpx + subprocess):**
- `vast_api.py`: URL, заголовки, парсинг, ретраи, 401.
- `ssh.py`: правильное формирование команд (`-i`, `-p`, экранирование).
- `jobs.py`: tmux-команда для papermill; интерпретация комбинаций `tmux has-session × exit_code` в `get_job_status`.
- `state.py`: CRUD jobs, идемпотентность миграций.

**Integration (опционально, ручной запуск):**
- `@pytest.mark.integration`, требует `VAST_API_KEY` и `VAST_TEST_INSTANCE_ID`.
- Полный e2e: `set_active_instance` → `exec("echo hi")` → `run_background("sleep 5 && echo done")` → poll → `get_job_output` содержит «done».
- **Никогда** не вызывает `destroy_instance`.

**Smoke MCP-протокола:**
- Старт сервера в subprocess → `tools/list` через stdio → проверка наличия всех 17 tools.

Стек: `pytest`, `pytest-asyncio`, `pytest-httpx`, `freezegun`.

## Что вне scope

- Поиск/аренда новых инстансов (`search`, `create`).
- Мониторинг биллинга, GPU/CPU utilization.
- UI любого вида (CLI, web).
- Поддержка нескольких MCP-клиентов одновременно с распределённым state.
