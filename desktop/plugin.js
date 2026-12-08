/**
 * DeepSeek meter — statusbar chip for the live API balance, the current
 * context-window load and today's token/cost totals.
 *
 * Data comes from this plugin's own Python backend (`dashboard/plugin_api.py`
 * → `/api/plugins/deepseek-meter/stats`), so the API key never touches the
 * renderer. Every visible string is looked up with `usePluginI18n`, which
 * follows the app locale (system language) and falls back to `en`.
 */

import { usePluginI18n, useQuery, useValue, atom, host } from '@hermes/plugin-sdk'
import { useEffect, useRef, useState } from 'react'
import { jsx, jsxs } from 'react/jsx-runtime'

const ID = 'deepseek-meter'
const REFRESH_MS = 20000

// DeepSeek bills CN accounts in CNY, while Hermes' price table (the source of
// `cost_usd`) is USD. The rate comes from the backend once a day — never hardcoded.
// Per-request cost bands in USD: below CHEAP is a light call, above PRICEY a heavy one.
const CALL_CHEAP_USD = 0.001
const CALL_PRICEY_USD = 0.003
// Display currency for costs and the per-request price (Settings → Plugins).
const CURRENCY_KEY = 'display-currency'
const SECONDARY_KEY = 'secondary-currency'
const CURRENCIES = ['CNY', 'USD', 'RUB']
const SECONDARY_OPTIONS = ['RUB', 'CNY', 'USD', 'none']
const currencyAtom = atom('CNY')
const secondaryAtom = atom('RUB')
const settingsOpenAtom = atom(false)

let api = null

// Tailwind does not scan disk plugins: only layout lives here.
const CSS = `
.dsm-bar{display:flex;align-items:center;gap:0;height:100%}
.dsm-chip{display:inline-flex;align-items:center;gap:5px;height:100%;padding:0 6px;font-size:11px;line-height:1;
  font-variant-numeric:tabular-nums;color:var(--ui-text-tertiary);background:transparent;border:0;cursor:pointer;
  transition:background .12s ease,color .12s ease;white-space:nowrap}
.dsm-chip:hover{background:var(--chrome-action-hover);color:var(--ui-text-primary)}
.dsm-chip[data-tone=ok] .dsm-dot{background:var(--ui-accent)}
.dsm-chip[data-tone=cheap] .dsm-dot{background:#3fa45b}
.dsm-chip[data-tone=mid] .dsm-dot{background:#d9a441}
.dsm-chip[data-tone=pricey] .dsm-dot{background:#d9534f}
.dsm-chip[data-tone=stale] .dsm-dot{background:#d9a441}
.dsm-chip[data-tone=down] .dsm-dot{background:#d9534f}
.dsm-dot{width:6px;height:6px;border-radius:999px;flex-shrink:0;background:var(--ui-text-quaternary)}
.dsm-chip[data-tone=cheap] .dsm-dot{box-shadow:0 0 0 2px rgba(63,164,91,.22)}
.dsm-chip[data-tone=mid] .dsm-dot{box-shadow:0 0 0 2px rgba(217,164,65,.22)}
.dsm-chip[data-tone=pricey] .dsm-dot{box-shadow:0 0 0 2px rgba(217,83,79,.25)}
.dsm-sep{color:var(--ui-text-quaternary);opacity:.5}
.dsm-ctx-hot{color:#d9a441;font-weight:600}
.dsm-tone-cheap{color:#3fa45b}
.dsm-tone-mid{color:#d9a441}
.dsm-tone-pricey{color:#d9534f}
.dsm-pill{display:inline-flex;align-items:center;gap:4px;padding:0 5px;border-radius:6px;font-weight:600;line-height:15px}
.dsm-pill[data-tone=cheap]{color:#3fa45b;background:rgba(63,164,91,.16)}
.dsm-pill[data-tone=mid]{color:#d9a441;background:rgba(217,164,65,.16)}
.dsm-pill[data-tone=pricey]{color:#d9534f;background:rgba(217,83,79,.18)}
.dsm-cost-dot{width:6px;height:6px;border-radius:999px;flex-shrink:0}
.dsm-cost-dot[data-tone=cheap]{background:#3fa45b}
.dsm-cost-dot[data-tone=mid]{background:#d9a441}
.dsm-cost-dot[data-tone=pricey]{background:#d9534f}
.dsm-track{position:relative;height:4px;margin:6px 0 5px;border-radius:999px;overflow:hidden;
  background:var(--ui-stroke-secondary)}
.dsm-fill{display:block;height:100%;border-radius:999px;background:var(--ui-accent);transition:width .25s ease}
.dsm-track[data-tone=stale] .dsm-fill{background:#d9a441}
.dsm-track[data-tone=down] .dsm-fill{background:#d9534f}
.dsm-caption-inline{font-size:10.5px;color:var(--ui-text-quaternary)}
.dsm-pop{position:fixed;right:14px;bottom:34px;z-index:2147483000;display:block}
.dsm-panel{box-sizing:border-box;width:auto;max-width:min(320px,calc(100vw - 32px));padding:0;border:0;
  background:transparent;box-shadow:none;overflow:visible}
.dsm-body{box-sizing:border-box;width:288px;max-width:100%;padding:14px 19px 15px;
  font-size:11.5px;line-height:1.5;color:var(--ui-text-secondary);font-variant-numeric:tabular-nums;
  max-height:min(70vh,560px);overflow:auto;overscroll-behavior:contain;
  scrollbar-width:thin;scrollbar-color:var(--ui-stroke-secondary) transparent;
  border-radius:10px;border:1px solid var(--ui-stroke-secondary);background:var(--ui-bg-elevated,var(--card))}
.dsm-head{display:flex;align-items:baseline;justify-content:space-between;gap:10px;padding-bottom:7px;
  border-bottom:1px solid var(--ui-stroke-secondary);margin-bottom:7px}
.dsm-title{font-size:11.5px;font-weight:600;color:var(--ui-text-primary)}
.dsm-updated{font-size:10.5px;color:var(--ui-text-quaternary)}
.dsm-row{display:grid;grid-template-columns:minmax(0,1fr) auto;column-gap:16px;align-items:baseline;
  min-height:18px}
.dsm-row-label{min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:var(--ui-text-tertiary)}
.dsm-row-value{color:var(--ui-text-primary);text-align:right;white-space:nowrap}
.dsm-strong{font-weight:600}
.dsm-hl .dsm-row-label{color:var(--ui-accent)}
.dsm-hl .dsm-row-value{color:var(--ui-accent)}
.dsm-head-right{display:flex;align-items:center;gap:8px}
.dsm-gear{padding:0 2px;border:0;background:transparent;color:var(--ui-text-quaternary);
  font-size:12px;line-height:1;cursor:pointer}
.dsm-gear:hover,.dsm-gear.is-on{color:var(--ui-accent)}
.dsm-group{margin-top:8px;padding-top:8px;border-top:1px solid var(--ui-stroke-secondary)}
.dsm-caption{margin-top:8px;padding-top:7px;border-top:1px solid var(--ui-stroke-secondary);
  font-size:10.5px;color:var(--ui-text-quaternary)}
.dsm-error{margin-top:8px;font-size:10.5px;color:#d9534f;word-break:break-word}
.dsm-settings{padding:4px 2px;font-size:12px;color:var(--ui-text-secondary)}
.dsm-settings-compact{margin-top:8px;padding-top:8px;border-top:1px solid var(--ui-stroke-secondary);font-size:11px}
.dsm-settings-title{font-weight:600;color:var(--ui-text-primary);margin-bottom:6px}
.dsm-settings-row{display:flex;gap:6px;margin-bottom:8px}
.dsm-opt{padding:5px 12px;border-radius:7px;border:1px solid var(--ui-stroke-secondary);background:transparent;
  color:var(--ui-text-secondary);font-size:12px;cursor:pointer}
.dsm-opt.is-on{border-color:var(--ui-accent);color:var(--ui-accent);font-weight:600}
.dsm-settings-note{font-size:11px;color:var(--ui-text-quaternary)}
`

// ── locales ────────────────────────────────────────────────────────────────
// `usePluginI18n` resolves the app locale (system language), then `en`, then
// the raw key. Values may be strings or interpolators.

const LOCALES = {
  en: {
    title: 'DeepSeek',
    balance: 'Balance',
    granted: 'Granted',
    perCall: 'Per request',
    fxRate: 'Rate, ¥ per $',
    total: 'Total',
    fxRateRub: 'Rate, ₽ per ¥',
    month: 'Last 30 days',
    hintBalance: 'Balance left on the DeepSeek account',
    hintCost: 'Estimate — DeepSeek list prices (cache hit / miss / output), peak ×2, Chinese holidays off-peak, days by local time',
    settingsTitle: 'Settings',
    settingsCurrency: 'Currency for costs',
    settingsSecondary: 'Reference currency',
    settingsNote: 'Hermes computes costs in USD; the other currencies use the daily rate. The balance always stays in the account currency.',
    modelsAll: 'Models · all time',
    ledgerSince: date => `periods counted since ${date}`,
    tariff: 'Rate',
    peakPeak: 'peak ×2',
    peakOff: 'off-peak',
    hintPeak: 'DeepSeek doubles prices in 01:00–04:00 and 06:00–10:00 UTC, Mon–Fri',
    costNote: 'An estimate: DeepSeek list prices (peak ×2, Chinese public holidays excluded from peak), days by local time. The exact amount is in the DeepSeek console. Only Hermes calls from this machine — other clients and other API keys of the account are not counted.',

    updated: 'Updated',
    account: 'Account',
    unavailable: 'unavailable',
    context: 'Context',
    today: 'Today',
    todayTotal: 'All chats',
    todayCaption: (date, tz) => `Today · ${date}${tz ? ' · ' + tz : ''}`,
    hintTodayTotal: 'Today across every chat in Hermes: DeepSeek\'s own yuan price list (cache hit / miss / output), peak ×2, days by local time. Only Hermes calls from this machine.',
    hintThisChat: (today, all, calls) => `Open chat — today ${today} · all time ${all} · requests: ${calls}`,
    inOut: 'In / out',
    tokensLabel: 'Tokens',
    fromCache: 'From cache',
    cost: 'Cost',
    week: 'Last 7 days',
    allTime: 'All time',

    session: 'This chat',

    tokens: count => `${count} tokens`,
    ctxRange: (used, max) => `${used} / ${max} tokens`,
    calls: 'Requests',
    callsLine: (calls, chats) => `${calls} · ${chats} chats`,
    live: 'live',
    stale: 'cached',
    noData: 'no data',
    caption: pct => `auto-compress at ${pct}% · refresh 20 s`,
    captionOff: 'auto-compress off · refresh 20 s',
    captionUnknown: 'refresh 20 s',
    tip: (money, tokens, pct) => `DeepSeek: ${money} · ${tokens} tokens today${pct === null ? '' : ` · context ${pct}%`}`,
    loading: 'DeepSeek: loading…',
    errorPrefix: message => `DeepSeek meter: ${message}`,
    balanceError: message => `Balance: ${message}`,
    usageError: message => `Usage: ${message}`
  },
  ru: {
    title: 'DeepSeek',
    balance: 'Баланс',
    granted: 'Грант',
    perCall: 'За запрос',
    fxRate: 'Курс, ¥ за $',
    total: 'Итого',
    fxRateRub: 'Курс, ₽ за ¥',
    month: 'За 30 дней',
    hintBalance: 'Остаток на счёте DeepSeek',
    hintCost: 'Оценка по официальным ценам DeepSeek (кэш-хит / мисс / вывод), пик ×2, праздники Китая — off-peak, сутки по местному времени',
    settingsTitle: 'Настройки',
    settingsCurrency: 'Валюта для стоимости',
    settingsSecondary: 'Справочная валюта',
    settingsNote: 'Стоимость Hermes считает в долларах; остальные валюты — по курсу на сегодня. Баланс всегда в валюте счёта.',
    modelsAll: 'Модели · за всё время',
    ledgerSince: date => `периоды считаются с ${date}`,
    tariff: 'Тариф',
    peakPeak: 'пик ×2',
    peakOff: 'off-peak',
    hintPeak: 'DeepSeek удваивает цену в 01:00–04:00 и 06:00–10:00 UTC, Пн–Пт',
    costNote: 'Это оценка: официальные цены DeepSeek (пик ×2, праздники Китая исключены из пика), сутки по местному времени. Точная сумма — в кабинете DeepSeek. Учтены только вызовы Hermes с этого ПК; другие клиенты и другие ключи аккаунта — нет.',

    updated: 'Обновлено',
    account: 'Аккаунт',
    unavailable: 'недоступен',
    context: 'Контекст',
    today: 'Сегодня',
    todayTotal: 'Всего',
    todayCaption: (date, tz) => `Сегодня · ${date}${tz ? ' · ' + tz : ''}`,
    hintTodayTotal: 'За сегодня по всем чатам Hermes: официальная карта DeepSeek в юанях (кэш-хит / мисс / вывод), пик ×2, сутки по местному времени. Только вызовы Hermes с этого ПК.',
    hintThisChat: (today, all, calls) => `Открытый чат — сегодня ${today} · за всё время ${all} · запросов: ${calls}`,
    inOut: 'Вход / выход',
    tokensLabel: 'Токенов',
    fromCache: 'Из кэша',
    cost: 'Стоимость',
    week: '7 дней',
    allTime: 'За всё время',

    session: 'В этом чате',

    calls: 'Запросов',
    tokens: count => `${count} токенов`,
    ctxRange: (used, max) => `${used} / ${max} токенов`,
    callsLine: (calls, chats) => `${calls} · ${chats} сесс.`,
    live: 'live',
    stale: 'кэш',
    noData: 'нет данных',
    caption: pct => `авто-сжатие при ${pct}% · обновление 20 с`,
    captionOff: 'авто-сжатие выкл. · обновление 20 с',
    captionUnknown: 'обновление 20 с',
    tip: (money, tokens, pct) => `DeepSeek: ${money} · сегодня ${tokens} токенов${pct === null ? '' : ` · контекст ${pct}%`}`,
    loading: 'DeepSeek: загрузка…',
    errorPrefix: message => `DeepSeek: ${message}`,
    balanceError: message => `Баланс: ${message}`,
    usageError: message => `Статистика: ${message}`
  },
  uk: {
    title: 'DeepSeek',
    balance: 'Баланс',
    granted: 'Грант',
    perCall: 'За запит',
    fxRate: 'Курс, ¥ за $',
    total: 'Разом',
    fxRateRub: 'Курс, ₽ за ¥',
    month: 'За 30 днів',
    hintBalance: 'Залишок на рахунку DeepSeek',
    hintCost: 'Оцінка за офіційними цінами DeepSeek (кеш-хіт / міс / вивід), пік ×2, свята Китаю — off-peak, доба за місцевим часом',
    settingsTitle: 'Налаштування',
    settingsCurrency: 'Валюта для вартості',
    settingsSecondary: 'Довідкова валюта',
    settingsNote: 'Вартість Hermes рахує в доларах; інші валюти — за курсом на сьогодні. Баланс завжди у валюті рахунку.',
    modelsAll: 'Моделі · за весь час',
    ledgerSince: date => `періоди рахуються з ${date}`,
    tariff: 'Тариф',
    peakPeak: 'пік ×2',
    peakOff: 'off-peak',
    hintPeak: 'DeepSeek подвоює ціну в 01:00–04:00 і 06:00–10:00 UTC, Пн–Пт',
    costNote: 'Це оцінка: офіційні ціни DeepSeek (пік ×2, свята Китаю виключено з піку), доба за місцевим часом. Точна сума — у кабінеті DeepSeek. Враховано лише виклики Hermes з цього ПК; інші клієнти та ключі акаунта — ні.',

    updated: 'Оновлено',
    account: 'Обліковий запис',
    unavailable: 'недоступний',
    context: 'Контекст',
    today: 'Сьогодні',
    todayTotal: 'Усі чати',
    todayCaption: (date, tz) => `Сьогодні · ${date}${tz ? ' · ' + tz : ''}`,
    hintTodayTotal: 'За сьогодні по всіх чатах Hermes: офіційна карта DeepSeek у юанях (кеш-хіт / міс / вивід), пік ×2, доба за місцевим часом. Лише виклики Hermes з цього ПК.',
    hintThisChat: (today, all, calls) => `Відкритий чат — сьогодні ${today} · за весь час ${all} · запитів: ${calls}`,
    inOut: 'Вхід / вихід',
    tokensLabel: 'Токенів',
    fromCache: 'З кешу',
    cost: 'Вартість',
    week: '7 днів',
    allTime: 'За весь час',

    session: 'У цьому чаті',

    tokens: count => `${count} токенів`,
    ctxRange: (used, max) => `${used} / ${max} токенів`,
    calls: 'Запитів',
    callsLine: (calls, chats) => `${calls} · ${chats} сес.`,
    live: 'live',
    stale: 'кеш',
    noData: 'немає даних',
    caption: pct => `авто-стиснення при ${pct}% · оновлення 20 с`,
    captionOff: 'авто-стиснення вимк. · оновлення 20 с',
    captionUnknown: 'оновлення 20 с',
    tip: (money, tokens, pct) => `DeepSeek: ${money} · сьогодні ${tokens} токенів${pct === null ? '' : ` · контекст ${pct}%`}`,
    loading: 'DeepSeek: завантаження…',
    errorPrefix: message => `DeepSeek: ${message}`,
    balanceError: message => `Баланс: ${message}`,
    usageError: message => `Статистика: ${message}`
  },
  es: {
    title: 'DeepSeek',
    balance: 'Saldo',
    granted: 'Bonificado',
    perCall: 'Por petición',
    fxRate: 'Tipo, ¥ por $',
    total: 'Total',
    fxRateRub: 'Tipo, ₽ por ¥',
    month: 'Últimos 30 días',
    hintBalance: 'Saldo restante en la cuenta DeepSeek',
    hintCost: 'Estimación: tarifa oficial DeepSeek (acierto / fallo de caché / salida), pico ×2, festivos chinos fuera de pico, días en hora local',
    settingsTitle: 'Ajustes',
    settingsCurrency: 'Moneda de los costes',
    settingsSecondary: 'Moneda de referencia',
    settingsNote: 'Hermes calcula los costes en USD; las demás monedas usan el tipo de cambio diario. El saldo siempre en la moneda de la cuenta.',
    modelsAll: 'Modelos · todo el tiempo',
    ledgerSince: date => `periodos desde ${date}`,
    tariff: 'Tarifa',
    peakPeak: 'pico ×2',
    peakOff: 'valle',
    hintPeak: 'DeepSeek duplica el precio 01:00–04:00 y 06:00–10:00 UTC, lun–vie',
    costNote: 'Es una estimación: tarifa oficial DeepSeek (pico ×2, festivos chinos excluidos del pico), días en hora local. El importe exacto está en la consola de DeepSeek. Solo llamadas de Hermes en este equipo; otros clientes y claves no se cuentan.',

    updated: 'Actualizado',
    account: 'Cuenta',
    unavailable: 'no disponible',
    context: 'Contexto',
    today: 'Hoy',
    todayTotal: 'Todos los chats',
    todayCaption: (date, tz) => `Hoy · ${date}${tz ? ' · ' + tz : ''}`,
    hintTodayTotal: 'Hoy en todos los chats de Hermes: tarifa oficial de DeepSeek en yuanes (acierto / fallo de caché / salida), pico ×2, días en hora local. Solo llamadas de Hermes en este equipo.',
    hintThisChat: (today, all, calls) => `Chat abierto — hoy ${today} · total ${all} · solicitudes: ${calls}`,
    inOut: 'Entrada / salida',
    tokensLabel: 'Tokens',
    fromCache: 'Desde caché',
    cost: 'Coste',
    week: 'Últimos 7 días',
    allTime: 'Total',

    session: 'Este chat',

    tokens: count => `${count} tokens`,
    ctxRange: (used, max) => `${used} / ${max} tokens`,
    calls: 'Peticiones',
    callsLine: (calls, chats) => `${calls} · ${chats} chats`,
    live: 'live',
    stale: 'caché',
    noData: 'sin datos',
    caption: pct => `autocompresión al ${pct}% · actualización 20 s`,
    captionOff: 'autocompresión off · actualización 20 s',
    captionUnknown: 'actualización 20 s',
    tip: (money, tokens, pct) => `DeepSeek: ${money} · ${tokens} tokens hoy${pct === null ? '' : ` · contexto ${pct}%`}`,
    loading: 'DeepSeek: cargando…',
    errorPrefix: message => `DeepSeek: ${message}`,
    balanceError: message => `Saldo: ${message}`,
    usageError: message => `Estadísticas: ${message}`
  },
  de: {
    title: 'DeepSeek',
    balance: 'Guthaben',
    granted: 'Gutschrift',
    perCall: 'Pro Anfrage',
    fxRate: 'Kurs, ¥ je $',
    total: 'Gesamt',
    fxRateRub: 'Kurs, ₽ je ¥',
    month: 'Letzte 30 Tage',
    hintBalance: 'Restguthaben auf dem DeepSeek-Konto',
    hintCost: 'Schätzung: offizielle DeepSeek-Preise (Cache-Treffer / -Fehler / Ausgabe), Peak ×2, chinesische Feiertage ohne Peak, Tage nach lokaler Zeit',
    settingsTitle: 'Einstellungen',
    settingsCurrency: 'Währung für Kosten',
    settingsSecondary: 'Referenzwährung',
    settingsNote: 'Hermes rechnet Kosten in USD; andere Währungen nutzen den Tageskurs. Das Guthaben bleibt in der Kontowährung.',
    modelsAll: 'Modelle · gesamt',
    ledgerSince: date => `Zeiträume ab ${date}`,
    tariff: 'Tarif',
    peakPeak: 'Peak ×2',
    peakOff: 'Off-Peak',
    hintPeak: 'DeepSeek verdoppelt den Preis 01:00–04:00 und 06:00–10:00 UTC, Mo–Fr',
    costNote: 'Das ist eine Schätzung: offizielle DeepSeek-Preise (Peak ×2, chinesische Feiertage vom Peak ausgenommen), Tage nach lokaler Zeit. Der genaue Betrag steht in der DeepSeek-Konsole. Nur Hermes-Aufrufe von diesem Gerät; andere Clients und Schlüssel zählen nicht.',

    updated: 'Aktualisiert',
    account: 'Konto',
    unavailable: 'nicht verfügbar',
    context: 'Kontext',
    today: 'Heute',
    todayTotal: 'Alle Chats',
    todayCaption: (date, tz) => `Heute · ${date}${tz ? ' · ' + tz : ''}`,
    hintTodayTotal: 'Heute über alle Hermes-Chats: offizielle DeepSeek-Preise in Yuan (Cache-Treffer / -Fehler / Ausgabe), Peak ×2, Tage nach lokaler Zeit. Nur Hermes-Aufrufe von diesem Gerät.',
    hintThisChat: (today, all, calls) => `Offener Chat — heute ${today} · gesamt ${all} · Aufrufe: ${calls}`,
    inOut: 'Eingang / Ausgang',
    tokensLabel: 'Tokens',
    fromCache: 'Aus dem Cache',
    cost: 'Kosten',
    week: 'Letzte 7 Tage',
    allTime: 'Gesamt',

    session: 'Dieser Chat',

    tokens: count => `${count} Token`,
    ctxRange: (used, max) => `${used} / ${max} Token`,
    calls: 'Anfragen',
    callsLine: (calls, chats) => `${calls} · ${chats} Chats`,
    live: 'live',
    stale: 'Cache',
    noData: 'keine Daten',
    caption: pct => `Auto-Komprimierung bei ${pct}% · Aktualisierung 20 s`,
    captionOff: 'Auto-Komprimierung aus · Aktualisierung 20 s',
    captionUnknown: 'Aktualisierung 20 s',
    tip: (money, tokens, pct) => `DeepSeek: ${money} · heute ${tokens} Token${pct === null ? '' : ` · Kontext ${pct}%`}`,
    loading: 'DeepSeek: lädt…',
    errorPrefix: message => `DeepSeek: ${message}`,
    balanceError: message => `Guthaben: ${message}`,
    usageError: message => `Statistik: ${message}`
  },
  fr: {
    title: 'DeepSeek',
    balance: 'Solde',
    granted: 'Offert',
    perCall: 'Par requête',
    fxRate: 'Taux, ¥ par $',
    total: 'Total',
    fxRateRub: 'Taux, ₽ par ¥',
    month: '30 derniers jours',
    hintBalance: 'Solde restant sur le compte DeepSeek',
    hintCost: 'Estimation : tarif officiel DeepSeek (cache touché / manqué / sortie), pic ×2, jours fériés chinois hors pic, jours à l’heure locale',
    settingsTitle: 'Réglages',
    settingsCurrency: 'Devise des coûts',
    settingsSecondary: 'Devise de référence',
    settingsNote: 'Hermes calcule les coûts en USD ; les autres devises utilisent le taux du jour. Le solde reste dans la devise du compte.',
    modelsAll: 'Modèles · total',
    ledgerSince: date => `périodes depuis ${date}`,
    tariff: 'Tarif',
    peakPeak: 'pic ×2',
    peakOff: 'heures creuses',
    hintPeak: 'DeepSeek double le prix 01:00–04:00 et 06:00–10:00 UTC, lun–ven',
    costNote: 'Ceci est une estimation : tarif officiel DeepSeek (pic ×2, jours fériés chinois exclus du pic), jours à l’heure locale. Le montant exact est dans la console DeepSeek. Seuls les appels Hermes de cette machine ; autres clients et clés non comptés.',

    updated: 'Actualisé',
    account: 'Compte',
    unavailable: 'indisponible',
    context: 'Contexte',
    today: "Aujourd'hui",
    todayTotal: 'Tous les chats',
    todayCaption: (date, tz) => `Aujourd’hui · ${date}${tz ? ' · ' + tz : ''}`,
    hintTodayTotal: 'Aujourd’hui sur tous les chats Hermes : tarif officiel DeepSeek en yuans (cache touché / manqué / sortie), pic ×2, jours à l’heure locale. Seuls les appels Hermes de cette machine.',
    hintThisChat: (today, all, calls) => `Chat ouvert — aujourd’hui ${today} · au total ${all} · requêtes : ${calls}`,
    inOut: 'Entrée / sortie',
    tokensLabel: 'Tokens',
    fromCache: 'Depuis le cache',
    cost: 'Coût',
    week: '7 derniers jours',
    allTime: 'Total',

    session: 'Cette conversation',

    tokens: count => `${count} jetons`,
    ctxRange: (used, max) => `${used} / ${max} jetons`,
    calls: 'Requêtes',
    callsLine: (calls, chats) => `${calls} · ${chats} conversations`,
    live: 'live',
    stale: 'cache',
    noData: 'aucune donnée',
    caption: pct => `compression auto à ${pct} % · actualisation 20 s`,
    captionOff: 'compression auto off · actualisation 20 s',
    captionUnknown: 'actualisation 20 s',
    tip: (money, tokens, pct) => `DeepSeek : ${money} · ${tokens} jetons aujourd'hui${pct === null ? '' : ` · contexte ${pct} %`}`,
    loading: 'DeepSeek : chargement…',
    errorPrefix: message => `DeepSeek : ${message}`,
    balanceError: message => `Solde : ${message}`,
    usageError: message => `Statistiques : ${message}`
  },
  zh: {
    title: 'DeepSeek',
    balance: '余额',
    granted: '赠送',
    perCall: '每次请求',
    fxRate: '汇率 ¥/$',
    total: '合计',
    fxRateRub: '汇率 ₽/¥',
    month: '近 30 天',
    hintBalance: 'DeepSeek 账户的剩余余额',
    hintCost: '估算：DeepSeek 官方价目（缓存命中 / 未命中 / 输出）、高峰 ×2、中国法定假日不计高峰、按本地时间分日',
    settingsTitle: '设置',
    settingsCurrency: '费用显示币种',
    settingsSecondary: '参考币种',
    settingsNote: 'Hermes 以美元计算费用；其他币种按当日汇率换算。余额始终使用账户币种。',
    modelsAll: '模型 · 全部',
    ledgerSince: date => `统计自 ${date}`,
    tariff: '费率',
    peakPeak: '高峰 ×2',
    peakOff: '低谷',
    hintPeak: 'DeepSeek 在 UTC 01:00–04:00 与 06:00–10:00（周一至周五）价格翻倍',
    costNote: '这是估算：按 DeepSeek 官方价目（高峰 ×2，中国法定假日不计高峰）、按本地时间分日。准确金额见 DeepSeek 控制台。仅统计本机 Hermes 调用，其他客户端和密钥不计。',

    updated: '更新于',
    account: '账户',
    unavailable: '不可用',
    context: '上下文',
    today: '今日',
    todayTotal: '全部会话',
    todayCaption: (date, tz) => `今日 · ${date}${tz ? ' · ' + tz : ''}`,
    hintTodayTotal: '今日全部 Hermes 会话：DeepSeek 官方人民币价目（缓存命中 / 未命中 / 输出），高峰 ×2，按本地时间分日。仅统计本机 Hermes 调用。',
    hintThisChat: (today, all, calls) => `当前会话 — 今日 ${today} · 累计 ${all} · 请求：${calls}`,
    inOut: '输入 / 输出',
    tokensLabel: 'Tokens',
    fromCache: '来自缓存',
    cost: '费用',
    week: '最近 7 天',
    allTime: '累计',

    session: '本会话',

    tokens: count => `${count} tokens`,
    ctxRange: (used, max) => `${used} / ${max} tokens`,
    calls: '请求数',
    callsLine: (calls, chats) => `${calls} · ${chats} 个会话`,
    live: 'live',
    stale: '缓存',
    noData: '无数据',
    caption: pct => `上下文达 ${pct}% 自动压缩 · 每 20 秒刷新`,
    captionOff: '自动压缩已关闭 · 每 20 秒刷新',
    captionUnknown: '每 20 秒刷新',
    tip: (money, tokens, pct) => `DeepSeek：${money} · 今日 ${tokens} tokens${pct === null ? '' : ` · 上下文 ${pct}%`}`,
    loading: 'DeepSeek：加载中…',
    errorPrefix: message => `DeepSeek：${message}`,
    balanceError: message => `余额：${message}`,
    usageError: message => `统计：${message}`
  },
  ja: {
    title: 'DeepSeek',
    balance: '残高',
    granted: '付与',
    perCall: '1リクエスト',
    fxRate: 'レート ¥/$',
    total: '合計',
    fxRateRub: 'レート ₽/¥',
    month: '過去30日',
    hintBalance: 'DeepSeek アカウントの残高',
    hintCost: '推定：DeepSeek 公式価格（キャッシュヒット / ミス / 出力）、ピーク ×2、中国の祝日はピーク外、ローカル時間の日付',
    settingsTitle: '設定',
    settingsCurrency: '費用の通貨',
    settingsSecondary: '参考通貨',
    settingsNote: 'Hermes は費用を USD で計算します。他の通貨は当日のレートで換算。残高は常に口座通貨です。',
    modelsAll: 'モデル · 全期間',
    ledgerSince: date => `${date} から集計`,
    tariff: '料金',
    peakPeak: 'ピーク ×2',
    peakOff: 'オフピーク',
    hintPeak: 'DeepSeek は UTC 01:00–04:00 と 06:00–10:00（月〜金）で 2 倍',
    costNote: 'これは推定です：DeepSeek 公式価格（ピーク ×2、中国の祝日はピーク外）、ローカル時間の日付。正確な金額は DeepSeek コンソールで確認できます。この端末の Hermes 呼び出しのみ集計し、他のクライアントやキーは含みません。',

    updated: '更新',
    account: 'アカウント',
    unavailable: '利用不可',
    context: 'コンテキスト',
    today: '今日',
    todayTotal: '全チャット',
    todayCaption: (date, tz) => `本日 · ${date}${tz ? ' · ' + tz : ''}`,
    hintTodayTotal: '本日の全 Hermes チャット：DeepSeek 公式の人民元価格（キャッシュヒット / ミス / 出力）、ピーク ×2、ローカル時間の日付。この端末の Hermes 呼び出しのみ。',
    hintThisChat: (today, all, calls) => `開いているチャット — 本日 ${today} · 累計 ${all} · リクエスト：${calls}`,
    inOut: '入力 / 出力',
    tokensLabel: 'トークン',
    fromCache: 'キャッシュから',
    cost: 'コスト',
    week: '過去 7 日間',
    allTime: '累計',

    session: 'このチャット',

    tokens: count => `${count} トークン`,
    ctxRange: (used, max) => `${used} / ${max} トークン`,
    calls: 'リクエスト',
    callsLine: (calls, chats) => `${calls} · ${chats} チャット`,
    live: 'live',
    stale: 'キャッシュ',
    noData: 'データなし',
    caption: pct => `コンテキスト ${pct}% で自動圧縮 · 20 秒ごとに更新`,
    captionOff: '自動圧縮オフ · 20 秒ごとに更新',
    captionUnknown: '20 秒ごとに更新',
    tip: (money, tokens, pct) => `DeepSeek: ${money} · 今日 ${tokens} トークン${pct === null ? '' : ` · コンテキスト ${pct}%`}`,
    loading: 'DeepSeek: 読み込み中…',
    errorPrefix: message => `DeepSeek: ${message}`,
    balanceError: message => `残高: ${message}`,
    usageError: message => `使用状況: ${message}`
  }
}

// ── formatting ─────────────────────────────────────────────────────────────

function formatMoney(value, currency) {
  const amount = Number(value)
  if (!Number.isFinite(amount)) return '—'
  const symbol = currency === 'CNY' ? '¥' : currency === 'USD' ? '$' : ''
  const digits = Math.abs(amount) >= 100 ? 1 : 2
  const shown = amount.toFixed(digits)
  return symbol ? symbol + shown : shown + ' ' + (currency || '')
}

function formatUsd(value, digits = 4) {
  const amount = Number(value)
  if (!Number.isFinite(amount)) return '—'
  return '$' + amount.toFixed(digits)
}

// Costs arrive in USD; the panel renders them in the currency picked in Settings.
// Without a rate the USD figure stands alone rather than inventing a conversion.
function convertUsd(usd, fx, currency) {
  const amount = Number(usd)
  if (!Number.isFinite(amount)) return null
  const rate = Number(fx?.rate)
  const cnyRub = Number(fx?.cny_rub)
  if (currency === 'USD' || !Number.isFinite(rate) || rate <= 0) {
    return { value: amount, symbol: '$', digits: amount >= 1 ? 2 : 4 }
  }
  const yuan = amount * rate
  if (currency === 'RUB' && Number.isFinite(cnyRub) && cnyRub > 0) {
    return { value: yuan * cnyRub, symbol: '₽', digits: 0 }
  }
  return { value: yuan, symbol: '¥', digits: yuan >= 100 ? 0 : yuan >= 10 ? 1 : 2 }
}

function formatAmount(conv) {
  return conv.symbol + conv.value.toLocaleString('ru-RU', {
    minimumFractionDigits: conv.digits,
    maximumFractionDigits: conv.digits
  })
}

function formatConverted(usd, fx, currency, secondary) {
  const conv = convertUsd(usd, fx, currency)
  if (!conv) return '—'
  const main = formatAmount(conv)
  const refCode = secondary && secondary !== currency && secondary !== 'none' ? secondary : null
  if (!refCode) return main
  const ref = convertUsd(usd, fx, refCode)
  return ref ? main + ' · ' + formatAmount(ref) : main
}

// Money from the backend is already in CNY — the currency DeepSeek bills in. Rendering it
// in the picked currency (and a reference one) goes through the same daily rate, without
// ever turning yuan back into dollars first.
function convertCny(cny, fx, currency) {
  const amount = Number(cny)
  if (!Number.isFinite(amount)) return null
  const rate = Number(fx?.rate)
  const cnyRub = Number(fx?.cny_rub)
  const yuan = { value: amount, symbol: '¥', digits: amount >= 100 ? 0 : amount >= 10 ? 1 : 2 }
  if (currency === 'CNY' || !Number.isFinite(rate) || rate <= 0) return yuan
  if (currency === 'USD') {
    const usd = amount / rate
    return { value: usd, symbol: '$', digits: usd >= 1 ? 2 : 4 }
  }
  if (Number.isFinite(cnyRub) && cnyRub > 0) return { value: amount * cnyRub, symbol: '₽', digits: 0 }
  return yuan
}

// The backend reports money in CNY; an older build reported USD only, so a panel that
// is hot-reloaded before the gateway restart still paints a number instead of a dash.
function cnyOf(bucket) {
  if (!bucket) return null
  if (Number.isFinite(Number(bucket.cost_cny))) return Number(bucket.cost_cny)
  if (Number.isFinite(Number(bucket.cost_usd))) return Number(bucket.cost_usd) * 6.6667
  return null
}

function formatCny(cny, fx, currency, secondary) {
  const conv = convertCny(cny, fx, currency)
  if (!conv) return '—'
  const main = formatAmount(conv)
  const refCode = secondary && secondary !== currency && secondary !== 'none' ? secondary : null
  if (!refCode) return main
  const ref = convertCny(cny, fx, refCode)
  return ref ? main + ' · ' + formatAmount(ref) : main
}

// Баланс приходит в валюте счёта (CNY). Справочная валюта показывается рядом тем же
// способом, что и траты: сначала приводим к юаню, потом convertCny в нужный код.
function formatBalance(value, code, fx, secondary) {
  const main = formatMoney(value, code)
  const ref = secondary && secondary !== 'none' && secondary !== code ? secondary : null
  if (!ref) return main
  const rate = Number(fx?.rate)
  const cnyRub = Number(fx?.cny_rub)
  let cny = null
  if (code === 'CNY') cny = Number(value)
  else if (code === 'USD' && Number.isFinite(rate) && rate > 0) cny = Number(value) * rate
  else if (code === 'RUB' && Number.isFinite(cnyRub) && cnyRub > 0) cny = Number(value) / cnyRub
  if (cny == null || !Number.isFinite(cny)) return main
  const conv = convertCny(cny, fx, ref)
  return conv ? main + ' · ' + formatAmount(conv) : main
}

function formatPerCall(usd, fx, currency) {
  const conv = convertUsd(usd, fx, currency)
  if (!conv) return '—'
  const digits = currency === 'USD' ? 4 : currency === 'CNY' ? 4 : 2
  return conv.symbol + conv.value.toFixed(digits)
}

// Both funded blocks in one number, in CNY. An unknown currency stays uncombined
// rather than silently dropping a balance out of the total.
function combinedCny(funds, rate) {
  let yuan = 0
  for (const row of funds) {
    const amount = Number(row.total) || 0
    if (row.currency === 'CNY') yuan += amount
    else if (row.currency === 'USD' && rate) yuan += amount * rate
    else return null
  }
  return yuan
}

function perCallUsd(bucket) {
  const calls = Number(bucket?.calls || 0)
  const cost = Number(bucket?.cost_usd || 0)
  if (!calls || !Number.isFinite(cost)) return null
  return cost / calls
}

function costTone(usd) {
  if (usd == null) return 'mid'
  if (usd <= CALL_CHEAP_USD) return 'cheap'
  if (usd <= CALL_PRICEY_USD) return 'mid'
  return 'pricey'
}

function formatTokens(count) {
  const value = Number(count)
  if (!Number.isFinite(value) || value <= 0) return '0'
  if (value >= 1e6) return (value / 1e6).toFixed(value >= 1e7 ? 0 : 1) + 'M'
  if (value >= 1e3) return (value / 1e3).toFixed(value >= 1e5 ? 0 : 1) + 'k'
  return String(Math.round(value))
}

function formatDayFromIso(iso) {
  const parts = String(iso || '').split('-')
  return parts.length === 3 ? parts[2] + '.' + parts[1] : String(iso || '—')
}

function formatClock(seconds) {
  if (!seconds) return '—'
  try {
    return new Date(Number(seconds) * 1000).toLocaleTimeString([], {
      hour: '2-digit',
      minute: '2-digit',
      second: '2-digit'
    })
  } catch {
    return '—'
  }
}

function pickBalance(balance) {
  const infos = Array.isArray(balance?.infos) ? balance.infos : []
  if (!infos.length) return null
  return infos.find(info => Number(info.total) > 0) || infos[0]
}

function contextPercent(sessionUsage) {
  const percent = sessionUsage?.context_percent
  if (percent != null && Number.isFinite(Number(percent))) {
    return Math.max(0, Math.min(100, Number(percent)))
  }
  const used = Number(sessionUsage?.context_used || 0)
  const max = Number(sessionUsage?.context_max || 0)
  if (used > 0 && max > 0) return Math.max(0, Math.min(100, (used / max) * 100))
  return null
}

function captionText(t, compression) {
  if (!compression || compression.enabled === null) return t('captionUnknown')
  if (!compression.enabled) return t('captionOff')
  return t('caption', compression.threshold_pct ?? 50)
}

function useStats() {
  return useQuery({
    queryKey: [ID, 'stats'],
    queryFn: () => api.rest('/stats'),
    refetchInterval: REFRESH_MS,
    refetchOnWindowFocus: true,
    retry: 1,
    staleTime: 15000
  })
}

function toneFor(balance, usage, error, peak) {
  if (error || (balance && balance.ok === false) || (usage && usage.ok === false)) return 'down'
  if (balance?.stale) return 'stale'
  // The dot reports DeepSeek's current tariff, not a cost: green off-peak, red in peak hours.
  return peak?.is_peak ? 'pricey' : 'cheap'
}

// ── components ─────────────────────────────────────────────────────────────

function Labelled({ label, value, strong, hint, accent }) {
  return jsxs('div', { className: accent ? 'dsm-row dsm-hl' : 'dsm-row', title: hint || undefined, children: [
    jsx('span', { className: 'dsm-row-label', children: label }),
    jsx('span', { className: strong ? 'dsm-row-value dsm-strong' : 'dsm-row-value', children: value })
  ] })
}

function PerCallRow({ label, usd, fx, currency, factor = 1 }) {
  if (usd == null) return null
  const shown = usd * factor
  return jsxs('div', {
    className: 'dsm-row dsm-hl',
    title: label,
    children: [
      jsx('span', { className: 'dsm-row-label', children: label }),
      jsx('span', { className: 'dsm-row-value', children: jsx('span', {
        className: 'dsm-pill',
        // The band follows the number actually shown, so colour and figure cannot disagree.
        'data-tone': costTone(shown),
        children: formatPerCall(shown, fx, currency)
      }) })
    ]
  })
}

function Panel({ data, error, fetchedAt, sessionUsage, focusedId }) {
  const t = usePluginI18n(ID)
  const balance = data?.balance
  const usage = data?.usage
  const funds = (Array.isArray(balance?.infos) ? balance.infos : []).filter(row => Number(row.total) > 0)
  const info = funds[0] || pickBalance(balance)
  const fx = data?.fx
  const rate = Number(fx?.rate) > 0 ? Number(fx.rate) : null
  const rubRate = Number(fx?.cny_rub) > 0 ? Number(fx.cny_rub) : null
  const currency = useValue(currencyAtom)
  const secondary = useValue(secondaryAtom)
  const settingsOpen = useValue(settingsOpenAtom)
  const factor = Number(data?.peak?.factor) === 2 ? 2 : 1
  // Historical totals are off-peak by construction; the live tariff only applies to the
  // per-request price, never to money already spent in another tariff window.
  const money = usd => formatConverted(usd, fx, currency, secondary)
  const moneyOnly = usd => formatConverted(usd, fx, currency, 'none')
  const month = usage?.last_30d
  const today = usage?.today
  const week = usage?.last_7d
  const all = usage?.all_time
  const contextUsed = Number(sessionUsage?.context_used || 0)
  const contextMax = Number(sessionUsage?.context_max || 0)
  const rows = []

  if (info) {
    if (funds.length > 1) {
      funds.forEach(row => rows.push(jsx(Labelled, {
        label: t('balance') + ' ' + row.currency,
        value: formatBalance(row.total, row.currency, fx, secondary),
        strong: true,
        accent: true
      }, row.currency)))
      const combined = combinedCny(funds, rate)
      if (combined != null) {
        rows.push(jsx(Labelled, { label: t('total'), value: formatBalance(combined, 'CNY', fx, secondary), strong: true }))
      }
    } else {
      rows.push(jsx(Labelled, { label: t('balance'), value: formatBalance(info.total, info.currency, fx, secondary), strong: true, accent: true, hint: t('hintBalance') }))
    }
    // DeepSeek reports only balances, so "granted" is shown only when it actually exists.
    if (Number(info.granted) > 0) {
      rows.push(jsx(Labelled, { label: t('granted'), value: formatMoney(info.granted, info.currency) }))
    }
  } else {
    rows.push(jsx(Labelled, { label: t('balance'), value: '—', strong: true, accent: true }))
  }
  rows.push(jsx(Labelled, { label: t('updated'), value: formatClock(fetchedAt || balance?.fetched_at) }))
  rows.push(jsx(Labelled, {
    label: t('fxRate'),
    value: rate ? rate.toFixed(4) : '—'
  }))
  rows.push(jsx(Labelled, { label: t('fxRateRub'), value: rubRate ? rubRate.toFixed(3) : '—' }))
  rows.push(jsx(Labelled, {
    label: t('tariff'),
    value: factor === 2 ? t('peakPeak') : t('peakOff'),
    hint: t('hintPeak')
  }))
  if (balance?.is_available === false) {
    rows.push(jsx(Labelled, { label: t('account'), value: t('unavailable') }))
  }

  // ── context window ───────────────────────────────────────────────
  const pct = contextPercent(sessionUsage)
  const contextTone = pct == null ? 'ok' : pct >= 90 ? 'down' : pct >= 70 ? 'stale' : 'ok'
  rows.push(jsxs('div', { className: 'dsm-group', children: [
    jsxs('div', { className: 'dsm-row', children: [
      jsx('span', { className: 'dsm-row-label', children: t('context') }),
      jsx('span', { className: 'dsm-row-value dsm-strong', children: pct == null ? '—' : Math.round(pct) + '%' })
    ] }),
    pct == null
      ? null
      : jsx('div', { className: 'dsm-track', 'data-tone': contextTone, children: jsx('span', {
        className: 'dsm-fill',
        style: { width: Math.max(2, pct) + '%' }
      }) }),
    contextMax
      ? jsx('div', { className: 'dsm-caption-inline', children: t('ctxRange', formatTokens(contextUsed), formatTokens(contextMax)) })
      : null
  ] }))

  // ── which model is doing the work (all time) ──────────────────────
  if (usage?.models?.length) {
    rows.push(jsx('div', { className: 'dsm-caption-inline', children: t('modelsAll') }))
    rows.push(jsxs('div', { className: 'dsm-group', children: usage.models.slice(0, 6).map(model =>
      jsx(Labelled, {
        label: model.model,
        value: formatTokens(model.input + model.output + (model.cached || 0)),
        hint: t('allTime') + ' · ' + t('inOut') + ': ' + formatTokens(model.input) + ' / ' + formatTokens(model.output)
          + ' · ' + t('fromCache') + ': ' + formatTokens(model.cached || 0)
          + ' · ' + t('calls') + ': ' + (model.calls || 0)
      }, model.model)
    ) }))
  }

  if (today) {
    const chatToday = (usage?.chats?.today || {})[focusedId] || null
    const chatLife = (usage?.chats?.lifetime || {})[focusedId] || null
    const chatTodayText = formatCny(cnyOf(chatToday) || 0, fx, currency, secondary)
    const chatLifeText = chatLife ? moneyOnly(chatLife.cost_usd) : '—'
    const chatCalls = Number(chatToday?.calls || 0)
    rows.push(jsx('div', { className: 'dsm-caption-inline', children: usage?.calls_day ? t('todayCaption', formatDayFromIso(usage.calls_day), usage.calls_tz || '') : t('today') }))
    rows.push(jsxs('div', { className: 'dsm-group', children: [
      jsx(Labelled, {
        label: t('todayTotal'),
        value: formatCny(cnyOf(today), fx, currency, secondary),
        strong: true,
        accent: true,
        hint: t('hintTodayTotal')
      }),
      jsx(Labelled, {
        label: t('session'),
        value: chatTodayText,
        hint: t('hintThisChat', chatTodayText, chatLifeText, String(chatCalls))
      }),
      jsx(Labelled, { label: t('tokensLabel'), value: formatTokens(today.total) }),
      jsx(Labelled, { label: t('inOut'), value: formatTokens(today.input) + ' / ' + formatTokens(today.output) }),
      today.cached ? jsx(Labelled, { label: t('fromCache'), value: formatTokens(today.cached) }) : null,
      jsx(PerCallRow, { label: t('perCall') + ' · ' + t('today'), usd: perCallUsd(today), fx, currency }),
      jsx(Labelled, {
        label: t('calls'),
        value: today.sessions
          ? t('callsLine', String(today.calls || 0), String(today.sessions))
          : t('calls') + ': ' + (today.calls || 0)
      })
    ] }))
  }

  if (settingsOpen) rows.push(jsx(SettingsPage, { compact: true }))

  if (week || month || all) {
    rows.push(jsxs('div', { className: 'dsm-group', children: [
      jsx(Labelled, {
        label: t('week'),
        value: week ? formatTokens(week.total) + ' · ' + formatCny(cnyOf(week), fx, currency, secondary) : '—',
        hint: t('week') + ' · ' + t('hintCost')
      }),
      jsx(PerCallRow, { label: t('perCall') + ' · ' + t('week'), usd: perCallUsd(week), fx, currency }),
      jsx(Labelled, {
        label: t('month'),
        value: month ? formatTokens(month.total) + ' · ' + formatCny(cnyOf(month), fx, currency, secondary) : '—',
        hint: t('month') + ' · ' + t('hintCost')
      }),
      jsx(PerCallRow, { label: t('perCall') + ' · ' + t('month'), usd: perCallUsd(month), fx, currency }),
      jsx(Labelled, {
        label: t('allTime'),
        value: all ? formatTokens(all.total) + ' · ' + formatCny(cnyOf(all), fx, currency, secondary) : '—',
        hint: t('allTime') + ' · ' + t('hintCost')
      }),
      jsx(PerCallRow, { label: t('perCall') + ' · ' + t('allTime'), usd: perCallUsd(all), fx, currency })
    ] }))
  }

  if (error) rows.push(jsx('div', { className: 'dsm-error', children: String(error.message || error) }))
  if (balance?.ok === false) {
    rows.push(jsx('div', { className: 'dsm-error', children: t('balanceError', String(balance.error || '—')) }))
  }
  if (usage?.ok === false) {
    rows.push(jsx('div', { className: 'dsm-error', children: t('usageError', String(usage.error || '—')) }))
  }
  rows.push(jsx('div', { className: 'dsm-caption', children: captionText(t, data?.compression) }))
  rows.push(jsx('div', { className: 'dsm-caption-inline', children: t('costNote') }))
  if (usage?.ledger_since) {
    rows.push(jsx('div', { className: 'dsm-caption-inline', children: t('ledgerSince', formatDayFromIso(usage.ledger_since)) }))
  }

  return jsxs('div', { className: 'dsm-body', children: [
    jsxs('div', { className: 'dsm-head', children: [
      jsx('span', { className: 'dsm-title', children: t('title') }),
      jsxs('div', { className: 'dsm-head-right', children: [
        jsx('span', {
          className: 'dsm-updated',
          children: balance?.stale ? t('stale') : balance?.ok === false ? t('noData') : t('live')
        }),
        jsx('button', {
          type: 'button',
          className: 'dsm-gear' + (settingsOpen ? ' is-on' : ''),
          title: t('settingsTitle'),
          onClick: () => settingsOpenAtom.set(!settingsOpen),
          children: '\u2699'
        })
      ] })
    ] }),
    rows
  ] })
}

function Meter() {
  const t = usePluginI18n(ID)
  const [open, setOpen] = useState(false)
  const rootRef = useRef(null)
  const query = useStats()
  const liveUsage = useValue(host.state.focusedUsage)
  const focusedId = useValue(host.state.focusedSessionId)
  const [rpcUsage, setRpcUsage] = useState(null)

  // The live atom carries usage only while a chat is streaming; after a gateway
  // restart (or before the first message) it is empty, so ask the session itself.
  useEffect(() => {
    if (liveUsage || !focusedId) return undefined
    let alive = true
    host.request('session.usage', { session_id: focusedId })
      .then(reply => { if (alive) setRpcUsage(reply?.usage || reply || null) })
      .catch(() => {})
    return () => { alive = false }
  }, [liveUsage, focusedId])

  const sessionUsage = liveUsage || rpcUsage
  const data = query.data
  const info = pickBalance(data?.balance)
  const today = data?.usage?.today
  const tone = toneFor(data?.balance, data?.usage, query.error, data?.peak)
  const pct = contextPercent(sessionUsage)
  const pctLabel = pct == null ? null : Math.round(pct)
  const tip = query.error
    ? t('errorPrefix', String(query.error.message || query.error))
    : info
      ? t('tip', formatMoney(info.total, info.currency), formatTokens(today?.total), pctLabel)
      : t('loading')

  useEffect(() => {
    if (!open) return undefined
    const onPointerDown = event => {
      if (rootRef.current && !rootRef.current.contains(event.target)) setOpen(false)
    }
    const onKeyDown = event => {
      if (event.key === 'Escape') setOpen(false)
    }
    document.addEventListener('mousedown', onPointerDown, true)
    document.addEventListener('keydown', onKeyDown)
    return () => {
      document.removeEventListener('mousedown', onPointerDown, true)
      document.removeEventListener('keydown', onKeyDown)
    }
  }, [open])

  return jsxs('div', { className: 'dsm-bar', ref: rootRef, children: [
    jsx('button', {
      type: 'button',
      className: 'dsm-chip',
      'data-tone': tone,
      title: tip + (data?.peak ? ' · ' + (data.peak.is_peak ? t('peakPeak') : t('peakOff')) : ''),
      'aria-label': tip,
      'aria-expanded': open,
      onClick: () => setOpen(value => !value),
      children: [
        jsx('span', { className: 'dsm-dot', 'aria-hidden': true }),
        jsx('span', { children: info ? formatMoney(info.total, info.currency) : '—' }),
        jsx('span', { className: 'dsm-sep', 'aria-hidden': true, children: '·' }),
        jsx('span', {
          className: pct != null && pct >= 70 ? 'dsm-ctx-hot' : undefined,
          children: pctLabel == null ? '—' : pctLabel + '%'
        }),
        jsx('span', { className: 'dsm-sep', 'aria-hidden': true, children: '·' }),
        jsx('span', { children: formatTokens(today?.total) })
      ]
    }),
    open
      ? jsx('div', { className: 'dsm-pop', role: 'dialog', 'aria-label': t('title'), children: jsx(Panel, {
        data,
        error: query.error,
        fetchedAt: data?.generated_at,
        focusedId,
        sessionUsage: sessionUsage && Number(sessionUsage.total) > 0 ? sessionUsage : null
      }) })
      : null
  ] })
}

function SettingsPage({ compact }) {
  const t = usePluginI18n(ID)
  const currency = useValue(currencyAtom)
  const secondary = useValue(secondaryAtom)
  const save = (key, next) => {
    try {
      api?.storage?.set(key, next)
    } catch {
      /* storage unavailable: the choice lasts for this session only */
    }
  }
  const pickMain = next => {
    currencyAtom.set(next)
    save(CURRENCY_KEY, next)
  }
  const pickRef = next => {
    secondaryAtom.set(next)
    save(SECONDARY_KEY, next)
  }
  const options = list => jsx('div', { className: 'dsm-settings-row', children: list.map(code =>
    jsx('button', {
      type: 'button',
      className: 'dsm-opt' + (code === (list === SECONDARY_OPTIONS ? secondary : currency) ? ' is-on' : ''),
      onClick: () => (list === SECONDARY_OPTIONS ? pickRef(code) : pickMain(code)),
      children: code === 'none' ? '—' : code
    }, code)
  ) })
  return jsxs('div', { className: compact ? 'dsm-settings dsm-settings-compact' : 'dsm-settings', children: [
    jsx('div', { className: 'dsm-settings-title', children: t('settingsCurrency') }),
    options(CURRENCIES),
    jsx('div', { className: 'dsm-settings-title', children: t('settingsSecondary') }),
    options(SECONDARY_OPTIONS),
    jsx('div', { className: 'dsm-settings-note', children: t('settingsNote') })
  ] })
}

export default {
  id: ID,
  name: 'DeepSeek Meter',
  description: 'Live DeepSeek balance, context load and token usage in the status bar.',
  register(ctx) {
    api = ctx
    ctx.i18n.register(LOCALES)

    try {
      const saved = ctx.storage?.get(CURRENCY_KEY, null)
      if (CURRENCIES.includes(saved)) currencyAtom.set(saved)
      const savedRef = ctx.storage?.get(SECONDARY_KEY, null)
      if (SECONDARY_OPTIONS.includes(savedRef)) secondaryAtom.set(savedRef)
    } catch {
      /* no storage: keep the defaults */
    }

    ctx.registerSettingsPage?.({
      id: 'settings',
      title: 'DeepSeek Meter',
      icon: 'zap',
      render: () => jsx(SettingsPage, {})
    })

    const style = document.createElement('style')
    style.textContent = CSS
    document.head.append(style)
    ctx.onDispose(() => style.remove())

    ctx.register({
      id: 'meter',
      area: 'statusBar.right',
      order: 118,
      render: () => jsx(Meter, {})
    })
  }
}
