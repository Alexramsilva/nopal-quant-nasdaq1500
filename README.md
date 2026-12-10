# Nopal Quant NASDAQ 1500

Aplicación Streamlit que obtiene un universo dinámico de empresas Nasdaq, descarga precios con yfinance, estima parámetros de un movimiento browniano geométrico y ejecuta simulaciones Monte Carlo mediante un motor Rust (PyO3 + Rayon).

## Estructura

```text
app.py
Cargo.toml
pyproject.toml
requirements.txt
packages.txt
src/lib.rs
```

## Despliegue en Streamlit Community Cloud

1. Sube **todo el contenido** de esta carpeta a la raíz de un repositorio GitHub.
2. En Streamlit Community Cloud crea una aplicación desde ese repositorio y selecciona `app.py` como archivo principal.
3. En Advanced settings selecciona Python 3.11. PyO3 0.23.5 no está configurado aquí para Python 3.14.
4. Confirma que `packages.txt`, `requirements.txt`, `pyproject.toml`, `Cargo.toml` y `src/lib.rs` estén en la raíz/ruta indicadas.
5. Despliega. `requirements.txt` instala el proyecto local mediante `-e .`; Maturin compila el módulo Rust durante la instalación.

## Nota sobre el universo

La lista se construye dinámicamente con la respuesta del screener público de Nasdaq y se ordena por capitalización reportada. No es un índice oficial Nasdaq-1500. La exclusión de instrumentos no ordinarios se basa en indicadores y texto del nombre; requiere validación antes de uso productivo.

## Nota del modelo

Se simula `ln(ST/S0) = mu_log*T + sigma*sqrt(T)*Z`, donde `mu_log` es la media anualizada de los rendimientos logarítmicos observados. No se resta de nuevo `0.5*sigma^2`.
