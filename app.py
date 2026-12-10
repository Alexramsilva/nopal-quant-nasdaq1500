from __future__ import annotations

import re
import time
from datetime import datetime, timezone
from typing import Any

import numpy as np
import pandas as pd
import plotly.express as px
import requests
import streamlit as st
import yfinance as yf

try:
    from nopal_engine import simulate_batch
    RUST_AVAILABLE = True
    RUST_IMPORT_ERROR = ""
except Exception as exc:
    RUST_AVAILABLE = False
    RUST_IMPORT_ERROR = str(exc)


# ============================================================
# CONFIGURACIÓN
# ============================================================

st.set_page_config(
    page_title="Nopal Quant NASDAQ 1500",
    page_icon="📈",
    layout="wide",
)

NASDAQ_SCREENER_URL = "https://api.nasdaq.com/api/screener/stocks"
NASDAQ_SOURCE_URL = "https://www.nasdaqtrader.com/Trader.aspx?id=SymbolDirDefs"
TOP_N = 1500
DEFAULT_INVESTMENT = 100_000.0
CHUNK_SIZE = 50
TRADING_DAYS = 252

st.title("Nopal Quant | NASDAQ 1500")
st.caption(
    "Market Intelligence · GBM Monte Carlo · Rust + Rayon · Yahoo Finance"
)

st.markdown(
    """
    Aplicación de análisis cuantitativo de **1,500 empresas listadas en NASDAQ**.
    El universo se selecciona por capitalización bursátil; se excluyen ETF y
    otros instrumentos que no representan acciones ordinarias de empresas.
    """
)

if not RUST_AVAILABLE:
    st.error(
        "No se pudo cargar el motor Rust `nopal_engine`. "
        "En Streamlit Community Cloud verifica que `packages.txt` incluya "
        "rustc, cargo y build-essential, y que `requirements.txt` incluya `-e .`. "
        "Después reinicia el despliegue. "
        f"Detalle: {RUST_IMPORT_ERROR}"
    )
    st.stop()


# ============================================================
# UTILIDADES DEL UNIVERSO NASDAQ
# ============================================================

def parse_market_cap(value: Any) -> float:
    """Convierte valores como 2,450,000,000 o $2.45T a número."""
    if value is None:
        return 0.0

    if isinstance(value, (int, float)):
        return float(value) if np.isfinite(value) else 0.0

    text = str(value).strip().replace(",", "").replace("$", "")
    if not text or text.upper() in {"N/A", "NA", "NONE", "-"}:
        return 0.0

    multiplier = 1.0
    suffixes = {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}
    last = text[-1].upper()

    if last in suffixes:
        multiplier = suffixes[last]
        text = text[:-1].strip()

    try:
        return float(text) * multiplier
    except ValueError:
        return 0.0


def flag_is_true(value: Any) -> bool:
    return str(value).strip().lower() in {"y", "yes", "true", "1"}


NON_COMMON_PATTERN = re.compile(
    r"\b(warrants?|rights?|units?|preferred|preference shares|"
    r"debentures?|bonds?|notes?|exchange.traded funds?|"
    r"etfs?|etns?|mutual funds?|closed.end funds?|index funds?|"
    r"subscription receipts?)\b",
    re.IGNORECASE,
)


@st.cache_data(ttl=24 * 60 * 60, show_spinner=False)
def load_nasdaq_top1500() -> tuple[pd.DataFrame, str]:
    """
    Consulta el screener público de Nasdaq.
    El endpoint del screener es de uso público, pero no constituye una API
    formalmente documentada; se valida defensivamente su respuesta.
    """
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 Chrome/120 Safari/537.36"
        ),
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "en-US,en;q=0.9",
        "Origin": "https://www.nasdaq.com",
        "Referer": "https://www.nasdaq.com/",
    }

    rows: list[dict[str, Any]] = []
    offset = 0
    limit = 5000

    while True:
        response = requests.get(
            NASDAQ_SCREENER_URL,
            params={
                "tableonly": "true",
                "limit": limit,
                "offset": offset,
                "exchange": "nasdaq",
            },
            headers=headers,
            timeout=40,
        )
        response.raise_for_status()
        payload = response.json()

        data = payload.get("data") or {}
        page_rows = data.get("rows") or []

        if not page_rows:
            break

        rows.extend(page_rows)

        total_raw = data.get("totalrecords", data.get("totalRecords", 0))
        try:
            total_records = int(str(total_raw).replace(",", ""))
        except (TypeError, ValueError):
            total_records = 0

        offset += len(page_rows)
        if len(page_rows) < limit or (total_records and offset >= total_records):
            break
        if offset >= 20000:
            break

    if not rows:
        raise RuntimeError(
            "El screener de Nasdaq no devolvió registros. "
            "Puede haber cambiado el endpoint o estar temporalmente bloqueado."
        )

    frame = pd.DataFrame(rows)
    required = {"symbol", "name", "marketCap"}
    missing = required.difference(frame.columns)
    if missing:
        raise RuntimeError(
            "La respuesta del screener no contiene los campos esperados: "
            + ", ".join(sorted(missing))
        )

    # Filtrado defensivo: ETF, valores de prueba y títulos no ordinarios.
    if "isETF" in frame.columns:
        frame = frame[~frame["isETF"].map(flag_is_true)]
    if "isTestIssue" in frame.columns:
        frame = frame[~frame["isTestIssue"].map(flag_is_true)]

    frame["symbol"] = frame["symbol"].astype(str).str.strip()
    frame["name"] = frame["name"].astype(str).str.strip()
    frame["market_cap_usd"] = frame["marketCap"].map(parse_market_cap)

    frame = frame[
        (frame["symbol"] != "")
        & (frame["market_cap_usd"] > 0)
        & (~frame["name"].str.contains(NON_COMMON_PATTERN, na=False))
    ]

    frame = frame.drop_duplicates(subset=["symbol"])
    frame = frame.sort_values("market_cap_usd", ascending=False).head(TOP_N)

    if len(frame) < TOP_N:
        raise RuntimeError(
            f"El screener devolvió solamente {len(frame)} empresas elegibles "
            f"con capitalización disponible; se requieren {TOP_N}."
        )

    columns = ["symbol", "name", "market_cap_usd"]
    if "sector" in frame.columns:
        columns.append("sector")

    universe = frame[columns].rename(
        columns={
            "symbol": "Ticker",
            "name": "Empresa",
            "market_cap_usd": "Capitalización bursátil (USD)",
            "sector": "Sector",
        }
    ).reset_index(drop=True)

    as_of = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    return universe, as_of


# ============================================================
# DESCARGA DE PRECIOS EN BLOQUES
# ============================================================

@st.cache_data(ttl=6 * 60 * 60, show_spinner=False)
def download_price_chunk(
    tickers: tuple[str, ...],
    period: str,
) -> pd.DataFrame:
    """Descarga un bloque y devuelve Close ajustado por Yahoo Finance."""
    if not tickers:
        return pd.DataFrame()

    raw = yf.download(
        tickers=list(tickers),
        period=period,
        interval="1d",
        auto_adjust=True,
        group_by="ticker",
        threads=4,
        progress=False,
        timeout=35,
        multi_level_index=True,
    )

    if raw is None or raw.empty:
        return pd.DataFrame()

    close_series: dict[str, pd.Series] = {}

    for ticker in tickers:
        series = None

        if isinstance(raw.columns, pd.MultiIndex):
            level0 = raw.columns.get_level_values(0)
            level1 = raw.columns.get_level_values(1)

            try:
                if ticker in level0:
                    block = raw[ticker]
                    if "Close" in block.columns:
                        series = block["Close"]
                elif ticker in level1:
                    block = raw.xs(ticker, axis=1, level=1)
                    if "Close" in block.columns:
                        series = block["Close"]
            except (KeyError, TypeError):
                series = None
        else:
            if len(tickers) == 1 and "Close" in raw.columns:
                series = raw["Close"]

        if series is not None:
            close_series[ticker] = pd.to_numeric(
                series, errors="coerce"
            ).dropna()

    if not close_series:
        return pd.DataFrame()

    return pd.DataFrame(close_series).sort_index()


def download_all_prices(
    tickers: list[str],
    period: str,
    chunk_size: int = CHUNK_SIZE,
) -> pd.DataFrame:
    chunks = [
        tickers[i:i + chunk_size]
        for i in range(0, len(tickers), chunk_size)
    ]

    frames = []
    progress = st.progress(0.0)
    status = st.empty()

    for index, chunk in enumerate(chunks, start=1):
        status.text(
            f"Descargando bloque {index}/{len(chunks)} "
            f"({len(chunk)} símbolos)..."
        )
        result = download_price_chunk(tuple(chunk), period)
        if not result.empty:
            frames.append(result)

        progress.progress(index / len(chunks))
        # Pausa breve para reducir la presión sobre el proveedor.
        if index < len(chunks):
            time.sleep(0.25)

    progress.empty()
    status.empty()

    if not frames:
        return pd.DataFrame()

    prices = pd.concat(frames, axis=1)
    prices = prices.loc[:, ~prices.columns.duplicated()]
    return prices.sort_index()


# ============================================================
# PARÁMETROS DE LA APLICACIÓN
# ============================================================

with st.sidebar:
    st.header("Configuración")

    period_label = st.selectbox(
        "Periodo histórico",
        ["1 año", "2 años", "3 años", "5 años", "10 años"],
        index=1,
    )
    period_map = {
        "1 año": "1y",
        "2 años": "2y",
        "3 años": "3y",
        "5 años": "5y",
        "10 años": "10y",
    }
    period = period_map[period_label]

    simulations = st.number_input(
        "Simulaciones por empresa",
        min_value=100,
        max_value=50_000,
        value=10_000,
        step=1_000,
    )

    investment = st.number_input(
        "Inversión hipotética (MXN)",
        min_value=1_000.0,
        max_value=100_000_000.0,
        value=DEFAULT_INVESTMENT,
        step=10_000.0,
    )

    seed = st.number_input(
        "Semilla aleatoria",
        min_value=1,
        max_value=2_147_483_647,
        value=42,
        step=1,
    )

    chunk_size = st.select_slider(
        "Acciones por bloque de descarga",
        options=[25, 50, 75, 100],
        value=50,
    )

    run_button = st.button(
        "Ejecutar NASDAQ 1500",
        type="primary",
        use_container_width=True,
    )

st.info(
    "Universo objetivo: 1,500 empresas por capitalización bursátil. "
    "El universo se obtiene del screener de Nasdaq y se actualiza en caché "
    "cada 24 horas."
)

# ============================================================
# MODELO MATEMÁTICO
# ============================================================

with st.expander("Modelo matemático y metodología"):
    st.latex(r"r_t=\ln\left(\frac{S_t}{S_{t-1}}\right)")
    st.latex(r"\widehat{\mu}_{\log}=252\,\overline{r}")
    st.latex(r"\widehat{\sigma}=\sqrt{252}\,s_r")
    st.latex(
        r"\ln\left(\frac{S_T}{S_0}\right)="
        r"\widehat{\mu}_{\log}T+\widehat{\sigma}\sqrt{T}Z,"
        r"\quad Z\sim N(0,1)"
    )
    st.write(
        """
        La media estimada corresponde al rendimiento logarítmico. Por eso,
        el motor utiliza directamente esa media en la ecuación de log-precios.
        En la parametrización GBM clásica, el drift aritmético equivalente es
        μ = μ_log + ½σ². Esto evita restar dos veces el término de corrección
        de Itô al estimar μ a partir de rendimientos logarítmicos.
        """
    )
    st.write(
        """
        VaR 95%: pérdida asociada al percentil 5 de los rendimientos simulados.
        CVaR 95%: pérdida media de la peor cola del 5% de escenarios.
        La inversión se expresa en MXN; el modelo no incorpora variaciones
        del tipo de cambio USD/MXN.
        """
    )


# ============================================================
# EJECUCIÓN
# ============================================================

if run_button:
    try:
        with st.spinner("Consultando universo de empresas NASDAQ..."):
            universe, universe_as_of = load_nasdaq_top1500()

        st.success(
            f"Universo cargado: {len(universe):,} empresas. "
            f"Fecha de consulta: {universe_as_of}."
        )

        tickers = universe["Ticker"].tolist()
        market_caps = universe.set_index("Ticker")[
            "Capitalización bursátil (USD)"
        ].to_dict()
        names = universe.set_index("Ticker")["Empresa"].to_dict()

        with st.spinner(
            "Descargando históricos de precios. La primera ejecución "
            "puede tardar; los bloques se guardarán en caché."
        ):
            close = download_all_prices(
                tickers=tickers,
                period=period,
                chunk_size=int(chunk_size),
            )

        if close.empty:
            st.error("Yahoo Finance no devolvió precios históricos.")
            st.stop()

        # Estimación de parámetros con rendimientos logarítmicos.
        valid_tickers = []
        s0_values = []
        mu_log_values = []
        sigma_values = []
        latest_prices = {}
        observations = {}

        for ticker in tickers:
            if ticker not in close.columns:
                continue

            price = close[ticker].dropna()
            if len(price) < 31:
                continue

            log_returns = np.log(price / price.shift(1)).dropna()
            if len(log_returns) < 30:
                continue

            s0 = float(price.iloc[-1])
            mu_log_annual = float(log_returns.mean() * TRADING_DAYS)
            sigma_annual = float(
                log_returns.std(ddof=1) * np.sqrt(TRADING_DAYS)
            )

            if not (
                np.isfinite(s0)
                and s0 > 0
                and np.isfinite(mu_log_annual)
                and np.isfinite(sigma_annual)
                and sigma_annual >= 0
            ):
                continue

            valid_tickers.append(ticker)
            s0_values.append(s0)
            mu_log_values.append(mu_log_annual)
            sigma_values.append(sigma_annual)
            latest_prices[ticker] = s0
            observations[ticker] = len(log_returns)

        if not valid_tickers:
            st.error(
                "No hubo empresas con suficientes precios históricos válidos."
            )
            st.stop()

        st.write(
            f"Empresas con históricos válidos: **{len(valid_tickers):,} "
            f"de {TOP_N:,}**."
        )

        # Motor Rust + Rayon: procesamiento paralelo por empresa.
        with st.spinner(
            f"Ejecutando {int(simulations):,} simulaciones para "
            f"{len(valid_tickers):,} empresas en Rust..."
        ):
            rust_results = simulate_batch(
                s0_values,
                mu_log_values,
                sigma_values,
                int(simulations),
                TRADING_DAYS,
                float(investment),
                int(seed),
            )

        rows = []
        for i, ticker in enumerate(valid_tickers):
            (
                mean_return,
                median,
                mean_final_value,
                mean_gain,
                var95,
                cvar95,
                p5,
                p95,
                probability_gain,
            ) = rust_results[i]

            rows.append(
                {
                    "Ticker": ticker,
                    "Empresa": names.get(ticker, ""),
                    "Capitalización bursátil (USD)": market_caps.get(
                        ticker, np.nan
                    ),
                    "Rendimiento promedio": mean_return,
                    "Mediana": median,
                    "Valor final promedio (MXN)": mean_final_value,
                    "Ganancia promedio (MXN)": mean_gain,
                    "VaR 95% (MXN)": var95,
                    "CVaR 95% (MXN)": cvar95,
                    "P5": p5,
                    "P95": p95,
                    "Probabilidad de ganancia": probability_gain,
                    "μ log anual": mu_log_values[i],
                    "σ anual": sigma_values[i],
                    "Precio actual (USD)": latest_prices[ticker],
                    "Observaciones": observations[ticker],
                    "Días simulados": TRADING_DAYS,
                    "Simulaciones": int(simulations),
                }
            )

        results = pd.DataFrame(rows).sort_values(
            "Rendimiento promedio", ascending=False
        ).reset_index(drop=True)
        results.insert(0, "Ranking", np.arange(1, len(results) + 1))

        st.session_state["nq1500_results"] = results
        st.session_state["nq1500_universe"] = universe
        st.session_state["nq1500_meta"] = {
            "universe_as_of": universe_as_of,
            "period": period_label,
            "simulations": int(simulations),
            "investment": float(investment),
            "seed": int(seed),
            "valid_count": len(valid_tickers),
        }

    except Exception as exc:
        st.error(f"No se pudo completar el análisis: {exc}")
        st.caption(
            "Si el error procede del screener de Nasdaq o de Yahoo Finance, "
            "intenta nuevamente más tarde. Los proveedores pueden limitar "
            "solicitudes o modificar sus respuestas."
        )


# ============================================================
# PRESENTACIÓN DE RESULTADOS
# ============================================================

if "nq1500_results" in st.session_state:
    results = st.session_state["nq1500_results"]
    meta = st.session_state["nq1500_meta"]

    st.divider()
    st.header("Ranking cuantitativo NASDAQ 1500")

    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Empresas analizadas", f"{len(results):,}")
    c2.metric("Simulaciones por empresa", f"{meta['simulations']:,}")
    c3.metric(
        "Horizonte",
        f"{TRADING_DAYS} días",
    )
    c4.metric(
        "Inversión hipotética",
        f"${meta['investment']:,.0f} MXN",
    )

    st.caption(
        f"Universo consultado: {meta['universe_as_of']} · "
        f"Histórico: {meta['period']} · Semilla: {meta['seed']}"
    )

    top = results.head(30).copy()
    top["Rendimiento (%)"] = top["Rendimiento promedio"] * 100

    fig = px.bar(
        top.sort_values("Rendimiento (%)", ascending=True),
        x="Rendimiento (%)",
        y="Ticker",
        orientation="h",
        hover_data=["Empresa", "Capitalización bursátil (USD)"],
        title="Top 30 por rendimiento promedio simulado",
        template="plotly_dark",
    )
    fig.update_layout(height=850, yaxis_title="")
    st.plotly_chart(fig, use_container_width=True)

    st.subheader("Tabla de resultados")
    display = results.copy()

    percentage_columns = [
        "Rendimiento promedio",
        "Mediana",
        "P5",
        "P95",
        "Probabilidad de ganancia",
        "μ log anual",
        "σ anual",
    ]
    money_columns = [
        "Valor final promedio (MXN)",
        "Ganancia promedio (MXN)",
        "VaR 95% (MXN)",
        "CVaR 95% (MXN)",
    ]

    for column in percentage_columns:
        display[column] = display[column].map(
            lambda x: f"{x:.2%}" if pd.notna(x) else ""
        )

    for column in money_columns:
        display[column] = display[column].map(
            lambda x: f"${x:,.2f}" if pd.notna(x) else ""
        )

    display["Capitalización bursátil (USD)"] = display[
        "Capitalización bursátil (USD)"
    ].map(lambda x: f"${x:,.0f}" if pd.notna(x) else "")

    display["Precio actual (USD)"] = display["Precio actual (USD)"].map(
        lambda x: f"${x:,.2f}" if pd.notna(x) else ""
    )

    st.dataframe(
        display,
        use_container_width=True,
        hide_index=True,
        height=650,
    )

    st.subheader("Primer lugar del ranking")
    first = results.iloc[0]
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Empresa", first["Ticker"])
    c2.metric("Rendimiento promedio", f"{first['Rendimiento promedio']:.2%}")
    c3.metric(
        "Probabilidad de ganancia",
        f"{first['Probabilidad de ganancia']:.2%}",
    )
    c4.metric("CVaR 95%", f"${first['CVaR 95% (MXN)']:,.2f}")

    csv = results.to_csv(index=False).encode("utf-8-sig")
    st.download_button(
        "Descargar ranking completo CSV",
        data=csv,
        file_name="nopal_quant_nasdaq1500_gbm.csv",
        mime="text/csv",
        use_container_width=True,
    )

    with st.expander("Universo de empresas utilizado"):
        st.dataframe(
            st.session_state["nq1500_universe"],
            use_container_width=True,
            hide_index=True,
        )

    st.warning(
        """
        **Interpretación:** el ranking ordena por rendimiento promedio
        simulado bajo GBM. No es una predicción ni una recomendación de compra.
        Los parámetros se estiman con datos históricos; los escenarios no
        incorporan saltos, cambios de régimen, costos de transacción, impuestos
        ni variaciones USD/MXN. Yahoo Finance puede limitar descargas y no
        garantiza disponibilidad ni integridad de datos.
        """
    )

    st.caption(
        "Fuentes: Nasdaq Screener para universo y capitalización; "
        "Yahoo Finance mediante yfinance para precios históricos. "
        "El endpoint público del screener puede cambiar."
    )
else:
    st.caption(
        "Configura los parámetros en el panel lateral y pulsa "
        "«Ejecutar NASDAQ 1500» para comenzar."
    )
