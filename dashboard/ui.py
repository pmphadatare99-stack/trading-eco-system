"""BestLoser look & feel, shared by every page.

Design rules (see the data-viz method this follows)
  * One dark surface family from the logo (navy); text uses text tokens, never a series colour.
  * Gain/loss = a validated polarity pair (green #22B88A / red #FF5A4D) and is ALWAYS paired with a sign
    and an arrow (▲ ▼), so colour is never the only cue (colour-blind safe).
  * Hero number first, then a KPI row, then charts, then the table.
  * Thin marks, rounded bar ends on the baseline, hairline solid grid, tooltips on every mark.
  * Static CSS/HTML only: user-entered text is never placed into HTML.
"""
import html as _html
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from core.brand import APP_ICON

ASSETS = Path(__file__).resolve().parent.parent / "assets"

BG, CARD, RAISED, LINE = "#12101F", "#1B1830", "#242040", "#2E2A4A"
TEXT, MUTED = "#F3F1FA", "#A8A3C4"
GAIN, LOSS, ACCENT, SERIES = "#22B88A", "#FF5A4D", "#FFC233", "#338CED"

CSS = f"""
<style>
.block-container {{ padding-top: 2.2rem; padding-bottom: 4rem; max-width: 1320px; }}
html, body, [data-testid="stAppViewContainer"] {{ font-feature-settings: "tnum" 1, "cv11" 1; }}
h1, h2, h3 {{ letter-spacing: -0.01em; }}

/* page header */
.bl-header {{ display:flex; align-items:baseline; gap:.9rem; margin: 0 0 .4rem 0; flex-wrap:wrap; }}
.bl-header h1 {{ font-size: 1.85rem; font-weight: 700; margin: 0; padding: 0; color: {TEXT}; }}
.bl-header .sub {{ color: {MUTED}; font-size: .95rem; }}
.bl-section {{ margin: 1.6rem 0 .5rem 0; font-size: 1.05rem; font-weight: 650; color: {TEXT}; }}
.bl-section small {{ color: {MUTED}; font-weight: 400; margin-left: .5rem; font-size: .82rem; }}

/* hero number */
.bl-hero {{ background: linear-gradient(160deg, {RAISED} 0%, {CARD} 70%); border: 1px solid {LINE};
           border-radius: 18px; padding: 22px 26px; min-height: 252px; box-sizing: border-box; }}
.bl-hero .label {{ color: {MUTED}; font-size: .78rem; letter-spacing: .08em; text-transform: uppercase; }}
.bl-hero .value {{ font-size: 3.1rem; font-weight: 700; line-height: 1.1; margin: .25rem 0 .55rem 0; color: {TEXT};
                  font-variant-numeric: tabular-nums; }}
.bl-hero .note {{ color: {MUTED}; font-size: .85rem; margin-top: .7rem; }}
.bl-chip {{ display:inline-flex; align-items:center; gap:.35rem; padding: .22rem .65rem; border-radius: 999px;
           font-size: .9rem; font-weight: 600; font-variant-numeric: tabular-nums; }}
.bl-chip.gain {{ color: {GAIN}; background: {GAIN}22; }}
.bl-chip.loss {{ color: {LOSS}; background: {LOSS}22; }}
.bl-chip.flat {{ color: {MUTED}; background: {LINE}; }}

/* KPI cards (st.metric) */
[data-testid="stMetric"] {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 14px; padding: 14px 18px; min-height: 118px; }}
[data-testid="stMetricLabel"] p {{ color: {MUTED}; font-size: .74rem; letter-spacing: .06em; text-transform: uppercase; white-space: normal; line-height: 1.25; }}
[data-testid="stMetricValue"] {{ font-size: 1.55rem; font-weight: 650; font-variant-numeric: tabular-nums; }}
[data-testid="stMetricDelta"] {{ font-variant-numeric: tabular-nums; font-weight: 600; }}

/* tabs, buttons, inputs */
[data-baseweb="tab-list"] {{ gap: .4rem; border-bottom: 1px solid {LINE}; }}
[data-baseweb="tab"] {{ height: 2.6rem; padding: 0 .9rem; color: {MUTED}; }}
[data-baseweb="tab"][aria-selected="true"] {{ color: {TEXT}; }}
[data-baseweb="tab-highlight"] {{ background-color: {ACCENT}; height: 3px; border-radius: 3px; }}
.stButton > button[kind="primary"], .stFormSubmitButton > button[kind="primaryFormSubmit"],
[data-testid="stBaseLinkButton-primary"] {{ background: {ACCENT}; color: #1a1500; font-weight: 650; border: none; }}
.stButton > button, .stFormSubmitButton > button, [data-testid^="stBaseLinkButton"] {{ border-radius: 10px; }}
[data-testid="stForm"] {{ background: {CARD}; border: 1px solid {LINE}; border-radius: 16px; padding: 1.1rem 1.3rem; }}
[data-testid="stDataFrame"] {{ border: 1px solid {LINE}; border-radius: 14px; overflow: hidden; }}
[data-testid="stAlert"] {{ border-radius: 12px; }}
[data-testid="stVerticalBlockBorderWrapper"] {{ border-radius: 14px; }}
[data-testid="stExpander"] {{ border: 1px solid {LINE}; border-radius: 14px; }}
hr {{ border-color: {LINE}; }}

/* sidebar */
[data-testid="stSidebar"] {{ background: {CARD}; border-right: 1px solid {LINE}; }}
[data-testid="stSidebarNav"] a {{ border-radius: 10px; }}
[data-testid="stSidebarNav"] a[aria-current="page"] {{ background: {RAISED}; border-left: 3px solid {ACCENT}; }}
[data-testid="stSidebarHeader"] img {{ max-height: 2.4rem; }}
a, a:visited {{ color: {ACCENT}; }}

/* coach cards: label text + icon carry the meaning, colour is only the accent */
.bl-note {{ background: {CARD}; border: 1px solid {LINE}; border-left: 4px solid {MUTED}; border-radius: 12px;
           padding: 12px 16px; margin: 0 0 10px 0; }}
.bl-note.risk {{ border-left-color: {LOSS}; }} .bl-note.strength {{ border-left-color: {GAIN}; }}
.bl-note.watch {{ border-left-color: {ACCENT}; }}
.bl-note .tag {{ font-size: .68rem; letter-spacing: .09em; text-transform: uppercase; color: {MUTED}; }}
.bl-note .ttl {{ font-weight: 650; margin: 2px 0 4px 0; color: {TEXT}; }}
.bl-note .txt {{ color: {MUTED}; font-size: .9rem; }}
.bl-note .act {{ color: {TEXT}; font-size: .88rem; margin-top: 6px; }}
</style>
"""


def setup(page_title: str, icon: str = APP_ICON, layout: str = "wide") -> None:
    """Call first on every page: tab title/icon, global CSS, sidebar logo."""
    fav = ASSETS / "favicon.png"
    if fav.exists():
        from PIL import Image
        icon = Image.open(fav)  # brand icon replaces the per-page emoji in the browser tab
    st.set_page_config(page_title=page_title, page_icon=icon, layout=layout)
    st.html(CSS)
    if layout == "centered":  # narrow card layout (login)
        st.html("<style>.block-container{max-width:520px !important;padding-top:3rem}"
                ".bl-header{flex-direction:column;align-items:center;text-align:center;gap:4px}</style>")
    wordmark, mark = ASSETS / "logo.png", ASSETS / "mark.png"
    if wordmark.exists() and mark.exists():
        st.logo(str(wordmark), icon_image=str(mark), size="large")


def header(title: str, subtitle: str = "") -> None:
    sub = f'<span class="sub">{subtitle}</span>' if subtitle else ""
    st.html(f'<div class="bl-header"><h1>{title}</h1>{sub}</div>')


def section(title: str, note: str = "") -> None:
    n = f"<small>{note}</small>" if note else ""
    st.html(f'<div class="bl-section">{title}{n}</div>')


# ---------------------------------------------------------------- number formatting
def _group_indian(n: int) -> str:
    s = str(abs(n))
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        s = ",".join(parts + [tail])
    return s


def inr(v, signed: bool = False, decimals: int = 0) -> str:
    """₹ amount with Indian digit grouping (12,34,567). `signed` adds an explicit + or −."""
    if v is None or v != v:
        return "–"
    sign = "−" if v < 0 else ("+" if signed and v > 0 else "")
    whole = int(round(abs(v), decimals)) if decimals == 0 else int(abs(v))
    txt = _group_indian(whole)
    if decimals:
        txt += f"{abs(v) - int(abs(v)):.{decimals}f}"[1:]
    return f"{sign}₹{txt}"


def pnl_chip(v, pct: float | None = None) -> str:
    """Pill with arrow + sign + amount (+ %). Colour is the secondary cue; arrow and sign are primary."""
    if v is None or v != v:
        return '<span class="bl-chip flat">–</span>'
    kind = "gain" if v > 0 else "loss" if v < 0 else "flat"
    arrow = "▲" if v > 0 else "▼" if v < 0 else "■"
    extra = f" ({pct:+.1f}%)".replace("-", "−") if pct is not None and pct == pct else ""
    return f'<span class="bl-chip {kind}">{arrow} {inr(v, signed=True)}{extra}</span>'


def hero(label: str, value: str, chip_html: str = "", note: str = "") -> None:
    """The one number the page leads with. All arguments are app-generated strings, never user text."""
    n = f'<div class="note">{note}</div>' if note else ""
    st.html(f'<div class="bl-hero"><div class="label">{label}</div><div class="value">{value}</div>'
            f"{chip_html}{n}</div>")


def style_pnl(df: pd.DataFrame, cols: list[str], money: list[str] | None = None, decimals: dict | None = None):
    """Pandas Styler: gain/loss text colour + explicit sign on P&L columns (sorting stays numeric)."""
    def colour(v):
        if v is None or v != v or v == 0:
            return f"color: {MUTED}"
        return f"color: {GAIN if v > 0 else LOSS}; font-weight: 600"

    fmt = {c: (lambda v: "–" if v is None or v != v else f"{v:+,.0f}".replace("-", "−")) for c in cols}
    for c in money or []:
        fmt[c] = lambda v: "–" if v is None or v != v else f"{v:,.0f}"
    for c, d in (decimals or {}).items():
        fmt[c] = (lambda dd: (lambda v: "–" if v is None or v != v else f"{v:,.{dd}f}"))(d)
    return df.style.map(colour, subset=cols).format(fmt, na_rep="–")


# ---------------------------------------------------------------- charts (Altair, validated colours)
def _axis(title=None, fmt=None, count=None, grid=True):
    extra = {"format": fmt} if fmt else {}
    if not grid:
        extra["grid"] = False
    if count:
        extra["tickCount"] = count
    return alt.Axis(title=title, labelColor=MUTED, titleColor=MUTED, domainColor=LINE, tickColor=LINE,
                    gridColor=LINE, gridOpacity=0.6, gridWidth=1, labelFontSize=11, labelPadding=6, **extra)


def _finish(chart: alt.Chart, height: int) -> alt.Chart:
    return (chart.properties(height=height, background="transparent")
            .configure_view(strokeWidth=0)
            .configure_axis(grid=True, gridDash=[], domain=False))


def show(chart) -> None:
    st.altair_chart(chart, theme=None, width="stretch")


def bar_signed(df: pd.DataFrame, label: str, value: str, height: int = 320, horizontal: bool = True,
               value_title: str = "₹") -> alt.Chart:
    """Polarity bars: gain green, loss red, zero baseline emphasised. Tooltip carries label + signed value."""
    d = df[[label, value]].copy()
    d["_dir"] = d[value].map(lambda v: "Gain" if v > 0 else "Loss" if v < 0 else "Flat")
    d["_txt"] = d[value].map(lambda v: inr(v, signed=True))
    order = d[label].tolist()
    colour = alt.Color("_dir:N", legend=None,
                       scale=alt.Scale(domain=["Gain", "Loss", "Flat"], range=[GAIN, LOSS, MUTED]))
    tip = [alt.Tooltip(f"{label}:N", title=""), alt.Tooltip("_txt:N", title=value_title)]
    if horizontal:
        enc = dict(y=alt.Y(f"{label}:N", sort=order, axis=_axis(), title=None),
                   x=alt.X(f"{value}:Q", axis=_axis(fmt=",.0f", count=5), title=None))
    else:
        enc = dict(x=alt.X(f"{label}:N", sort=order, axis=alt.Axis(labelAngle=-40, labelColor=MUTED, domainColor=LINE,
                                                                  tickColor=LINE, grid=False), title=None),
                   y=alt.Y(f"{value}:Q", axis=_axis(fmt=",.0f"), title=None))
    bars = alt.Chart(d).mark_bar(cornerRadius=4, size=14 if horizontal else 12).encode(color=colour, tooltip=tip, **enc)
    zero = alt.Chart(pd.DataFrame({"z": [0]})).mark_rule(color=MUTED, strokeWidth=1).encode(
        x="z:Q" if horizontal else alt.value(0), y="z:Q" if not horizontal else alt.value(0))
    return _finish(bars + zero, height)


def bar_plain(df: pd.DataFrame, label: str, value: str, height: int = 320, value_title: str = "%",
              fmt: str = ".1f") -> alt.Chart:
    """One series, one colour (nominal categories are never value-ramped)."""
    order = df[label].tolist()
    c = alt.Chart(df).mark_bar(cornerRadius=4, size=14, color=SERIES).encode(
        y=alt.Y(f"{label}:N", sort=order, axis=_axis(), title=None),
        x=alt.X(f"{value}:Q", axis=_axis(fmt=fmt, count=5), title=None),
        tooltip=[alt.Tooltip(f"{label}:N", title=""), alt.Tooltip(f"{value}:Q", title=value_title, format=fmt)])
    return _finish(c, height)


def equity_chart(ec: pd.DataFrame, height: int = 300) -> alt.Chart:
    """Equity line (2px, single series) with a zero rule and a hover crosshair + tooltip."""
    d = ec.reset_index().rename(columns={ec.index.name or "index": "Date"})
    d["Text"] = d["Equity"].map(lambda v: inr(v, signed=True))
    nearest = alt.selection_point(nearest=True, on="pointerover", fields=["Date"], empty=False)
    base = alt.Chart(d).encode(x=alt.X("Date:T", axis=_axis(fmt="%d %b", count=8, grid=False), title=None),
                               y=alt.Y("Equity:Q", axis=_axis(fmt=",.0f", count=6), title=None,
                                       scale=alt.Scale(nice=True, padding=12)))
    line = base.mark_line(color=SERIES, strokeWidth=2, interpolate="monotone")
    pts = base.mark_circle(color=SERIES, size=70, stroke=CARD, strokeWidth=2).encode(
        opacity=alt.condition(nearest, alt.value(1), alt.value(0)))
    rule = alt.Chart(d).mark_rule(color=MUTED, strokeWidth=1).encode(
        x="Date:T", opacity=alt.condition(nearest, alt.value(0.6), alt.value(0)),
        tooltip=[alt.Tooltip("Date:T", title="Date", format="%d %b %Y"), alt.Tooltip("Text:N", title="Cumulative P&L")]
    ).add_params(nearest)
    zero = alt.Chart(pd.DataFrame({"z": [0]})).mark_rule(color=MUTED, strokeWidth=1).encode(y="z:Q")
    return _finish(line + pts + rule + zero, height)


def drawdown_chart(ec: pd.DataFrame, height: int = 180) -> alt.Chart:
    d = ec.reset_index().rename(columns={ec.index.name or "index": "Date"})
    d["Text"] = d["Drawdown"].map(lambda v: inr(v, signed=True))
    c = alt.Chart(d).mark_area(color=LOSS, opacity=0.35, line={"color": LOSS, "strokeWidth": 2}, interpolate="monotone").encode(
        x=alt.X("Date:T", axis=_axis(fmt="%d %b", count=8, grid=False), title=None),
        y=alt.Y("Drawdown:Q", axis=_axis(fmt=",.0f", count=4), title=None),
        tooltip=[alt.Tooltip("Date:T", format="%d %b %Y"), alt.Tooltip("Text:N", title="Drawdown")])
    return _finish(c, height)


# Fixed categorical order for the four journal buckets (validated on the dark surface).
BUCKET_COLOURS = {"Equity · Intraday": "#338CED", "Equity · Swing": "#D18F00",
                  "F&O · Intraday": "#9B6BF2", "F&O · Swing": "#1FA9BD"}


def _bucket_scale(names: list[str]) -> alt.Scale:
    order = [b for b in BUCKET_COLOURS if b in names]  # colour follows the bucket, never its rank
    return alt.Scale(domain=order, range=[BUCKET_COLOURS[b] for b in order])


def bucket_equity_chart(curves: pd.DataFrame, height: int = 320) -> alt.Chart:
    """Cumulative net P&L per bucket. `curves`: columns Date, Bucket, Equity."""
    d = curves.copy()
    d["Text"] = d["Equity"].map(lambda v: inr(v, signed=True))
    sc = _bucket_scale(d["Bucket"].unique().tolist())
    line = alt.Chart(d).mark_line(strokeWidth=2, interpolate="step-after").encode(
        x=alt.X("Date:T", axis=_axis(fmt="%d %b", count=8, grid=False), title=None),
        y=alt.Y("Equity:Q", axis=_axis(fmt=",.0f", count=6), title=None, scale=alt.Scale(nice=True, padding=12)),
        color=alt.Color("Bucket:N", scale=sc, legend=alt.Legend(orient="top", title=None, labelColor=TEXT,
                                                                symbolType="stroke", symbolStrokeWidth=3)),
        tooltip=[alt.Tooltip("Date:T", format="%d %b %Y"), alt.Tooltip("Bucket:N", title="Bucket"),
                 alt.Tooltip("Text:N", title="Cumulative P&L")])
    zero = alt.Chart(pd.DataFrame({"z": [0]})).mark_rule(color=MUTED, strokeWidth=1).encode(y="z:Q")
    return _finish(line + zero, height)


def bucket_bars(df: pd.DataFrame, value: str, height: int = 190, fmt: str = ",.0f", ref: float | None = None,
                title: str | None = None) -> alt.Chart:
    """One bar per bucket for a single metric (one chart per metric: never mixed scales). `df`: Bucket, <value>."""
    d = df[["Bucket", value]].dropna().copy()
    sc = _bucket_scale(d["Bucket"].tolist())
    order = [b for b in BUCKET_COLOURS if b in set(d["Bucket"])]
    bars = alt.Chart(d).mark_bar(cornerRadius=4, size=16).encode(
        y=alt.Y("Bucket:N", sort=order, axis=_axis(), title=None),
        x=alt.X(f"{value}:Q", axis=_axis(fmt=fmt, count=4), title=None),
        color=alt.Color("Bucket:N", scale=sc, legend=None),
        tooltip=[alt.Tooltip("Bucket:N", title=""), alt.Tooltip(f"{value}:Q", title=value, format=fmt)])
    layers = bars
    if ref is not None:  # e.g. 50% win rate, profit factor 1
        layers = bars + alt.Chart(pd.DataFrame({"r": [ref]})).mark_rule(
            color=MUTED, strokeDash=[4, 3], strokeWidth=1).encode(x="r:Q")
    return _finish(layers.properties(title=alt.TitleParams(title or value, color=MUTED, fontSize=12,
                                                           anchor="start", fontWeight=500)), height)


def coach_card(level: str, title: str, body: str, action: str = "") -> None:
    """Insight card. Text can contain user-entered tag names, so everything is HTML-escaped."""
    lab = {"risk": "▼ Risk", "watch": "● Watch", "strength": "▲ Strength"}.get(level, "Note")
    e = _html.escape
    act = f'<div class="act"><b>Try:</b> {e(action)}</div>' if action else ""
    st.html(f'<div class="bl-note {e(level) if level in ("risk", "watch", "strength") else ""}"><div class="tag">{lab}</div>'
            f'<div class="ttl">{e(title)}</div><div class="txt">{e(body)}</div>{act}</div>')


def _titled(chart, title: str):
    return chart.properties(title=alt.TitleParams(title, color=MUTED, fontSize=12, anchor="start", fontWeight=500))


def signed_bars(df: pd.DataFrame, label: str, value: str, title: str, height: int = 200, horizontal: bool = True):
    return _titled(bar_signed(df[[label, value]], label, value, height=height, horizontal=horizontal,
                              value_title=value), title)


def emotion_bubbles(t: pd.DataFrame, title: str, height: int = 300):
    """x = win rate, y = average P&L per trade, bubble size = number of trades. `t` index = label."""
    d = t.reset_index().rename(columns={t.index.name or "index": "Label"})
    d["Text"] = d["Avg P&L"].map(lambda v: inr(v, signed=True))
    d["_dir"] = d["Avg P&L"].map(lambda v: "Gain" if v > 0 else "Loss")
    col = alt.Color("_dir:N", legend=None, scale=alt.Scale(domain=["Gain", "Loss"], range=[GAIN, LOSS]))
    base = alt.Chart(d).encode(
        x=alt.X("Win rate %:Q", axis=_axis("Win rate %", ".0f", 5), scale=alt.Scale(domain=[0, 100])),
        y=alt.Y("Avg P&L:Q", axis=_axis("Average ₹ per trade", ",.0f", 5), scale=alt.Scale(nice=True, padding=20)))
    pts = base.mark_circle(opacity=0.8, stroke=CARD, strokeWidth=2).encode(
        size=alt.Size("Trades:Q", scale=alt.Scale(range=[150, 1300]), legend=None), color=col,
        tooltip=[alt.Tooltip("Label:N", title=""), alt.Tooltip("Trades:Q"), alt.Tooltip("Win rate %:Q", format=".0f"),
                 alt.Tooltip("Text:N", title="Avg per trade")])
    txt = base.mark_text(dy=-16, color=TEXT, fontSize=11).encode(text="Label:N")
    zero = alt.Chart(pd.DataFrame({"z": [0]})).mark_rule(color=MUTED, strokeWidth=1).encode(y="z:Q")
    fifty = alt.Chart(pd.DataFrame({"x": [50]})).mark_rule(color=LINE, strokeDash=[4, 3]).encode(x="x:Q")
    return _titled(_finish(fifty + zero + pts + txt, height), title)


def pnl_histogram(d: pd.DataFrame, title: str, height: int = 260):
    """Distribution of per-trade net P&L, stacked by gain / loss so the tail is visible."""
    ch = alt.Chart(d).mark_bar(cornerRadius=2).encode(
        x=alt.X("net_pnl:Q", bin=alt.Bin(maxbins=24), axis=_axis("Net P&L per trade (₹)", ",.0f", 8, grid=False)),
        y=alt.Y("count():Q", axis=_axis("Trades", "d", 4)),
        color=alt.Color("Result:N", legend=None, scale=alt.Scale(domain=["Gain", "Loss"], range=[GAIN, LOSS])),
        tooltip=[alt.Tooltip("count():Q", title="Trades"), alt.Tooltip("Result:N")])
    zero = alt.Chart(pd.DataFrame({"z": [0]})).mark_rule(color=MUTED, strokeWidth=1).encode(x="z:Q")
    return _titled(_finish(ch + zero, height), title)


def pnl_calendar(d: pd.DataFrame, title: str, height: int = 230):
    """Week x weekday heatmap of daily net P&L: green gain, red loss, neutral midpoint at zero."""
    m = float(max(abs(d["Day P&L"].min()), abs(d["Day P&L"].max())) or 1)
    d = d.assign(Text=d["Day P&L"].map(lambda v: inr(v, signed=True)), Day=d["Date"].dt.strftime("%d %b"))
    days = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday"]
    ch = alt.Chart(d[d["Weekday"].isin(days)]).mark_rect(cornerRadius=3, stroke=BG, strokeWidth=2).encode(
        x=alt.X("Week:T", timeUnit="yearweek", axis=alt.Axis(title=None, format="%d %b", labelColor=MUTED, grid=False,
                                                             domain=False, ticks=False, labelAngle=0)),
        y=alt.Y("Weekday:O", sort=days, axis=alt.Axis(title=None, labelColor=MUTED, domain=False, ticks=False,
                                                       labelExpr="slice(datum.label,0,3)")),
        color=alt.Color("Day P&L:Q", legend=None, scale=alt.Scale(domain=[-m, 0, m], range=[LOSS, "#3A3659", GAIN], interpolate="rgb")),
        tooltip=[alt.Tooltip("Day:N", title="Date"), alt.Tooltip("Trades:Q"), alt.Tooltip("Text:N", title="Day P&L")])
    return _titled(_finish(ch, height), title)


class NoCandles(Exception):
    """Raised so an empty answer (often Yahoo rate-limiting) is never cached."""


@st.cache_data(ttl=3600, show_spinner="Fetching candles…")
def candles_cached(ysym: str, start, end, interval: str) -> pd.DataFrame:
    """Yahoo candles, cached for an hour per symbol / range / interval (shared by every page)."""
    from journal import candles
    c = candles.fetch(ysym, start, end, interval)
    if c.empty:
        raise NoCandles()
    return c


def candle_chart(c: pd.DataFrame, f: pd.DataFrame, intraday: bool, on_price: bool, title: str, height: int = 380):
    """Candlesticks (green up / red down) with your fills: ▲ buy / ▼ sell markers at fill time and price.
    `on_price` False (F&O on the underlying's chart): fills are vertical lines at their time, labelled with the premium.
    Fills without a time are drawn as dashed average-price lines (equity) or listed in the caption."""
    d = c.copy()
    d["Dir"] = (d["Close"] >= d["Open"]).map({True: "Up", False: "Down"})
    fmt = "%H:%M" if intraday else "%d %b"
    x = alt.X("Time:T", axis=_axis(fmt=fmt, count=8, grid=False), title=None)
    y_dom = [float(d["Low"].min()), float(d["High"].max())]
    if on_price and not f.empty:
        y_dom = [min(y_dom[0], float(f["Price"].min())), max(y_dom[1], float(f["Price"].max()))]
    y = alt.Y("Low:Q", axis=_axis(fmt=",.0f", count=6), title=None, scale=alt.Scale(domain=y_dom, nice=True, zero=False))
    col = alt.Color("Dir:N", legend=None, scale=alt.Scale(domain=["Up", "Down"], range=[GAIN, LOSS]))
    tip = [alt.Tooltip("Time:T", format="%d %b %H:%M" if intraday else "%d %b %Y"), alt.Tooltip("Open:Q", format=",.2f"),
           alt.Tooltip("High:Q", format=",.2f"), alt.Tooltip("Low:Q", format=",.2f"), alt.Tooltip("Close:Q", format=",.2f")]
    width = max(2, min(9, int(650 / max(len(d), 1))))
    wick = alt.Chart(d).mark_rule(strokeWidth=1).encode(x=x, y=y, y2="High:Q", color=col, tooltip=tip)
    body = alt.Chart(d).mark_bar(size=width).encode(x=x, y=alt.Y("Open:Q"), y2="Close:Q", color=col, tooltip=tip)
    layers = [wick, body]
    from journal.candles import markers
    timed = markers(f, 5 if intraday else 60 * 24)
    mk = alt.Scale(domain=["BUY", "SELL"], range=[SERIES, ACCENT])
    if on_price and not timed.empty:
        pts = alt.Chart(timed).mark_point(filled=True, size=190, stroke=BG, strokeWidth=1.5, opacity=1).encode(
            x="Time:T", y="Price:Q", color=alt.Color("Action:N", scale=mk, legend=alt.Legend(
                orient="top", title=None, labelColor=TEXT, symbolStrokeWidth=0)),
            shape=alt.Shape("Action:N", scale=alt.Scale(domain=["BUY", "SELL"], range=["triangle-up", "triangle-down"]),
                            legend=None),
            tooltip=[alt.Tooltip("Label:N", title="Fills"), alt.Tooltip("Time:T", format="%d %b %H:%M:%S")])
        lab = alt.Chart(timed).mark_text(dy=-15, color=TEXT, fontSize=11).encode(x="Time:T", y="Price:Q", text="Action:N")
        layers += [pts, lab]
    elif not timed.empty:  # F&O: premium is not on this price axis, mark the time only
        rules = alt.Chart(timed).mark_rule(strokeDash=[4, 3], strokeWidth=1.5).encode(
            x="Time:T", color=alt.Color("Action:N", scale=mk, legend=alt.Legend(orient="top", title=None, labelColor=TEXT)),
            tooltip=[alt.Tooltip("Label:N", title="Fill"), alt.Tooltip("Time:T", format="%d %b %H:%M:%S")])
        layers += [rules]
    untimed = f[f["Time"].isna()] if not f.empty else f
    if on_price and not untimed.empty:  # no fill times: average price lines
        avg = untimed.assign(V=untimed["Qty"] * untimed["Price"]).groupby("Action").agg(V=("V", "sum"), Q=("Qty", "sum"))
        avg = avg.assign(Price=avg["V"] / avg["Q"]).reset_index()
        avg["Label"] = avg.apply(lambda r: f"avg {r['Action'].lower()} {r['Price']:,.2f}", axis=1)
        layers += [alt.Chart(avg).mark_rule(strokeDash=[6, 4], strokeWidth=1.5).encode(
                       y="Price:Q", color=alt.Color("Action:N", scale=mk, legend=alt.Legend(orient="top", title=None,
                                                                                           labelColor=TEXT)),
                       tooltip=[alt.Tooltip("Label:N", title="")]),
                   alt.Chart(avg).mark_text(align="left", dx=4, dy=-7, color=TEXT, fontSize=11).encode(
                       x=alt.value(4), y="Price:Q", text="Label:N")]
    # candles (Up/Down) and fills (BUY/SELL) each keep their own colours
    return _titled(_finish(alt.layer(*layers).resolve_scale(color="independent"), height), title)


def empty_state(message: str) -> None:
    st.html(f'<div style="border:1px dashed {LINE};border-radius:14px;padding:26px;text-align:center;color:{MUTED}">'
            f"{message}</div>")
