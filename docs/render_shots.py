"""Render docs screenshots for the DeepSeek Meter plugin.

The panel is drawn with the plugin's own CSS (extracted from desktop/plugin.js) so the
picture matches the shipped UI, but with sample numbers — no real account data.

    python docs/render_shots.py            # writes docs/_hero.html and docs/_locales.html
    msedge --headless=new --force-device-scale-factor=2 --window-size=985,545 \
        --screenshot=docs/hero.png file:///.../docs/_hero.html
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS = re.search(r"const CSS = `(.*?)`\n", (ROOT / "desktop/plugin.js").read_text(encoding="utf-8"), re.S).group(1)

# ── sample data (English panel) ──────────────────────────────────────────────
L = {
    "en": dict(title="DeepSeek", live="live", settings="Settings",
               balance="Balance", updated="Updated", rate="Rate, ¥ per $", rate_rub="Rate, ₽ per ¥",
               tariff="Tariff", offpeak="off-peak", context="Context", models="Models · all time",
               today="Today", total="Total", chat="This chat", tokens="Tokens", inout="In / out",
               cache="From cache", percall="Per request", calls="Requests", week="Last 7 days",
               month="Last 30 days", all="All time", note="An estimate: DeepSeek list prices (peak ×2, "
               "Chinese public holidays excluded from peak), days by local time. The exact amount is in "
               "the DeepSeek console. Only Hermes calls from this machine."),
    "ru": dict(title="DeepSeek", live="live", settings="Настройки", balance="Баланс",
               updated="Обновлено", rate="Курс, ¥ за $", rate_rub="Курс, ₽ за ¥", tariff="Тариф",
               offpeak="off-peak", context="Контекст", models="Модели · за всё время",
               today="Сегодня", total="Всего", chat="В этом чате", tokens="Токенов", inout="Вход / выход",
               cache="Из кэша", percall="За запрос", calls="Запросов", week="7 дней",
               month="30 дней", all="Всё время", note="Это оценка: официальные цены DeepSeek "
               "(пик ×2, праздники Китая исключены), сутки по местному времени. Точная сумма — в кабинете "
               "DeepSeek. Учтены только вызовы Hermes с этого ПК."),
    "zh": dict(title="DeepSeek", live="live", settings="设置", balance="余额", updated="更新",
               rate="汇率 ¥/$", rate_rub="汇率 ₽/¥", tariff="费率", offpeak="空闲",
               context="上下文", models="模型 · 全部时间", today="今日", total="总计", chat="本会话",
               tokens="Token", inout="输入 / 输出", cache="缓存命中", percall="单次请求", calls="请求",
               week="近 7 天", month="近 30 天", all="全部时间", note="估算：DeepSeek 官方价目"
               "（高峰 ×2，中国法定假日不计高峰），按本地时间分日。准确金额见 DeepSeek 控制台。"
               "仅统计本机 Hermes 调用。"),
    "ja": dict(title="DeepSeek", live="live", settings="設定", balance="残高", updated="更新",
               rate="レート ¥/$", rate_rub="レート ₽/¥", tariff="料金", offpeak="off-peak",
               context="コンテキスト", models="モデル · 全期間", today="本日", total="合計",
               chat="このチャット", tokens="トークン", inout="入力 / 出力", cache="キャッシュ",
               percall="1リクエスト", calls="リクエスト", week="7日間", month="30日間",
               all="全期間", note="推定：DeepSeek 公式価格（ピーク ×2、中国の祝日はピーク外）、"
               "ローカル時間の日付。正確な金額は DeepSeek コンソールで。この端末の Hermes 呼び出しのみ。"),
}

BASE = dict(updated="22:15:41", rate="6.6797", rate_rub="12.451", ctx_used="401k", ctx_max="1.0M",
            m1="deepseek-flash", m1v="2.21B", m2="deepseek-v4-pro", m2v="12.8k", day="08.12 · UTC+3",
            tokens="300M", inout="3.6M / 1.0M", cache="295M", percall="¥0.0128", calls="1095 · 11 chats",
            p7="¥0.0128", p30="¥0.0132", pall="¥0.0132")

# Справочная валюта — по локали: EN показывает доллар, RU рубль, ZH/JA только юань.
PER_LANG = {
    "en": dict(balance="¥138.7 · $20.76", total="¥14.0 · $2.10", chat="¥6.12 · $0.92",
               w7="922M · ¥45.5 · $6.81", m30="2192M · ¥119 · $17.82", mall="2192M · ¥119 · $17.82"),
    "ru": dict(balance="¥138.7 · ₽1 855", total="¥14.0 · ₽174", chat="¥6.12 · ₽76",
               w7="922M · ¥45.5 · ₽567", m30="2192M · ¥119 · ₽1 482", mall="2192M · ¥119 · ₽1 482"),
    "zh": dict(balance="¥138.7", total="¥14.0", chat="¥6.12",
               w7="922M · ¥45.5", m30="2192M · ¥119", mall="2192M · ¥119"),
    "ja": dict(balance="¥138.7", total="¥14.0", chat="¥6.12",
               w7="922M · ¥45.5", m30="2192M · ¥119", mall="2192M · ¥119"),
}


def row(label: str, value: str, hl: bool = False, strong: bool = False) -> str:
    cls = "dsm-row" + (" dsm-hl" if hl else "")
    vcls = "dsm-row-value" + (" dsm-strong" if strong else "")
    return f'<div class="{cls}"><span class="dsm-row-label">{label}</span><span class="{vcls}">{value}</span></div>'


def group(inner: str) -> str:
    return f'<div class="dsm-group">{inner}</div>'


def panel(lang: str) -> str:
    t = L[lang]
    d = {**BASE, **PER_LANG[lang]}
    per = (f'<span class="dsm-pill" data-tone="cheap">{d["percall"]}</span>')
    body = f"""
<div class="dsm-head">
  <span class="dsm-title">{t['title']}</span>
  <span class="dsm-head-right"><span class="dsm-updated">{t['live']}</span>
  <button class="dsm-gear" title="{t['settings']}">⚙</button></span>
</div>
{row(t['balance'], d['balance'], hl=True, strong=True)}
{row(t['updated'], d['updated'])}
{row(t['rate'], d['rate'])}
{row(t['rate_rub'], d['rate_rub']) if lang == 'ru' else ''}
{row(t['tariff'], t['offpeak'])}
{group(
  '<div class="dsm-row"><span class="dsm-row-label">' + t['context'] +
  '</span><span class="dsm-row-value dsm-strong">38%</span></div>'
  '<div class="dsm-track" data-tone="ok"><span class="dsm-fill" style="width:38%"></span></div>'
  '<div class="dsm-caption-inline">401k / 1.0M tokens</div>'
)}
<div class="dsm-caption-inline">{t['models']}</div>
{group(row(d['m1'], d['m1v']) + row(d['m2'], d['m2v']))}
<div class="dsm-caption-inline">{t['today']} · {d['day']}</div>
{group(
  row(t['total'], d['total'], hl=True, strong=True) +
  row(t['chat'], d['chat']) +
  row(t['tokens'], d['tokens']) +
  row(t['inout'], d['inout']) +
  row(t['cache'], d['cache']) +
  row(t['percall'] + ' · ' + t['today'], per) +
  row(t['calls'], d['calls'])
)}
{group(
  row(t['week'], d['w7']) + row(t['percall'] + ' · ' + t['week'], '<span class="dsm-pill" data-tone="cheap">' + d['p7'] + '</span>') +
  row(t['month'], d['m30']) + row(t['percall'] + ' · ' + t['month'], '<span class="dsm-pill" data-tone="cheap">' + d['p30'] + '</span>') +
  row(t['all'], d['mall']) + row(t['percall'] + ' · ' + t['all'], '<span class="dsm-pill" data-tone="cheap">' + d['pall'] + '</span>')
)}
<div class="dsm-caption">{t['note']}</div>
"""
    return f'<div class="dsm-body">{body}</div>'


FRAME_CSS = """
* { box-sizing: border-box; }
:root{--ui-accent:#e0a244;--ui-stroke-secondary:#232c3d;--ui-bg-elevated:#151a24;--ui-text-primary:#e6ecf7;--ui-text-secondary:#aab4c3;--ui-text-tertiary:#8b95a5;--ui-text-quaternary:#6f7a8b;--chrome-action-hover:#1a2130}
html, body { margin: 0; background: #0b0d12; font-family: "Segoe UI", system-ui, sans-serif; }
.shell { width: 985px; height: 900px; background: #0f1218; display: flex; flex-direction: column;
  color: #9aa4b2; font-size: 12px; }
.titlebar { height: 26px; display: flex; align-items: center; gap: 6px; padding: 0 10px;
  background: #141821; color: #6b7686; font-size: 11px; }
.dot { width: 8px; height: 8px; border-radius: 50%; }
.main { flex: 1; display: flex; min-height: 0; }
.side { width: 190px; border-right: 1px solid #1d2330; padding: 8px; }
.side h4 { margin: 10px 0 4px; font-size: 9px; letter-spacing: .08em; color: #5b6677; font-weight: 600; }
.side div { padding: 3px 6px; border-radius: 5px; color: #8b95a5; font-size: 11px; }
.side .on { background: #1a2130; color: #dfe6f1; }
.chat { flex: 1; padding: 14px 18px; display: flex; flex-direction: column; gap: 10px; }
.bubble { align-self: flex-end; max-width: 430px; background: #1b2333; border: 1px solid #232c3d;
  border-radius: 10px; padding: 8px 12px; color: #cdd6e4; font-size: 11.5px; }
.answer { color: #8b95a5; font-size: 11.5px; max-width: 560px; }
.status { height: 30px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 10px; border-top: 1px solid #1d2330; background: #12161f; font-size: 10.5px; }
.chip { display: inline-flex; align-items: center; gap: 6px; padding: 2px 8px; border-radius: 6px;
  background: #18203200; color: #c9d3e1; font-variant-numeric: tabular-nums; }
.chip i { width: 6px; height: 6px; border-radius: 50%; background: #3fa45b; display: inline-block; }
.host { position: relative; }
.pop { position: absolute; right: 10px; bottom: 34px; }
"""


def page(lang: str) -> str:
    panel_html = panel(lang)
    return f"""<!doctype html><meta charset="utf-8">
<style>{CSS}{FRAME_CSS}
.dsm-body {{ background: #151a24; border-color: #232c3d; box-shadow: 0 18px 40px #0008; max-height: none; }}
.dsm-row-label, .dsm-updated, .dsm-caption-inline {{ color: #7d8797; }}
.dsm-title, .dsm-row-value {{ color: #e6ecf7; }}
.dsm-caption {{ color: #6f7a8b; }}
.dsm-group {{ border-color: #222a38; }}
.dsm-track {{ background: #232b3a; }}
.dsm-gear {{ color: #7d8797; }}
</style>
<div class="shell host">
  <div class="titlebar">
    <span class="dot" style="background:#e05d5d"></span><span class="dot" style="background:#e0b45d"></span>
    <span class="dot" style="background:#5db87a"></span><span style="margin-left:6px">Hermes</span>
  </div>
  <div class="main">
    <div class="side">
      <h4>CHATS</h4><div>Parser design</div><div class="on">Docs rewrite</div><div>Backlog cleanup</div>
      <h4>TOOLS</h4><div>Abilities</div><div>Capabilities</div><div>Scheduled tasks</div>
    </div>
    <div class="chat">
      <div class="bubble">Show today's spend, the open chat and the balance — and the dollar equivalent.</div>
      <div class="answer">Two numbers per row, a bar for the context, and the balance stays top-left.
      Costs follow DeepSeek's yuan price list; days are local, Chinese holidays stay off-peak.</div>
      <div class="bubble">Does the figure match the console now?</div>
      <div class="answer">Within a couple of percent for a day: 2.4% against a live balance window.
      The 30-day figure fills in as the logs keep a month of calls.</div>
    </div>
  </div>
  <div class="status">
    <span>backend ready · local</span>
    <span class="chip"><i></i>¥138.7 · 38% · 300M</span>
  </div>
  <div class="pop"><div class="dsm-panel">{panel_html}</div></div>
</div>"""


def locales_page() -> str:
    cells = []
    for lang, caption in (("en", "English"), ("ru", "Русский"), ("zh", "中文"), ("ja", "日本語")):
        cells.append(f'<div class="cell"><div class="cap">{caption}</div>'
                     f'<div class="dsm-panel">{panel(lang)}</div></div>')
    return f"""<!doctype html><meta charset="utf-8">
<style>{CSS}{FRAME_CSS}
.dsm-panel {{ box-shadow: 0 18px 40px #0008; }}
.dsm-body {{ background: #151a24; border-color: #232c3d; max-height: none; }}
.dsm-row-label, .dsm-updated, .dsm-caption-inline {{ color: #7d8797; }}
.dsm-title, .dsm-row-value {{ color: #e6ecf7; }}
.dsm-caption {{ color: #6f7a8b; }}
.dsm-group {{ border-color: #222a38; }}
.dsm-track {{ background: #232b3a; }}
body {{ background: #0b0d12; }}
.wrap {{ display: flex; gap: 18px; padding: 18px; align-items: flex-start; }}
.cell {{ display: flex; flex-direction: column; gap: 8px; }}
.cap {{ color: #8b95a5; font-size: 12px; padding-left: 2px; }}
</style>
<div class="wrap">{''.join(cells)}</div>"""


def main() -> None:
    out = ROOT / "docs"
    (out / "_hero.html").write_text(page("en"), encoding="utf-8")
    (out / "_locales.html").write_text(locales_page(), encoding="utf-8")
    print("written:", out / "_hero.html", out / "_locales.html")


if __name__ == "__main__":
    main()
