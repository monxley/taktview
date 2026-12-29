[English](README.md) · **Русский**

# Taktview

**Настолько просто, что справится даже пятилетний ребёнок.**

Taktview следит за рабочими местами: занятость, простой, собранные комплекты, время такта и вход в опасную зону. Всё остаётся на вашей машине. Видео с камеры не сохраняется, пока вы явно не включите опциональную запись.

Версия пакета: **0.6.0**.

![Демонстрация Taktview](docs/taktview-demo.gif)

Полный разбор: [docs/taktview-demo.mp4](docs/taktview-demo.mp4)

## Установка

```bash
pipx install taktview
```

или:

```bash
pip install taktview
```

Консольная команда `taktview` запускает панель. Укажите конфиг через `TAKTVIEW_CONFIG` или запустите команду из каталога, где есть `config.yaml` либо `config.example.yaml`.

## Быстрый старт (около 2 минут)

Linux или macOS:

```bash
./install.sh
```

Windows PowerShell:

```powershell
.\install.ps1
```

Или через Docker:

```bash
docker compose up --build
```

Затем:

1. Откройте [http://localhost:8000](http://localhost:8000).
2. Войдите с одноразовым именем пользователя `AdminTakt` и уникальным паролем из `data/initial-admin.txt`. Интерактивный терминал также печатает этот пароль; службы systemd и другие non-TTY процессы его не печатают.
3. Задайте свой пароль.
4. Оставьте встроенное демо или в мастере Setup выберите камеру, отметьте стол и опасный проход.
5. Смотрите живую панель, время такта и счётчик коробок.

У каждой установки свой случайный первый пароль. Общего пароля по умолчанию в этом репозитории нет.

Если Docker нет, `./install.sh --local` использует окружение Python.

Локальный запуск на Python по умолчанию слушает `127.0.0.1`. Образ Docker задаёт `TAKTVIEW_HOST=0.0.0.0`, чтобы опубликованные порты контейнера оставались доступны; если интерфейс выходит за пределы хоста, поставьте перед этим bind TLS reverse proxy.

## Конфиденциальность заложена в архитектуру

- Нет распознавания лиц и нет хранения биометрии.
- По умолчанию `privacy_mode: true`. Сырые кадры остаются в RAM для инференса и снимков зон по запросу.
- Такт рабочего места можно оценивать по кинетической энергии оптического потока внутри ROI. Хранится только скалярный ряд \(E(t)=\sum\|\mathbf{v}\|^2\); поля потока и силуэты сразу отбрасываются.
- Сохраняются обезличенные события зон и счётчики объектов.
- Опциональная запись **выключена по умолчанию** (`recording.enabled: false`, `recording.mode: off`). На панели показано `Recording OFF — no video stored`, пока оператор её не включит.
- Опциональная дифференциальная приватность \((\varepsilon,\delta)\) зашумляет сводки смены и зон до того, как они покидают edge-узел.
- Экспортированные пакеты агрегатов сцепляются в локальный Merkle-журнал BLAKE3.

## Опциональная запись

Запись включается явно. Оставляйте её выключенной, пока площадке не нужны сохранённые клипы.

- Режимы: `off`, `event` (буфер до и после событий зоны), `continuous` (сегментированные клипы).
- Сжатие можно переключать. Кодеки из allow-list: `h264`, `h265`, `mjpeg`, `copy`. Taktview вызывает системный `ffmpeg` с фиксированным списком аргументов.
- **Замечание о лицензии:** сам Taktview остаётся Apache-2.0. `libx264` / `libx265` распространяются под GPL и **не** входят в поставку. Используйте тот кодировщик, который даёт установленный `ffmpeg` (`libopenh264`, `mjpeg`, `libvpx-vp9` или дистрибутивный `ffmpeg`, где x264 уже есть). Если `h264` нет, Taktview переходит на `mjpeg`, когда этот кодировщик доступен.
- Звук выключен, пока вы явно его не включите. Звук цеха никогда не пишется скрытно.
- По сроку хранения сначала удаляются самые старые клипы, когда превышены `max_age_hours` или `max_disk_mb`.
- Опциональное шифрование AES-256-GCM пишет файлы `.tktv.enc`. 32-байтовый ключ берётся из `TAKTVIEW_RECORDING_KEY` (base64 или hex) или из `data/recording-key.bin` (режим `0600`). Ключ никогда не хранится в `config.yaml`. **Сохраните ключ надёжно** — без него зашифрованные клипы нельзя восстановить.
- Воспроизведение и скачивание расшифровывают данные в памяти для аутентифицированной сессии. Пути ограничены каталогом `data/`.

## Безопасность

- Вход нужен для панели, превью камер, настройки, загрузок, экспорта CSV и `/metrics`.
- `/api/health` возвращает только `{"status":"ok"}`.
- Локальный запуск по умолчанию слушает `127.0.0.1` (`TAKTVIEW_HOST`). Образ Docker задаёт `TAKTVIEW_HOST=0.0.0.0`, чтобы опубликованные порты контейнера продолжали работать.
- Используйте HTTPS через reverse proxy вроде Caddy или Nginx, если открываете Taktview не только с `localhost`. Bind вне loopback (`0.0.0.0`, `::` или LAN IP) отдаёт обычный HTTP и пишет предупреждение в лог; TLS reverse proxy нужен, чтобы защитить учётные данные администратора и cookie сессии.
- Опциональный токен автоматизации: задайте `TAKTVIEW_API_TOKEN` длиной не меньше 32 символов и отправляйте `Authorization: Bearer ...`.
- Для headless-развёртывания можно задать `TAKTVIEW_ADMIN_USER` и `TAKTVIEW_ADMIN_PASS` (от 12 символов). Если они заданы до первого запуска, сгенерированный файл пароля не используется.
- За TLS задайте `TAKTVIEW_COOKIE_SECURE=1`, чтобы cookie сессии использовали префикс `__Host-`.
- Пароли камер хранятся в `data/camera-secrets.json` с режимом `0600` и никогда не возвращаются API.
- GitHub Actions CI задаёт верхнеуровневые `permissions: contents: read`.
- См. [SECURITY.md](SECURITY.md).

## Как это работает без живых обучающих данных

Taktview сделан для производственного потока, видимости такта и безопасности. Он не распознаёт лица и по умолчанию не хранит видео с камеры.

Из коробки демо-поток и mock-детектор не требуют своей обучающей съёмки. Для настоящей камеры можно позже взять опциональный ONNX-детектор Apache-2.0 для `person` и `cell phone` или базовый детектор движения на OpenCV, не собирая сначала обучающий набор под конкретный завод. Веса детектора в этот репозиторий не входят.

Подсчёт коробок и комплектов работает по загруженным эталонным фото объекта с одного или нескольких ракурсов. Сопоставитель по умолчанию — реализованный OpenCV descriptor matcher (признаки ORB, цвет HSV, соотношение сторон и проверка шаблона). Есть опциональный слот ONNX-эмбеддингов для Apache-2.0 энкодера, который даёт оператор; веса энкодера в этот репозиторий не входят.

v0.4.0 добавляет таймеры пребывания, HSV-детектор сигнальной колонны и проверку пустой зоны по эталону. Эти функции опираются на геометрию, цвет и эталоны, которые снимает оператор. Обучающие данные под конкретный завод им не нужны. Проверка на живой линии с реальной камерой и сигнальной колонной ещё не сделана.

## Что вы получаете

- Живые состояния станции: `active`, `idle`, `absent`, `phone`
- Оповещения о входе в опасную зону с cooldown
- Скользящее время такта и длительность последнего цикла в секундах
- Цветная лента смены
- Счётчик объектов по эталонным фото коробки или комплекта
- Редактор зон по снимку из RAM
- Таймеры зон пребывания для ворот, постов ОТК и ESD-ковриков, плюс отчёт смены в CSV и HTML
- Состояние сигнальной колонны по HSV ROI (`red` / `yellow` / `green` / `off`) и `taktview_machine_state`
- Проверка пустой зоны / 5S по эталонному снимку, который снял оператор
- Проверка лицензии модели и SHA-256 перед любой загрузкой ONNX
- Экспорт CSV и метрики Prometheus
- Спектральный такт, микропростои и аномалии фазы цикла по оптическому потоку ROI
- JSON-телеметрия на `/api/telemetry` и `/metrics.json`
- Опциональная вкладка записей с баннером конфиденциальности, retention и списком клипов

## Спектральный такт, дифференциальная приватность и журнал аудита

`src/taktview/spectral_takt.py` считает плотный (Farneback) или разреженный (Lucas-Kanade) оптический поток внутри полигона рабочего места, сводит его к кинетической энергии и по пику STFT находит основную гармонику такта. Микропростой — удержание низкой энергии после того, как цикл уже наблюдался. Аномалия фазы цикла срабатывает, когда интервал последних пиков энергии расходится с восстановленным тактом.

`src/taktview/dp.py` применяет механизм Лапласа или Гаусса, калиброванный по чувствительности, `epsilon` и `delta`. По умолчанию он выключен. Включите `differential_privacy.enabled` до того, как `/api/summary`, `/api/shift-report` или `/api/export/aggregates` покинут ячейку. Последовательный счётчик расходует заданный бюджет.

`src/taktview/audit_chain.py` хеширует каждый экспортированный пакет агрегатов в `data/audit-chain.jsonl`. Проверка:

```bash
taktview verify-chain --path data/audit-chain.jsonl
```

BLAKE3 берётся из опционального пакета `blake3` или из встроенной реализации на чистом Python. SHA-256 остаётся запасным вариантом.

### Кольцевой буфер в RAM и отладочное превью

Каждая камера держит последние кадры в кольцевом буфере фиксированной ёмкости в RAM (`edge.ring_buffer_frames`, по умолчанию `8`). Буфер никогда не пишет кадры на диск. Превью по запросу отдаются из этого кольца. `edge.debug_preview_blur: true` размывает превью гауссовым фильтром в памяти (`edge.debug_preview_blur_ksize`, по умолчанию `21`) до показа; размытие опционально и по умолчанию выключено.

### Телеметрия

Эндпоинты требуют аутентификации:

- `GET /metrics` — текстовая выдача Prometheus, включая число кадров в RAM, остаток privacy-бюджета и длину журнала аудита.
- `GET /api/telemetry` и `GET /metrics.json` — та же операционная картина в JSON: спектральный такт, заполненность кольца в RAM, бюджет дифференциальной приватности и проверка журнала аудита.
- `GET /api/spectral-takt` — восстановленный такт, микропростои и флаги фазы цикла по каждому рабочему месту.

### Edge-appliance

`deploy/taktview.service` — unit systemd для цехового устройства: непривилегированный пользователь `taktview`, `Type=notify`, `ProtectSystem=strict`, чтобы корень ОС оставался только для чтения, запись только в `/var/lib/taktview`, `Restart=on-watchdog` и `WatchdogSec=30`. Живой тик пайплайна отправляет `WATCHDOG=1`. Дерево приложения лежит в `/opt/taktview`. Подробности, включая чеклист read-only rootfs, — в [docs/edge-appliance.md](docs/edge-appliance.md). Ограничения монокулярной камеры описаны в [docs/cv-limits.md](docs/cv-limits.md).

## OEE станции, схемы webhook и регламент пилота

`src/taktview/oee.py` — калькулятор доступности станции и смены: плановое время производства, простой, внеплановые остановки, активное время, availability, MTBF/MTTR и агрегация смены. Нулевое плановое время возвращает availability `null`. Метрики остаются на уровне станции или смены. Живой API отдаёт `GET /api/oee?shift_id=`, на панели есть карточка доступности OEE. Окна смен задаются в `shifts` в `config.yaml`.

Контракты webhook JSON Schema Draft 2020-12 и примеры с заглушками лежат в `schemas/` для событий производства и простоя 1C, payload оповещений и задач Bitrix24 и сводок OEE смены MES/ERP. Подробности: [docs/integrations.md](docs/integrations.md). Этот репозиторий поставляет контракты; коннекторы 1C / Bitrix24 / MES остаются опциональными платными дополнениями.

[docs/pilot-runbook.md](docs/pilot-runbook.md) — чеклист 30-дневного непрерывного пилота для одной производственной зоны на N100 или Jetson Orin Nano Super: проверки установки, учёт аптайма, подпись мастера цеха по ложным срабатываниям, чеклист конфиденциальности 152-FZ и пустой шаблон акта приёмки. Живых заводских измерений там нет.

`scripts/training/` — локальный шлюз лицензии и конфига для опциональных экспортов СИЗ (`helmet`, `safety_vest`) и `forklift`. Он не обучает сеть, не скачивает веса и не загружает данные.

## Каталог эмбеддингов и сборщик с явным согласием

`taktview.part_catalog` — каталог эмбеддингов, не фотокаталог из `taktview.catalog`. Чтобы сопоставлять векторы SKU на живом счётчике, задайте `object_counter.backend: embedding`. `EmbeddingMatcher` заносит L2-нормализованные векторы по SKU и сопоставляет их косинусным сходством. `OnnxEmbeddingBackend` загружает ONNX-файл в стиле DINOv2 или MobileNet, который даёт оператор; весов энкодера здесь нет.

`LocalDatasetCollector` остаётся выключенным, пока оператор не задаст и `enabled=True`, и `acknowledged_local_only=True`. Запись идёт только в локальный каталог, удалённые URL отклоняются, метаданные хранятся нейтральным JSONL. Проверки приватности учитывают файлы сборщика `sample-*.bin`. Оцените размеченный манифест на 20–50 циклов через `scripts/eval_catalog.py`. Подробности: [docs/catalog.md](docs/catalog.md).


## Скриншоты

| Панель | Мастер Setup |
| --- | --- |
| ![Панель на компьютере](docs/screenshots/dashboard-desktop.png) | ![Мастер Setup](docs/screenshots/setup-wizard.png) |

| Счётчик объектов | Панель на телефоне |
| --- | --- |
| ![Счётчик объектов](docs/screenshots/object-counter.png) | ![Панель на телефоне](docs/screenshots/dashboard-mobile.png) |

| Запись выключена | Запись включена |
| --- | --- |
| ![Запись выключена](docs/screenshots/recordings-off.png) | ![Запись включена](docs/screenshots/recordings-on.png) |

## Open-Core

Ядро Apache-2.0 можно бесплатно запускать on-prem:

- 1–4 камеры
- Базовые зоны рабочего места и опасные зоны
- Веб-интерфейс, SQLite, CSV, Prometheus
- Оповещения Telegram / webhook
- Модули availability OEE станции и смены, JSON-схемы webhook и 30-дневный регламент пилота

Опциональные платные on-prem плагины и готовые коробки могут добавить коннекторы 1C / MES / ERP / Bitrix24, OEE по нескольким цехам, SSO / RBAC, обучение своих моделей и поддержку SLA. Эти дополнения не входят в этот репозиторий.

## Бэкенды детекции

Режим демо по умолчанию не требует скачивать модель. Для настоящей камеры позже можно взять ONNX-детектор Apache-2.0 (`rfdetr`, `dfine` или `rtdetr`). Подробности: [docs/models.md](docs/models.md).

**Не используйте Ultralytics YOLO и пакет `ultralytics`.** Они под AGPL-3.0. **Не включайте в поставку RF-DETR Atto / Femto / Pico / XL / 2XL** (PML 1.0). Загрузка ONNX завершается отказом, пока sidecar-манифест не зафиксирует разрешённую лицензию и совпадающий SHA-256. См. [docs/models.md](docs/models.md).

## Проверки для разработчика

```bash
pip install -e ".[dev]"
ruff check src tests
ruff format --check src tests
mypy src/taktview
pytest
```

Проверено на этой ревизии: `ruff check src tests`, `ruff format --check src tests` и `mypy src/taktview` прошли. Локальный `pytest` при доступном `ffmpeg` дал **203 passed**. Задача GitHub Actions `python` может пропустить `tests/test_recording.py::test_mock_continuous_recording_and_encrypted_download`, когда `ffmpeg` нет.

## Железо

Пилотные ячейки могут работать на мини-ПК Intel N100/N150. Более крупные ячейки могут использовать Jetson Orin Nano Super 8 GB или локальный GPU-сервер. Это классы развёртывания, а не измерения из этого репозитория. Синтетические цифры по нескольким камерам с бенчмарк-ВМ — в [docs/benchmarks.md](docs/benchmarks.md).

## Дорожная карта

СИЗ, падения, погрузчики и модели дефектов, обученные на заводе, могут появиться позже. Ядро Apache-2.0 остаётся local-first.

## Реальные примеры использования

Снято на встроенной синтетической демо-камере (`source: synthetic`) на `127.0.0.1`. `/metrics` и JSON API требуют сессию или bearer-токен, поэтому сначала войдите. Пароль администратора — тот, который вы задали после установки, либо `TAKTVIEW_ADMIN_PASS`, если вы его передали.

```sh
export TAKTVIEW_CONFIG=$PWD/config.yaml
taktview    # дашборд на http://127.0.0.1:8000

curl -s -c cookies.txt -H 'Content-Type: application/json' \
  -d '{"username":"AdminTakt","password":"<YOUR_ADMIN_PASSWORD>"}' \
  http://127.0.0.1:8000/api/auth/login
# {"ok":true,"must_change_password":false}
```

Для сборщика метрик задайте `TAKTVIEW_API_TOKEN=<YOUR_TOKEN_AT_LEAST_32_CHARS>` до запуска сервера и отправляйте `Authorization: Bearer <YOUR_TOKEN_AT_LEAST_32_CHARS>` вместо cookie. Старые маршруты `/api/...` остаются; `/api/v1/...` — та же поверхность. Живая панель может подписаться на `GET /api/v1/stream`.

### 1. STFT-такт по оптическому потоку в ROI рабочего места

`config.yaml` (значения по умолчанию из `config.example.yaml`):

```yaml
spectral_takt:
  enabled: true
  flow_mode: dense
  window: 256
  min_hz: 0.04
  max_hz: 1.5
  micro_stoppage_s: 1.5
  phase_tolerance: 0.35
```

ROI — это полигоны рабочих мест (`zone_type: workstation`). Когда окно заполнилось:

```sh
curl -s -b cookies.txt http://127.0.0.1:8000/api/v1/spectral-takt
```

```json
{
  "enabled": true,
  "stations": [
    {
      "station_id": "station-a",
      "kinetic_energy": 0.14916326105594635,
      "spectral_takt_s": 16.100427601797374,
      "peak_hz": 0.06211015165139867,
      "micro_stoppage": false,
      "phase_anomaly": true,
      "samples": 256,
      "last_peak_interval_s": 8.073853405580774
    },
    {
      "station_id": "station-b",
      "kinetic_energy": 0.19002960622310638,
      "spectral_takt_s": 15.759681681274857,
      "peak_hz": 0.06345305826755165,
      "micro_stoppage": false,
      "phase_anomaly": true,
      "samples": 256,
      "last_peak_interval_s": 8.073853405580774
    }
  ]
}
```

### 2. Выгрузить сводки смены с (ε, δ)-дифференциальной приватностью

Дифференциальная приватность по умолчанию выключена. Включите её до того, как сводки покинут ячейку:

```yaml
differential_privacy:
  enabled: true
  mechanism: gaussian
  epsilon: 1.0
  delta: 1.0e-5
  duration_sensitivity: 3600.0
  budget_epsilon: 8.0

audit_chain:
  enabled: true
  path: ""
```

```sh
curl -s -b cookies.txt http://127.0.0.1:8000/api/v1/export/aggregates
```

Числовые поля в выгрузке зашумлены, поэтому с дашбордом они не совпадут. Блоки приватности и аудита из этого ответа:

```json
{
  "differential_privacy": {
    "enabled": true,
    "mechanism": "gaussian",
    "epsilon": 1.0,
    "delta": 1e-05,
    "spent_epsilon": 3.0,
    "remaining_epsilon": 5.0
  },
  "audit": {
    "index": 1,
    "record_hash": "520bd171f3a14a1bb174a5d0ffbe17dac9c9922679a5acd21301060ece511133",
    "merkle_root": "e1f6e32b03530596dd9562b0ac7b887ecfcccf0ff0870b465d94fc624abc34a4",
    "algorithm": "blake3"
  }
}
```

```sh
curl -s -b cookies.txt http://127.0.0.1:8000/api/v1/shift-report
```

```json
"differential_privacy": {
  "enabled": true,
  "mechanism": "gaussian",
  "epsilon": 1.0,
  "delta": 1e-05,
  "spent_epsilon": 2.0,
  "remaining_epsilon": 6.0
}
```

Каждая выгрузка тратит `epsilon` из `budget_epsilon`.

### 3. Проверить BLAKE3 Merkle-журнал аудита

Каждая выгруженная пачка сводок добавляет одну запись в `data/audit-chain.jsonl`:

```json
{"index":0,"timestamp":"2026-12-25T19:20:07.150961+00:00","prev_hash":"0000000000000000000000000000000000000000000000000000000000000000","payload_hash":"18a3bda9b225af55bb37c41c07d9ffb802ca9bd7c896e09590d0113948b67d03","merkle_root":"18a3bda9b225af55bb37c41c07d9ffb802ca9bd7c896e09590d0113948b67d03","record_hash":"e330a34df67c4b514b6898164dbf2c9409e063dd4b8b3ac6f1925edb4e3a32fa","algorithm":"blake3","kind":"aggregates"}
```

```sh
taktview verify-chain --path data/audit-chain.jsonl
```

```json
{
  "algorithm": "blake3",
  "error": null,
  "head": "520bd171f3a14a1bb174a5d0ffbe17dac9c9922679a5acd21301060ece511133",
  "length": 2,
  "ok": true
}
```

Код выхода `0`. После правки одной записи:

```json
{
  "algorithm": "blake3",
  "error": "record hash mismatch at index 1",
  "head": "e330a34df67c4b514b6898164dbf2c9409e063dd4b8b3ac6f1925edb4e3a32fa",
  "length": 2,
  "ok": false
}
```

Код выхода `1`.

### 4. Снять Prometheus /metrics

```sh
curl -s -b cookies.txt http://127.0.0.1:8000/metrics | grep -E '^taktview_(spectral_takt_seconds|audit_chain_length|privacy_budget_remaining|camera_fps)'
```

```text
taktview_camera_fps{camera_id="cam-demo"} 3.8321502625975072
taktview_spectral_takt_seconds{station_id="station-a"} 15.688100750480992
taktview_spectral_takt_seconds{station_id="station-b"} 16.002647828149335
taktview_audit_chain_length 2.0
taktview_privacy_budget_remaining 5.0
```

Без сессии или bearer-токена эндпоинт отвечает `401`. Та же операционная картина доступна в JSON по `/api/telemetry` и `/metrics.json`.


## Лицензия

Apache License 2.0. См. [LICENSE](LICENSE).
