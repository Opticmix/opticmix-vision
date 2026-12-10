use crate::calib::{d4, m3, to_py};
use opticmix_geom::{map, rectify};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::{PyByteArray, PyDict};

fn rows<const N: usize>(m: &[[f64; N]]) -> Vec<Vec<f64>> {
    m.iter().map(|r| r.to_vec()).collect()
}

#[pyfunction]
fn pinhole_matrix(py: Python<'_>, size: (i64, i64), hfov_deg: f64) -> PyResult<Vec<Vec<f64>>> {
    rectify::pinhole_matrix(size, hfov_deg)
        .map(|k| rows(&k))
        .map_err(|e| to_py(py, e))
}

#[pyfunction]
#[pyo3(signature = (left_size, right_size, r, t, hfov_deg, new_size=None))]
fn stereo_rectify<'py>(
    py: Python<'py>,
    left_size: (i64, i64),
    right_size: (i64, i64),
    r: Vec<f64>,
    t: Vec<f64>,
    hfov_deg: f64,
    new_size: Option<(i64, i64)>,
) -> PyResult<Bound<'py, PyDict>> {
    let t: [f64; 3] = t
        .as_slice()
        .try_into()
        .map_err(|_| PyValueError::new_err("t: 3 values expected"))?;
    let rec = rectify::stereo_rectify(left_size, right_size, &m3(&r, "R")?, &t, hfov_deg, new_size)
        .map_err(|e| to_py(py, e))?;
    let d = PyDict::new(py);
    d.set_item("R1", rows(&rec.r1))?;
    d.set_item("R2", rows(&rec.r2))?;
    d.set_item("P1", rows(&rec.p1))?;
    d.set_item("P2", rows(&rec.p2))?;
    d.set_item("Q", rows(&rec.q))?;
    d.set_item("size", rec.size)?;
    Ok(d)
}

fn bytes<'py, T: Copy, const N: usize>(
    py: Python<'py>,
    v: &[T],
    to_ne: fn(T) -> [u8; N],
) -> Bound<'py, PyByteArray> {
    let raw: Vec<u8> = v.iter().flat_map(|&x| to_ne(x)).collect();
    PyByteArray::new(py, &raw)
}

#[pyfunction]
fn undistort_rectify_map<'py>(
    py: Python<'py>,
    k: Vec<f64>,
    d: Vec<f64>,
    r: Vec<f64>,
    p: Vec<f64>,
    size: (usize, usize),
    map_type: &str,
) -> PyResult<(Bound<'py, PyByteArray>, Bound<'py, PyByteArray>)> {
    let (k, d, r, p) = (m3(&k, "K")?, d4(&d)?, m3(&r, "R")?, m3(&p, "P")?);
    let mt = match map_type {
        "32f" => map::MapType::F32,
        "16s" => map::MapType::S16,
        other => {
            return Err(PyValueError::new_err(format!(
                "map_type must be '32f' or '16s': {other:?}"
            )))
        }
    };
    let maps = py.detach(move || map::undistort_rectify_map(&k, &d, &r, &p, size, mt));
    Ok(match maps {
        map::Maps::F32 { map1, map2 } => (
            bytes(py, &map1, f32::to_ne_bytes),
            bytes(py, &map2, f32::to_ne_bytes),
        ),
        map::Maps::S16 { map1, map2 } => (
            bytes(py, &map1, i16::to_ne_bytes),
            bytes(py, &map2, u16::to_ne_bytes),
        ),
    })
}

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    for f in [
        wrap_pyfunction!(pinhole_matrix, m)?,
        wrap_pyfunction!(stereo_rectify, m)?,
        wrap_pyfunction!(undistort_rectify_map, m)?,
    ] {
        m.add_function(f)?;
    }
    Ok(())
}
