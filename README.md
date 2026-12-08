# DeepSeek Meter for Hermes

Status-bar readout for a DeepSeek account: **balance**, **context-window load**, and **today's token/cost totals**, right next to the chat.

The chip reads `● ¥38.67 · 42% · 256k` — balance, context fill, tokens today. Click it for the breakdown: balance (total / topped-up / granted), context fill with a bar, today's input/output/cached tokens and estimated cost, the last 7 days, the current session, and a per-model split.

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
| Today / 7 days / all-time tokens and cost | aggregates from `session_model_usage` in the local `state.db` |
| Per-model split | same table, grouped by model |

Costs are Hermes' own estimate from its price table, computed in **USD**. The panel prints them in a **main currency chosen in Settings → Plugins** (CNY / USD / RUB, CNY by default) plus an optional **reference currency** (RUB by default, or none), using a **US-dollar/CNY rate the backend fetches once a day** (`open.er-api.com`, cached 24 h, no key; the last snapshot is kept on disk so a Hermes start paints instantly and refreshes in the background). If the rate feed is unreachable only the USD figure is shown. When DeepSeek reports balances in more than one currency, the panel lists each block and one combined total in CNY.

Two things about that panel are worth knowing:

- **The chip dot is the price of one request today** — green at or below `$0.001`, amber up to `$0.003`, red above. The same band is shown as a coloured pill on the `Per request` row.
- **`Topped up` is not a history.** The API reports only what is still on the balance, split into paid and granted, so that row falls together with the balance. The `Last 30 days` row is the plugin's own ledger: it snapshots the balance in its plugin storage and adds up the growth, so it starts at zero and becomes a real 30-day figure as it collects data (until then the row reads `tracking since DD.MM`).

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
- **Local reads:** `$HERMES_HOME/state.db` opened read-only (`mode=ro`), table `session_model_usage` only — token counts, call counts, estimated cost, timestamps, model name. No message text, titles, prompts or tool output are read.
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
