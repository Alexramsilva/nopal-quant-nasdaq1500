
use pyo3::prelude::*;
use rand::{Rng, SeedableRng};
use rand_chacha::ChaCha8Rng;
use rand_distr::StandardNormal;
use rayon::prelude::*;

#[pyfunction]
fn simulate_batch(
    s0: Vec<f64>,
    mu_log: Vec<f64>,
    sigma: Vec<f64>,
    simulations: usize,
    days: usize,
    investment: f64,
    seed: u64,
) -> PyResult<Vec<Vec<f64>>> {
    if s0.len() != mu_log.len() || s0.len() != sigma.len() {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "Los vectores de precios, rendimientos y volatilidades deben tener la misma longitud."
        ));
    }

    if simulations == 0 || days == 0 || investment <= 0.0 {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "Simulaciones, días e inversión deben ser mayores que cero."
        ));
    }

    if s0.iter().any(|x| !x.is_finite() || *x <= 0.0)
        || mu_log.iter().any(|x| !x.is_finite())
        || sigma.iter().any(|x| !x.is_finite() || *x < 0.0)
    {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "Los parámetros contienen valores inválidos."
        ));
    }

    let results: Vec<Vec<f64>> = s0
        .par_iter()
        .zip(mu_log.par_iter())
        .zip(sigma.par_iter())
        .enumerate()
        .map(|(i, ((&price, &mu), &vol))| {
            let mut rng = ChaCha8Rng::seed_from_u64(
                seed.wrapping_add(i as u64)
            );

            let time = days as f64 / 252.0;
            let drift = (mu - 0.5 * vol * vol) * time;
            let diffusion = vol * time.sqrt();

            let mut returns = Vec::with_capacity(simulations);

            for _ in 0..simulations {
                let z: f64 = rng.sample(StandardNormal);

                let final_price = price * (drift + diffusion * z).exp();
                let simulated_return = final_price / price - 1.0;

                returns.push(simulated_return);
            }

            returns.sort_by(|a, b| a.total_cmp(b));

            let n = returns.len();

            let mean_return =
                returns.iter().sum::<f64>() / n as f64;

            let median_return = if n % 2 == 0 {
                (returns[n / 2 - 1] + returns[n / 2]) / 2.0
            } else {
                returns[n / 2]
            };

            let p5_index = ((n - 1) as f64 * 0.05).floor() as usize;
            let p95_index = ((n - 1) as f64 * 0.95).floor() as usize;

            let p5 = returns[p5_index];
            let p95 = returns[p95_index];

            let tail_count = ((n as f64 * 0.05).ceil() as usize)
                .max(1);

            let worst_returns = &returns[..tail_count];

            let cvar_return =
                worst_returns.iter().sum::<f64>() / tail_count as f64;

            let mean_final_value = investment * (1.0 + mean_return);
            let mean_gain = mean_final_value - investment;

            let probability_gain =
                returns.iter().filter(|&&r| r > 0.0).count() as f64
                / n as f64;

            vec![
                mean_return,
                median_return,
                mean_final_value,
                mean_gain,
                -p5,
                -cvar_return,
                p5,
                p95,
                probability_gain,
            ]
        })
        .collect();

    Ok(results)
}

#[pymodule]
fn nopal_engine(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(simulate_batch, m)?)?;
    Ok(())
}
