import time
import requests
import numpy as np
import pandas as pd
import streamlit as st
import yfinance as yf
import plotly.express as px

st.set_page_config(page_title="Nopal Quant NASDAQ 1500", page_icon="📊", layout="wide")

try:
    from nopal_engine import simulate_batch
except Exception as exc:
    st.error("No se pudo cargar el motor Rust `nopal_engine`.")
    st.code(f"Detalle: {exc}")
    st.info("Revisa que el repositorio incluya Cargo.toml y src/lib.rs, y que Streamlit haya completado la compilación Maturin.")
    st.stop()

NASDAQ_URL = "https://api.nasdaq.com/api/screener/stocks"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Origin": "https://www.nasdaq.com",
    "Referer": "https://www.nasdaq.com/",
    "Sec-Fetch-Site": "same-site",
    "Sec-Fetch-Mode": "cors",
    "Sec-Fetch-Dest": "empty",
}


@st.cache_data(ttl=24 * 60 * 60, show_spinner=False)
def load_nasdaq_companies(limit=1500):
    """Obtiene empresas Nasdaq y las ordena por capitalización bursátil."""
    rows = []
    offset = 0
    page_size = 5000

    with requests.Session() as session:
        session.headers.update(HEADERS)

        while len(rows) < limit:
            params = {
                "tableonly": "true",
                "limit": page_size,
                "offset": offset,
                "download": "true",
                "exchange": "nasdaq",
            }

            batch = None
            last_error = None

            for attempt in range(3):
                try:
                    response = session.get(
                        NASDAQ_URL,
                        params=params,
                        timeout=45,
                    )
                    response.raise_for_status()
                    payload = response.json()
                    data = payload.get("data") or {}

                    # Nasdaq normalmente devuelve data.rows; se contempla
                    # también la estructura anidada data.table.rows.
                    batch = data.get("rows") or []
                    if not batch and isinstance(data.get("table"), dict):
                        batch = data["table"].get("rows") or []

                    if not batch:
                        status = payload.get("status") or {}
                        raise RuntimeError(
                            "Nasdaq respondió sin filas. "
                            f"HTTP {response.status_code}; "
                            f"status={status}; "
                            f"data_keys={list(data.keys())}; "
                            f"respuesta={response.text[:400]}"
                        )
                    break

                except Exception as exc:
                    last_error = str(exc)
                    batch = None
                    if attempt < 2:
                        time.sleep(2 * (attempt + 1))

            if batch is None:
                raise RuntimeError(
                    "No fue posible obtener datos del screener de Nasdaq "
                    f"después de 3 intentos. Último error: {last_error}"
                )

            rows.extend(batch)
            if len(batch) < page_size:
                break
            offset += page_size

    df = pd.DataFrame(rows)
    if df.empty:
        raise RuntimeError(
            "Nasdaq no devolvió empresas. Comprueba el acceso al endpoint "
            "desde Streamlit Cloud e inténtalo nuevamente."
        )

    if "symbol" not in df.columns:
        raise RuntimeError(
            "La respuesta de Nasdaq no contiene la columna symbol. "
            f"Columnas recibidas: {list(df.columns)}"
        )

    # Algunas respuestas pueden nombrar la capitalización market_cap
    # y otras marketCap.
    market_cap_column = next(
        (col for col in ("marketCap", "market_cap") if col in df.columns),
        None,
    )
    if market_cap_column is None:
        raise RuntimeError(
            "La respuesta de Nasdaq no contiene la capitalización bursátil. "
            f"Columnas recibidas: {list(df.columns)}"
        )

    df["market_cap_num"] = pd.to_numeric(
        df[market_cap_column].astype(str).str.replace(r"[$,]", "", regex=True),
        errors="coerce",
    )

    # Excluir instrumentos que no representan acciones ordinarias cuando
    # la información del screener permite identificarlos.
    excluded = r"\b(ETF|ETN|WARRANT|RIGHTS?|UNITS?|PREFERRED|DEPOSITARY)\b"
    if "name" in df.columns:
        df = df[
            ~df["name"].astype(str).str.contains(
                excluded, case=False, regex=True, na=False
            )
        ]
    if "isETF" in df.columns:
        df = df[
            df["isETF"].astype(str).str.lower().isin(["false", "0", "no"])
        ]
    if "isTestIssue" in df.columns:
        df = df[
            df["isTestIssue"].astype(str).str.lower().isin(["false", "0", "no"])
        ]

    df = df.dropna(subset=["market_cap_num"])
    df = df.drop_duplicates(subset=["symbol"])
    df = df.sort_values("market_cap_num", ascending=False).head(limit)

    df = df.rename(
        columns={
            "symbol": "Ticker",
            "name": "Empresa",
            market_cap_column: "Capitalización reportada",
        }
    )
    return df[
        [
            col for col in
            ["Ticker", "Empresa", "Capitalización reportada", "market_cap_num"]
            if col in df.columns
        ]
    ].reset_index(drop=True)

@st.cache_data(ttl=6 * 60 * 60, show_spinner=False)
def download_prices(tickers, period):
    data = yf.download(
        tickers=tickers,
        period=period,
        interval="1d",
        auto_adjust=True,
        group_by="ticker",
        threads=True,
        progress=False,
    )
    output = {}
    if data.empty:
        return output
    if isinstance(data.columns, pd.MultiIndex):
        first_level = set(data.columns.get_level_values(0))
        second_level = set(data.columns.get_level_values(1))
        for ticker in tickers:
            try:
                if ticker in first_level:
                    series = data[ticker]["Close"]
                elif ticker in second_level:
                    series = data.xs(ticker, axis=1, level=1)["Close"]
                else:
                    continue
                series = series.dropna()
                if not series.empty:
                    output[ticker] = series
            except (KeyError, TypeError):
                continue
    else:
        if len(tickers) == 1 and "Close" in data:
            output[tickers[0]] = data["Close"].dropna()
    return output

st.title("Nopal Quant NASDAQ 1500")
st.caption("Selección dinámica de empresas Nasdaq por capitalización bursátil y simulación Monte Carlo GBM acelerada con Rust.")
st.warning("El universo es una selección calculada con los datos disponibles de Nasdaq; no es un índice oficial. La clasificación de instrumentos debe validarse antes de usarla para decisiones de inversión.")

with st.sidebar:
    st.header("Parámetros")
    universe_size = st.selectbox("Empresas por capitalización", [100, 250, 500, 1000, 1500], index=4)
    period = st.selectbox("Historial", ["1y", "2y", "5y"], index=1)
    simulations = st.select_slider("Simulaciones por empresa", options=[1000, 2500, 5000, 10000, 20000], value=10000)
    days = st.selectbox("Horizonte (días bursátiles)", [21, 63, 126, 252], index=3)
    investment = st.number_input("Inversión hipotética (MXN)", min_value=1000.0, value=100000.0, step=10000.0)
    seed = st.number_input("Semilla aleatoria", min_value=0, value=42, step=1)
    max_assets = st.selectbox("Máximo de empresas a procesar", [50, 100, 250, 500, 1500], index=4)

if st.button("Actualizar universo y ejecutar simulación", type="primary", use_container_width=True):
    st.cache_data.clear()
    st.rerun()

try:
    with st.spinner("Consultando el universo Nasdaq..."):
        universe = load_nasdaq_companies(universe_size)
    st.success(f"Universo obtenido: {len(universe):,} empresas candidatas.")
    st.dataframe(universe.head(20), use_container_width=True, hide_index=True)

    selected = universe.head(min(max_assets, len(universe))).copy()
    tickers = selected["Ticker"].astype(str).tolist()
    if len(tickers) > 0:
        all_prices = {}
        progress = st.progress(0, text="Descargando precios históricos...")
        chunk_size = 50
        chunks = [tickers[i:i + chunk_size] for i in range(0, len(tickers), chunk_size)]
        for idx, chunk in enumerate(chunks):
            all_prices.update(download_prices(tuple(chunk), period))
            progress.progress((idx + 1) / len(chunks), text=f"Descargando bloque {idx + 1} de {len(chunks)}...")
        progress.empty()

        records = []
        for ticker, prices in all_prices.items():
            prices = pd.to_numeric(prices, errors="coerce").dropna()
            log_returns = np.log(prices / prices.shift(1)).dropna()
            if len(log_returns) < 60 or prices.iloc[-1] <= 0:
                continue
            records.append({
                "Ticker": ticker,
                "Precio": float(prices.iloc[-1]),
                "mu_log": float(log_returns.mean() * 252),
                "sigma": float(log_returns.std(ddof=1) * np.sqrt(252)),
                "Observaciones": int(len(log_returns)),
            })
        params = pd.DataFrame(records)
        if params.empty:
            st.error("No se obtuvieron suficientes precios históricos para simular.")
            st.stop()

        with st.spinner(f"Ejecutando {simulations:,} simulaciones por empresa con Rust..."):
            metrics = simulate_batch(
                params["Precio"].astype(float).tolist(),
                params["mu_log"].astype(float).tolist(),
                params["sigma"].astype(float).tolist(),
                int(simulations), int(days), float(investment), int(seed)
            )
        metric_columns = ["Rendimiento medio", "Rendimiento mediano", "Valor final medio MXN", "Ganancia media MXN", "VaR 95%", "CVaR 95%", "Percentil 5%", "Percentil 95%", "Probabilidad de ganancia"]
        results = pd.concat([params.reset_index(drop=True), pd.DataFrame(metrics, columns=metric_columns)], axis=1)
        results = results.sort_values("Rendimiento medio", ascending=False).reset_index(drop=True)

        st.subheader("Resultados de simulación")
        st.caption(f"Empresas simuladas: {len(results):,} | Simulaciones por empresa: {simulations:,} | Horizonte: {days} días bursátiles")
        display = results.copy()
        for col in ["Rendimiento medio", "Rendimiento mediano", "VaR 95%", "CVaR 95%", "Percentil 5%", "Percentil 95%", "Probabilidad de ganancia"]:
            display[col] = display[col].map(lambda x: f"{x:.2%}")
        for col in ["Valor final medio MXN", "Ganancia media MXN"]:
            display[col] = display[col].map(lambda x: f"${x:,.2f}")
        st.dataframe(display, use_container_width=True, hide_index=True)
        chart = px.bar(results.head(25), x="Ticker", y="Rendimiento medio", title="25 empresas con mayor rendimiento medio simulado")
        st.plotly_chart(chart, use_container_width=True)
        st.download_button("Descargar resultados CSV", results.to_csv(index=False).encode("utf-8-sig"), "nopal_quant_nasdaq1500.csv", "text/csv")
except Exception as exc:
    st.error("No se pudo completar el análisis.")
    st.exception(exc)

st.caption("Modelo GBM con parámetros estimados de rendimientos logarítmicos diarios. Resultados hipotéticos; no constituyen una recomendación de inversión.")
