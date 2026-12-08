# Handoff — DeepSeek Meter (Hermes desktop plugin)

Обновлено: 2026-12-08. Версия плагина в работе: **1.2.0** (`2bbf74b`).

## Где что лежит

| Что | Путь |
|---|---|
| Репозиторий (git) | `C:\Users\Sam\projects\hermes-deepseek-meter` |
| GitHub | https://github.com/samieshmil-blip/hermes-deepseek-meter |
| Живая копия UI | `%LOCALAPPDATA%\hermes\desktop-plugins\deepseek-meter\plugin.js` |
| Живая копия бэкенда | `%LOCALAPPDATA%\hermes\plugins\deepseek-meter\dashboard\plugin_api.py` |
| Каталог (запись) | `plugin-catalog/deepseek-meter.yaml` в `NousResearch/hermes-agent` |
| PR в каталог (этот) | https://github.com/NousResearch/hermes-agent/pull/166162 — бамп на `2bbf74b` |
| PR в каталог (первый, смержен) | #157423 — v1.0.1 |
| Рабочая записка | `.hermes.md` (gitignored) |

Правки делаются в репозитории → копируются в живые пути → проверяются в окне приложения.

## Итог 2026-12-08

Что сделано по задачам пользователя:

1. **Курс валют с официального фида вместо константы.** Бэкенд: `_fx_fetch()` → `open.er-api.com/v6/latest/USD`, кэш 24 ч в памяти + снимок в `%HERMES_HOME%\plugins\deepseek-meter\data\fx.json`, обновление в daemon-потоке (`_fx_refresh_async`). Первая отрисовка берёт снимок с диска, сети не ждёт. Считаются `rate` (USD→CNY) и `cny_rub` (CNY→RUB из той же таблицы).
2. **Пустой курс — найденная причина.** Отложенный рестарт шлюза был `.cmd` с `timeout /t 20`: в консоль-less запуске (WMI) `timeout` завершает скрипт, `hermes gateway restart` не выполнялся, бэкенд оставался старым. Заменено на `ping -n 21 127.0.0.1 >nul`.
3. **Выбор валюты в настройках плагина.** `ctx.registerSettingsPage` → страница «DeepSeek Meter» в Settings → Plugins: основная валюта (CNY/USD/RUB) и справочная (RUB/CNY/USD/—), обе в `ctx.storage`, читаются в `atom` и применяются сразу.
4. **Окно «За 30 дней»** между «7 дней» и «Всего» (бэкенд: `last_30d`), у каждого периода своя цена запроса с подписью периода.
5. **Цветовой индикатор цены запроса**: точка чипа и пилюля, пороги $0.001 / $0.003 (зелёный/жёлтый/красный), ошибка по-прежнему перебивает цвет.
6. **Блок «Модели · сегодня»** перенесён под блок «Контекст», расширен до 6 строк, в подсказке — вход/выход и число запросов.
7. **Подсказки при наведении** с указанием периода, к которому относятся траты.
8. **Контекст после рестарта шлюза**: `host.state.focusedUsage` пуст вне стрима — добавлен fallback на `host.request('session.usage', { session_id: focusedId })`.
9. **Убраны «Пополнено» и локальный журнал пополнений**: DeepSeek отдаёт только остаток (paid + granted), истории платежей нет; «Грант» показывается лишь при ненулевом значении.

## Таблица версий файлов

| файл | размер Б | sha256 (16) | когда и что |
|---|---|---|---|
| `desktop/plugin.js` | 39767 | `0cca51c1bd98dce3` | 1.2.0: валюты, курс, месяц, модели, подсказки, fallback контекста |
| `dashboard/plugin_api.py` | 13112 | `fff4dfd2f11ac5e8` | `last_30d`, `_fx_*` (фид, кэш, поток), `fx` в `/stats` |
| `plugin.yaml` | 684 | `0dc5fbda9318c08d` | версия 1.2.0 |
| `dashboard/manifest.json` | 235 | `8fee8eb9629f61c3` | версия 1.2.0 |
| `__init__.py` | 500 | `45bf3b3f0a5bd901` | версия 1.2.0 |
| `README.md` | 5402 | `1cd0e86436005ba9` | каталог, валюты, disclosure (второй хост) |

Коммиты: `aeecf2d` (CNY/RUB, убран хардкод) → `268517c` (валюта, месяц, подсказки, контекст) → `ddffcc7` (основная + справочная валюта) → `c21d245` (убраны «Пополнено» и журнал, модели под контекстом) → `42264cb` (версия 1.2.0) → `2bbf74b` (период в подсказках).

## Чем проверено

- `hermes plugins validate C:/Users/Sam/projects/hermes-deepseek-meter` → `Validation passed` (16/16, security scan safe, desktop surface, no core override).
- `hermes plugins doctor …` → manifest 1.2.0, import/registration OK.
- JS: `node --check` на копии файла — OK.
- Локали: 8 языков по 40 ключей, расхождений нет (скрипт сравнения наборов ключей).
- Бэкенд: `_fx_rate()` → `rate 6.6797`, `cny_rub 12.451`; холодный вызов 0.19 с, из кэша 0.0000 с; `_usage()` отдаёт `last_30d` (33.6M токенов, `$14.32`, 9454 запроса).
- Конвертация на реальных числах (`formatConverted`): `CNY+RUB → ¥94,3 · ₽1 174`, `RUB+CNY → ₽1 174 · ¥94,3`, `USD+RUB → $14,11 · ₽1 174`, `CNY+— → ¥94,3`.
- В приложении (скриншоты пользователя): баланс, контекст 30–32%, курсы, месяц, рублёвый справочник, подсказки.

## Что осталось человеку

1. **PR #166162 ждёт ревью** (один файл, `sha` → `2bbf74b`, v1.2.0, disclosure обновлён). Чек-ранов на ветке пока нет — появятся после действий мейнтейнера.
2. После мержа — пользователи каталога обновляются командой `hermes plugins update deepseek-meter`.
3. Обновить живую копию после любых новых правок: `desktop/plugin.js` в `desktop-plugins/`, бэкенд — в `plugins/deepseek-meter/dashboard/` + рестарт шлюза.

## Команды (по одной, полным путём)

```bash
hermes plugins validate C:/Users/Sam/projects/hermes-deepseek-meter
```

```bash
hermes plugins doctor C:/Users/Sam/projects/hermes-deepseek-meter
```

```bash
hermes gateway restart -y --detach
```

## Открытые вопросы

- Нужны ли отдельные пороги «дорого/дёшево» настраиваемыми (сейчас константы $0.001 / $0.003 в `plugin.js`)?
- Скриншоты в `docs/` синтетические; после смены вёрстки (валюты, модели) их стоит перерисовать скриптом `make_shots.py`, но для каталога это не блокер.
