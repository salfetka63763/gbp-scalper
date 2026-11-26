import locale
import pytz
from datetime import datetime
import streamlit as st
import yfinance as yf
import pandas as pd
import numpy as np
from streamlit_autorefresh import st_autorefresh
import plotly.graph_objects as go
from plotly.subplots import make_subplots

# --- НАСТРОЙКА ЛОКАЛИ (РУССКИЙ ЯЗЫК) ---
try:
    locale.setlocale(locale.LC_TIME, 'ru_RU.UTF-8')
except locale.Error:
    try:
        locale.setlocale(locale.LC_TIME, 'Russian_Russia.1251')
    except locale.Error:
        pass

st.set_page_config(page_title="GBP/USD Скальпер", layout="wide", initial_sidebar_state="collapsed")

# --- CSS ДЛЯ СЖАТИЯ ОТСТУПОВ ---
st.markdown("""
    <style>
        .block-container {padding-top: 1rem; padding-bottom: 0rem;}
        header {visibility: hidden;}
        #MainMenu {visibility: hidden;}
        footer {visibility: hidden;}
        [data-testid="stMetricValue"] {font-size: 1.5rem;}
        [data-testid="stMetricLabel"] {font-size: 0.8rem;}
        h1, h2, h3 {margin-top: 0px; margin-bottom: 5px;}
        /* Убираем отступ у выпадающего списка, чтобы ровно встал в линию */
        [data-testid="stSelectbox"] {margin-top: -10px;}
    </style>
""", unsafe_allow_html=True)

# --- ВЕРХНЯЯ ПАНЕЛЬ (ЧАСЫ, ТАЙМФРЕЙМ, ОБНОВЛЕНИЕ) ---
col_time1, col_time2, col_interval, col_btn, col_space = st.columns([1, 1, 1, 1, 2])

local_tz = datetime.now().astimezone().tzinfo
local_time = datetime.now(local_tz)
col_time1.metric("🕒 Ваше время", local_time.strftime("%H:%M:%S"))

london_tz = pytz.timezone('Europe/London')
london_time = datetime.now(london_tz)
col_time2.metric("🇬🇧 Лондон (биржа)", london_time.strftime("%H:%M:%S"))

with col_interval:
    st.markdown('<div style="margin-top: 10px;"></div>', unsafe_allow_html=True)
    interval = st.selectbox("Таймфрейм", ["1m", "5m", "15m", "30m"], index=1, label_visibility="collapsed")

with col_btn:
    st.markdown('<div style="margin-top: 10px;"></div>', unsafe_allow_html=True)
    if st.button("🔄 Обновить", use_container_width=True):
        st.cache_data.clear()

# --- БОКОВАЯ ПАНЕЛЬ (ТОЛЬКО ПАРАМЕТРЫ) ---
with st.sidebar:
    st.header("⚙️ Параметры")
    rsi_period = st.number_input("Период RSI", value=14, min_value=2, max_value=50)
    bb_period = st.number_input("Период Bollinger Bands", value=20, min_value=5, max_value=100)
    bb_std = st.number_input("Стандартное отклонение BB", value=2.0, min_value=0.5, max_value=5.0, step=0.1)
    ema_fast = st.number_input("Быстрая EMA", value=9, min_value=2, max_value=100)
    ema_slow = st.number_input("Медленная EMA", value=21, min_value=2, max_value=200)
    bb_min_width_pct = st.number_input("Мин. ширина BB (%)", value=0.15, min_value=0.01, max_value=1.0, step=0.01)
    lookback = st.slider("Количество свечей", 50, 500, 150)

# --- УМНОЕ СИНХРОННОЕ АВТООБНОВЛЕНИЕ ---
refresh_seconds = 300
if interval == "1m": refresh_seconds = 60
elif interval == "5m": refresh_seconds = 300
elif interval == "15m": refresh_seconds = 900
elif interval == "30m": refresh_seconds = 1800

refresh_ms = (refresh_seconds + 2) * 1000
st_autorefresh(interval=refresh_ms, limit=None, key="sync_refresh")

# --- ЗАГРУЗКА ДАННЫХ ---
@st.cache_data(ttl=refresh_seconds)
def load_data(ticker, interval, lookback):
    period = "1d" if interval == "1m" else "5d"
    df = yf.download(ticker, period=period, interval=interval, progress=False, auto_adjust=True)
    if df.empty:
        return None
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    return df.tail(lookback)

with st.spinner("Загружаю данные GBP/USD…"):
    df = load_data("GBPUSD=X", interval, lookback)

if df is None or df.empty:
    st.error("❌ Не удалось загрузить данные. yfinance может быть временно недоступен.")
    st.stop()

# --- РАСЧЕТ ИНДИКАТОРОВ ---
close = df["Close"].copy()
delta = close.diff()
gain = delta.clip(lower=0)
loss = -delta.clip(upper=0)
avg_gain = gain.ewm(alpha=1/rsi_period, min_periods=rsi_period).mean()
avg_loss = loss.ewm(alpha=1/rsi_period, min_periods=rsi_period).mean()
rs = avg_gain / avg_loss.replace(0, np.nan)
df["RSI"] = 100 - (100 / (1 + rs))

df["BB_Mid"] = close.rolling(bb_period).mean()
df["BB_Std"] = close.rolling(bb_period).std()
df["BB_Upper"] = df["BB_Mid"] + bb_std * df["BB_Std"]
df["BB_Lower"] = df["BB_Mid"] - bb_std * df["BB_Std"]
df["BB_Width_Pct"] = (df["BB_Upper"] - df["BB_Lower"]) / df["BB_Mid"] * 100

df["EMA_Fast"] = close.ewm(span=ema_fast, adjust=False).mean()
df["EMA_Slow"] = close.ewm(span=ema_slow, adjust=False).mean()

latest = df.iloc[-1]
price = latest["Close"]
rsi_val = latest["RSI"]
bb_upper = latest["BB_Upper"]
bb_lower = latest["BB_Lower"]
bb_width = latest["BB_Width_Pct"]
ema_f = latest["EMA_Fast"]
ema_s = latest["EMA_Slow"]

# --- ЛОГИКА СИГНАЛА ---
signal = "⏳ Ожидание"
reason = ""

if pd.isna(rsi_val) or pd.isna(bb_upper) or pd.isna(bb_width):
    signal = "⚠️ Недостаточно данных"
    reason = "Свечей не хватает."
else:
    bb_wide_enough = bb_width >= bb_min_width_pct
    touch_lower = price <= bb_lower
    touch_upper = price >= bb_upper
    rsi_oversold = rsi_val < 30
    rsi_overbought = rsi_val > 70

    if not bb_wide_enough:
        signal = "⏳ Ожидание (BB узкие)"
        reason = f"Ширина {bb_width:.3f}% < {bb_min_width_pct}%."
    elif rsi_oversold and touch_lower:
        signal = "🟢 Лонг (Long)"
        reason = f"RSI {rsi_val:.1f} < 30 и цена у нижней полосы."
    elif rsi_overbought and touch_upper:
        signal = "🔴 Шорт (Short)"
        reason = f"RSI {rsi_val:.1f} > 70 и цена у верхней полосы."
    else:
        signal = "⏳ Ожидание"
        reason = "Нет условий."

def get_humor(sig, rsi, bb_w):
    if "Недостаточно" in sig: return "📉 Мало данных."
    if "BB узкие" in sig: return f"😴 BB сжались ({bb_w:.3f}%). Рынок спит."
    if "Лонг" in sig:
        if rsi < 25: return "🩸 Ловите нож? Стоп-лосс обязателен."
        return "🟢 Условия сошлись. Не гонитесь за ценой."
    if "Шорт" in sig:
        if rsi > 75: return "🚀 Оно может лететь дальше. Осторожно."
        return "🔴 Сигнал есть. Помните про задержку."
    return "⏳ Ничего нет. Отдых — часть трейдинга."

humor = get_humor(signal, rsi_val, bb_width)

# --- ОСНОВНОЙ БЛОК (Плотный вывод) ---
col1, col2, col3, col4 = st.columns(4)
col1.metric("💰 Цена GBP/USD", f"{price:.5f}")
col2.metric("📊 RSI", f"{rsi_val:.1f}" if not pd.isna(rsi_val) else "N/A")
col3.metric("📏 Ширина BB", f"{bb_width:.3f}%" if not pd.isna(bb_width) else "N/A")
col4.metric("📈 EMA разница", f"{(ema_f - ema_s):.5f}" if not pd.isna(ema_f) else "N/A", 
            delta="быстрая выше" if ema_f > ema_s else "медленная выше" if not pd.isna(ema_s) else None)

col_sig, col_humor = st.columns([1, 1])
with col_sig:
    if "Лонг" in signal:
        st.success(f"### {signal}")
    elif "Шорт" in signal:
        st.error(f"### {signal}")
    elif "Недостаточно" in signal:
        st.warning(f"### {signal}")
    else:
        st.info(f"### {signal}")
    st.caption(reason)

with col_humor:
    st.info(f"**💬 Комментарий:**\n\n{humor}")

# --- ГРАФИК (В гармошке, чтобы не мешал) ---
with st.expander("📈 Показать график (Свечи + BB + RSI)"):
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.05, 
        row_heights=[0.7, 0.3], subplot_titles=("Цена и Bollinger Bands", "RSI")
    )
    
    fig.add_trace(go.Candlestick(
        x=df.index, open=df['Open'], high=df['High'], low=df['Low'], close=df['Close'],
        name="GBP/USD", increasing_line_color='#00FF00', decreasing_line_color='#FF0000'
    ), row=1, col=1)
    
        # Верхняя полоса Боллинджера
    fig.add_trace(go.Scatter(x=df.index, y=df['BB_Upper'], line=dict(color='rgba(255, 255, 255, 0.5)', width=1), name="BB Верх"), row=1, col=1)
    # Нижняя полоса с прозрачной заливкой (10% непрозрачности)
    fig.add_trace(go.Scatter(x=df.index, y=df['BB_Lower'], line=dict(color='rgba(255, 255, 255, 0.5)', width=1), name="BB Низ", fill='tonexty', fillcolor='rgba(255, 255, 255, 0.05)'), row=1, col=1)
    
    fig.add_trace(go.Scatter(x=df.index, y=df['EMA_Fast'], line=dict(color='cyan', width=1), name="EMA 9"), row=1, col=1)
    fig.add_trace(go.Scatter(x=df.index, y=df['EMA_Slow'], line=dict(color='magenta', width=1), name="EMA 21"), row=1, col=1)
    
    fig.add_trace(go.Scatter(x=df.index, y=df['RSI'], line=dict(color='yellow', width=1), name="RSI"), row=2, col=1)
    fig.add_hline(y=70, line_dash="dash", line_color="red", row=2, col=1)
    fig.add_hline(y=30, line_dash="dash", line_color="green", row=2, col=1)
    
    fig.update_layout(
        template="plotly_dark", height=500, margin=dict(l=10, r=10, t=30, b=10),
        xaxis_rangeslider_visible=False, showlegend=True,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1)
    )
    fig.update_xaxes(rangebreaks=[dict(bounds=["sat", "mon"])])
    st.plotly_chart(fig, use_container_width=True)

# --- ВТОРОСТЕПЕННОЕ (В гармошках) ---
with st.expander("🔄 Как работает автообновление?"):
    st.write("Данные и график автоматически обновляются синхронно с закрытием выбранной свечи (плюс 2 секунды запаса, чтобы yfinance успел обновить данные). Вам не нужно нажимать F5 или обновлять страницу вручную.")

with st.expander("⚠️ Внимание: задержка данных yfinance"):
    data_time = df.index[-1]
    data_time_str = data_time.strftime("%d %B %Y, %H:%M") if hasattr(data_time, "strftime") else str(data_time)
    st.warning(f"Данные отстают на 15+ минут. Время последней свечи: **{data_time_str}**.")

with st.expander("📋 Последние 10 свечей с индикаторами"):
    show_cols = ["Close", "RSI", "BB_Upper", "BB_Mid", "BB_Lower", "BB_Width_Pct", "EMA_Fast", "EMA_Slow"]
    available_cols = [c for c in show_cols if c in df.columns]
    st.dataframe(df[available_cols].tail(10).style.format({
        "Close": "{:.5f}", "RSI": "{:.1f}", "BB_Upper": "{:.5f}", "BB_Mid": "{:.5f}", 
        "BB_Lower": "{:.5f}", "BB_Width_Pct": "{:.3f}%", "EMA_Fast": "{:.5f}", "EMA_Slow": "{:.5f}",
    }))