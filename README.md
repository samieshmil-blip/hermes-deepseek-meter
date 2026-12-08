# DeepSeek Meter for Hermes

Status-bar readout for a DeepSeek account: **balance**, **context-window load**, and **today's token/cost totals**, right next to the chat.

The chip reads `● ¥138.7 · 38% · 300M` — balance, context fill, tokens today. Click it for the breakdown: balance (account currency plus an optional reference currency), context fill with a bar, today's spend across every chat and for the open chat only (each with a hover note), input/output/cached tokens, the last 7 days, 30 days and all time, and a per-model split. The gear in the panel header opens the currency settings.

Listed in the **[Hermes plugin catalog](https://github.com/NousResearch/hermes-agent/tree/main/plugin-catalog)** (community tier, pinned at the reviewed commit) — install by name, or point Hermes at this repository.

![DeepSeek Meter in the Hermes status bar](docs/hero.png)

## Languages

The UI follows the app language (your system locale) and falls back to English. Bundled: **English, Русский, Українська, Español, Deutsch, Français, 中文, 日本語**.

![The same panel in EN / RU / ZH / JA](docs/locales.png)

## What it shows

| Value | Source |
|---|---|
| Balance, topped-up, granted | `GET https://api.deepseek.com/user/balance` (key from Hermes' secret store) |
| Context load % + bar | the live per-session usage Hermes already streams to the desktop (`host.state.focusedUsage`) |
| Today / 7 days / 30 days / all-time tokens and cost | the `API call` lines of `logs/agent.log*`, rolled up per **local** day into `data/calls-ledger.json` |
| Per-model split | `session_model_usage` in the local `state.db` (lifetime totals per model) |

Costs use **DeepSeek's own yuan price list** (cache hit / miss / output, per 1M tokens), doubled inside its peak windows — `01:00–04:00` and `06:00–10:00 UTC`, Monday to Friday, **except Chinese public holidays** (the 2026 State Council schedule is built in). Days are grouped by **this machine's local midnight**, not the console's Beijing day, and the panel says which date the numbers belong to. Only calls made by Hermes on this machine are counted: another client or another API key on the same account is invisible here and shows up only as a lower balance.

The panel is deliberately honest about that: the footer reads *“An estimate … the exact amount is in the DeepSeek console.”* On a live balance check the daily figure lands within a couple of percent (2.4% over a 75-minute window), and the share of calls it can see is ~94% of the console's request count — the rest are retries and aborted streams Hermes never logs.

The numbers are printed in a **main currency chosen in the panel's gear (or Settings → Plugins)** — CNY / USD / RUB, CNY by default — plus an optional **reference currency** (RUB by default, or none); the balance, the open chat and every period show both. The rate comes from a **US-dollar/CNY feed the backend fetches once a day** (`open.er-api.com`, cached 24 h, no key; the last snapshot stays on disk so a Hermes start paints instantly). If the feed is unreachable only the main figure is shown.

Two things about that panel are worth knowing:

- **The chip dot is the price of one request today** — green at or below `$0.001`, amber up to `$0.003`, red above. The same band is shown as a coloured pill on the `Per request` row.
- **Only balances are shown.** DeepSeek's API reports what is *left* on the account (paid and granted), never what was paid in, so the panel shows the balance and nothing invented — `Granted` appears only when it is non-zero.

## Install

```bash
# from the Hermes plugin catalog (community tier)
hermes plugins install deepseek-meter

# or straight from Git
hermes plugins install https://github.com/samieshmil-blip/hermes-deepseek-meter
```

Catalog installs check out the exact reviewed commit, so `hermes plugins update deepseek-meter` moves you when a new pin is reviewed and merged — it never pulls a branch tip. Your enabled/disabled state and data files survive the update.

Then set the key (or reuse the one Hermes already uses for the provider):

```bash
hermes config set env.DEEPSEEK_API_KEY sk-...   # or put it in ~/.hermes/.env yourself
```

The desktop half is opt-in, like every plugin-carried UI: enable **DeepSeek Meter** in *Capabilities → Plugins* once. The status-bar chip appears after the next desktop reload.

## Requirements

- Hermes `>= 0.23.0` (Desktop plugin SDK with `host.state.focusedUsage`).
- `DEEPSEEK_API_KEY` — the same key Hermes uses to talk to DeepSeek.
- A DeepSeek account with balance on it (obviously).

## Disclosure

What this plugin touches, in full:

- **Network:** two outbound calls, nothing else. `GET https://api.deepseek.com/user/balance` with the `DEEPSEEK_API_KEY` key in the Authorization header (the balance), and `GET https://open.er-api.com/v6/latest/USD` at most once per 24 h for the USD→CNY rate — that one carries no key, cookies or account data, and its response is used only to convert cost estimates for display.
- **Credentials:** the key is read through Hermes' own profile-scoped route (`agent.secret_scope.get_secret`), never from a file this plugin parses, and is never returned to the desktop renderer or logged. It is not stored, refreshed or transmitted anywhere but the call above.
- **Local reads:** `$HERMES_HOME/state.db` opened read-only (`mode=ro`), table `session_model_usage` only — token counts, call counts, estimated cost, timestamps, model name. Plus `$HERMES_HOME/logs/agent.log*`, read incrementally from a stored byte offset: only the `API call` lines are parsed (timestamp, session id, model, token counts, cache-hit count) — message text, prompts and tool output are never read. The rollup it produces is kept in `data/calls-ledger.json`.
- **No writes** to Hermes state, no tools, hooks, middleware or core patching: two `GET` routes (`/api/plugins/deepseek-meter/stats`, `/balance`).
- **No telemetry, no analytics, no self-updater.**

## Layout

```
plugin.yaml                  manifest (agent half)
__init__.py                  package marker
dashboard/manifest.json      dashboard backend declaration
dashboard/plugin_api.py      GET /stats, /balance — balance call + local aggregates
desktop/plugin.js            status-bar chip + panel (Desktop plugin SDK)
```

## Development

```bash
hermes plugins validate . --install-deps   # the same check catalog CI runs
hermes plugins doctor .                    # runtime contracts
```

The desktop half hot-reloads: edit `desktop/plugin.js`, save, and the app picks it up (⌘K → *Reload desktop plugins* if it doesn't).

## License

MIT — see [LICENSE](LICENSE).
