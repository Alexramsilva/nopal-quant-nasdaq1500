# Nopal Quant NASDAQ 1500

Aplicación Streamlit que:
1. Consulta empresas listadas en NASDAQ.
2. Excluye ETF, valores de prueba y tipos de instrumentos no ordinarios.
3. Ordena por capitalización bursátil y selecciona las 1,500 mayores.
4. Descarga precios históricos con yfinance en bloques.
5. Estima media y volatilidad de rendimientos logarítmicos.
6. Ejecuta simulaciones GBM terminales en paralelo con Rust + Rayon.
7. Calcula rendimiento promedio, mediana, P5/P95, VaR 95%, CVaR 95% y probabilidad de ganancia.
8. Presenta ranking y descarga CSV.

## Requisitos

- Python 3.10 o superior.
- Rust 1.85 o superior.
- Cargo.
- Linux, macOS o Windows con herramientas de compilación C/C++ disponibles.

## Instalación en Linux / Google Cloud VM

```bash
sudo apt update
sudo apt install -y build-essential curl python3-venv python3-dev

# Instalar Rust si todavía no está instalado:
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
source "$HOME/.cargo/env"

rustc --version
cargo --version
```

Desde la carpeta del proyecto:

```bash
python3 -m venv .venv
source .venv/bin/activate

pip install --upgrade pip
pip install -r requirements.txt

maturin develop --release

streamlit run app.py
```

Abrir `http://localhost:8501`.

## Instalación en Google Colab

Colab no es el entorno recomendado para descargar y analizar 1,500 tickers. Para una prueba pequeña se puede instalar Rust y compilar el módulo, pero una VM o Cloud Run con recursos configurados será más apropiado para el proceso completo.

## Cómo funciona el motor Rust

`src/lib.rs` ejecuta las simulaciones por activo usando Rayon. Cada activo recibe una semilla determinista independiente para que los resultados sean reproducibles aunque cambie el orden de ejecución de los hilos.

La simulación usa rendimientos logarítmicos:

```text
ln(ST/S0) = mu_log * T + sigma * sqrt(T) * Z
```

Esto es consistente con estimar `mu_log` directamente a partir del promedio de los rendimientos logarítmicos históricos. En la notación GBM con drift aritmético, el parámetro equivalente es `mu = mu_log + 0.5*sigma^2`.

## Universo de acciones

El proyecto usa el screener público de Nasdaq para obtener símbolo, nombre y capitalización bursátil. El endpoint público no está documentado como una API estable, por lo que el programa valida los campos y muestra un error explícito si la respuesta cambia.

La selección de 1,500 empresas se realiza sobre la capitalización disponible en el momento de consulta. No equivale a un índice oficial Nasdaq-1500 ni a una composición histórica. ADRs que representan acciones de empresas pueden permanecer en el universo.

## Descargas de Yahoo Finance

Las descargas se realizan en bloques de 50 símbolos por defecto y se almacenan en caché durante seis horas. Si Yahoo Finance limita solicitudes, intenta ejecutar de nuevo más tarde o reducir el tamaño del bloque.

No se recomienda consultar el endpoint de información individual `.info` de 1,500 tickers: el proyecto evita esa estrategia y utiliza la capitalización del screener.

## Advertencias metodológicas

- El GBM es un modelo simplificado; no incorpora saltos ni cambios de régimen.
- Se usa un horizonte de 252 sesiones.
- Se requieren al menos 30 rendimientos diarios válidos por empresa.
- La inversión de MXN se aplica a los rendimientos, sin modelar el tipo de cambio USD/MXN.
- VaR y CVaR se calculan sobre rendimientos terminales simulados.
- El ranking se ordena por rendimiento promedio simulado; no constituye recomendación de inversión.
- La capitalización bursátil y los precios son datos de proveedores externos, sujetos a disponibilidad y cambios.

## Estructura

```text
nopal_quant_nasdaq1500/
├── app.py
├── Cargo.toml
├── pyproject.toml
├── requirements.txt
├── README.md
└── src/
    └── lib.rs
```

## Despliegue en Streamlit Community Cloud (motor Rust)

Para que `nopal_engine` se compile durante el despliegue:

1. Sube al repositorio de GitHub el contenido de esta carpeta, incluyendo `Cargo.toml`, `pyproject.toml`, `src/`, `requirements.txt` y `packages.txt`.
2. En Streamlit Community Cloud configura `app.py` como archivo principal.
3. En **Advanced settings**, selecciona una versión de Python compatible (recomendado: Python 3.11).
4. Confirma que `packages.txt` esté en la raíz del repositorio. Instala las herramientas del sistema `build-essential`, `cargo`, `rustc` y `pkg-config`.
5. `requirements.txt` incluye `-e .`; esto hace que pip instale el proyecto local usando el backend Maturin declarado en `pyproject.toml`, compilando la extensión `nopal_engine`.
6. Reinicia o vuelve a desplegar la aplicación después de subir los cambios.

Si el despliegue falla, revisa los registros de instalación. En particular, busca errores de `rustc`, `cargo`, `maturin` o `pyo3`. La primera compilación puede tardar más porque Cargo descarga y compila las dependencias Rust.

**Importante:** `packages.txt` y `-e .` son necesarios para compilar el motor en el servidor; ejecutar `maturin develop` en tu computadora no instala el módulo en Streamlit Community Cloud.
