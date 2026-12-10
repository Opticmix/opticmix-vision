//! Rectification geometry — the matrix part of the Python `rectify.py`. The caller sets the output pinhole K by its
//! horizontal field of view (OpenCV's automatic new K can collapse to f ~ 0 when edge pixels exceed 90 degrees); the
//! rotations R1, R2 are a port of the rotation part of OpenCV `cvStereoRectify` (calibration.cpp), independent of K.
//! P2[0,3] = Tx * f, Q[3,2] = -1/Tx; zero disparity, so both eyes share the principal point.

use crate::error::{GeomError, Result};
use crate::pyrepr::{py_float, py_tuple};

pub type M3 = [[f64; 3]; 3];

/// Python `DEFAULT_RECTIFIED_HFOV_DEG` — a design choice, not a property of the camera.
pub const DEFAULT_RECTIFIED_HFOV_DEG: f64 = 90.0;

fn val(m: impl Into<String>) -> GeomError {
    GeomError::Value(m.into())
}

/// The rectification (without the maps).
#[derive(Debug, Clone, PartialEq)]
pub struct Rectification {
    pub r1: M3,
    pub r2: M3,
    pub p1: [[f64; 4]; 3],
    pub p2: [[f64; 4]; 3],
    pub q: [[f64; 4]; 4],
    /// (width, height) of the output.
    pub size: (i64, i64),
}

impl Rectification {
    pub fn rectified_focal_px(&self) -> f64 {
        self.p1[0][0]
    }

    /// The baseline (mm), from P2[0,3] = Tx * f.
    pub fn baseline_from_p2_mm(&self) -> f64 {
        (self.p2[0][3] / self.p2[0][0]).abs()
    }
}

fn check_size(size: (i64, i64)) -> Result<(i64, i64)> {
    if size.0 <= 0 || size.1 <= 0 {
        return Err(val(format!(
            "size must be a positive (width, height): ({}, {})",
            size.0, size.1
        )));
    }
    Ok(size)
}

/// Output pinhole K. f = (w/2)/tan(hfov/2), principal point = image centre. hfov in (0, 180).
pub fn pinhole_matrix(size: (i64, i64), hfov_deg: f64) -> Result<M3> {
    let (w, h) = check_size(size)?;
    if !(hfov_deg > 0.0 && hfov_deg < 180.0) {
        return Err(val(format!(
            "rectified_hfov_deg must be above 0 and below 180 (a flat, pinhole image cannot hold 180 degrees): {}. Use a smaller value, such as 90.0",
            py_float(hfov_deg)
        )));
    }
    let f = (w as f64 / 2.0) / (hfov_deg.to_radians() / 2.0).tan();
    Ok([
        [f, 0.0, w as f64 / 2.0],
        [0.0, f, h as f64 / 2.0],
        [0.0, 0.0, 1.0],
    ])
}

pub(crate) fn mul(a: &M3, b: &M3) -> M3 {
    let mut m = [[0.0; 3]; 3];
    for i in 0..3 {
        for j in 0..3 {
            m[i][j] = a[i][0] * b[0][j] + a[i][1] * b[1][j] + a[i][2] * b[2][j];
        }
    }
    m
}

pub(crate) fn transpose(a: &M3) -> M3 {
    std::array::from_fn(|i| std::array::from_fn(|j| a[j][i]))
}

pub(crate) fn mul_v(a: &M3, v: &[f64; 3]) -> [f64; 3] {
    [
        a[0][0] * v[0] + a[0][1] * v[1] + a[0][2] * v[2],
        a[1][0] * v[0] + a[1][1] * v[1] + a[1][2] * v[2],
        a[2][0] * v[0] + a[2][1] * v[1] + a[2][2] * v[2],
    ]
}

fn norm(v: &[f64; 3]) -> f64 {
    (v[0] * v[0] + v[1] * v[1] + v[2] * v[2]).sqrt()
}

/// 3x3 inverse (cofactors). OpenCV uses an SVD inverse — the last few bits of an f64 may differ.
#[allow(clippy::needless_range_loop)] // cofactor transpose — the indices read as the formula
pub fn inv3(a: &M3) -> M3 {
    let det = crate::calib::det3(a);
    let c = |i: usize, j: usize| {
        let (r0, r1) = ((i + 1) % 3, (i + 2) % 3);
        let (c0, c1) = ((j + 1) % 3, (j + 2) % 3);
        a[r0][c0] * a[r1][c1] - a[r0][c1] * a[r1][c0]
    };
    let mut m = [[0.0; 3]; 3];
    for i in 0..3 {
        for j in 0..3 {
            m[j][i] = c(i, j) / det; // transpose of the cofactor matrix / det
        }
    }
    m
}

/// Orthogonal polar decomposition (the same as U * V^T of an SVD) — the normalisation OpenCV Rodrigues applies before
/// matrix -> vector. Newton iteration.
fn orthonormalize(r: &M3) -> M3 {
    let mut x = *r;
    for _ in 0..20 {
        let it = transpose(&inv3(&x));
        let next = {
            let mut n = [[0.0; 3]; 3];
            for i in 0..3 {
                for j in 0..3 {
                    n[i][j] = 0.5 * (x[i][j] + it[i][j]);
                }
            }
            n
        };
        let diff = (0..3)
            .flat_map(|i| (0..3).map(move |j| (i, j)))
            .map(|(i, j)| (next[i][j] - x[i][j]).abs())
            .fold(0.0, f64::max);
        x = next;
        if diff < 1e-16 {
            break;
        }
    }
    x
}

/// Rotation vector -> matrix (OpenCV `cvRodrigues2`).
pub fn rodrigues_to_matrix(r: &[f64; 3]) -> M3 {
    let theta = norm(r);
    if theta < f64::EPSILON {
        return [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]];
    }
    let (c, s) = (theta.cos(), theta.sin());
    let c1 = 1.0 - c;
    let it = 1.0 / theta;
    let (x, y, z) = (r[0] * it, r[1] * it, r[2] * it);
    let rrt = [
        [x * x, x * y, x * z],
        [x * y, y * y, y * z],
        [x * z, y * z, z * z],
    ];
    let rx = [[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]];
    let mut m = [[0.0; 3]; 3];
    for i in 0..3 {
        for j in 0..3 {
            let e = if i == j { 1.0 } else { 0.0 };
            m[i][j] = c * e + c1 * rrt[i][j] + s * rx[i][j];
        }
    }
    m
}

/// Rotation matrix -> vector (OpenCV `cvRodrigues2`, orthonormalised first).
pub fn rodrigues_to_vector(r_in: &M3) -> [f64; 3] {
    let r = orthonormalize(r_in);
    let (mut px, mut py, mut pz) = (r[2][1] - r[1][2], r[0][2] - r[2][0], r[1][0] - r[0][1]);
    let s = ((px * px + py * py + pz * pz) * 0.25).sqrt();
    let c = ((r[0][0] + r[1][1] + r[2][2] - 1.0) * 0.5).clamp(-1.0, 1.0);
    let mut theta = c.acos();
    if s < 1e-5 {
        if c > 0.0 {
            return [0.0, 0.0, 0.0];
        }
        px = ((r[0][0] + 1.0) * 0.5).max(0.0).sqrt();
        py = ((r[1][1] + 1.0) * 0.5).max(0.0).sqrt() * if r[0][1] < 0.0 { -1.0 } else { 1.0 };
        pz = ((r[2][2] + 1.0) * 0.5).max(0.0).sqrt() * if r[0][2] < 0.0 { -1.0 } else { 1.0 };
        if px.abs() < py.abs() && px.abs() < pz.abs() && (r[1][2] > 0.0) != (py * pz > 0.0) {
            pz = -pz;
        }
        theta /= norm(&[px, py, pz]);
        [px * theta, py * theta, pz * theta]
    } else {
        let vth = 1.0 / (2.0 * s) * theta;
        [px * vth, py * vth, pz * vth]
    }
}

/// R1, R2 of OpenCV `cvStereoRectify` (CALIB_ZERO_DISPARITY, independent of K and alpha).
pub fn stereo_rectify_rotations(r: &M3, t: &[f64; 3]) -> (M3, M3) {
    let om = rodrigues_to_vector(r);
    let r_r = rodrigues_to_matrix(&[om[0] * -0.5, om[1] * -0.5, om[2] * -0.5]);
    let tt = mul_v(&r_r, t);
    let idx = if tt[0].abs() > tt[1].abs() { 0 } else { 1 };
    let c = tt[idx];
    let nt = norm(&tt);
    let mut uu = [0.0; 3];
    uu[idx] = if c > 0.0 { 1.0 } else { -1.0 };
    let mut ww = [
        tt[1] * uu[2] - tt[2] * uu[1],
        tt[2] * uu[0] - tt[0] * uu[2],
        tt[0] * uu[1] - tt[1] * uu[0],
    ];
    let nw = norm(&ww);
    if nw > 0.0 {
        let k = (c.abs() / nt).acos() / nw;
        ww = [ww[0] * k, ww[1] * k, ww[2] * k];
    }
    let wr = rodrigues_to_matrix(&ww);
    (mul(&wr, &transpose(&r_r)), mul(&wr, &r_r))
}

/// The matrix part of Python `stereo_rectify_maps`: checks equal eye sizes and a horizontal baseline, then R1, R2,
/// P1, P2, Q.
pub fn stereo_rectify(
    left_size: (i64, i64),
    right_size: (i64, i64),
    r: &M3,
    t: &[f64; 3],
    hfov_deg: f64,
    new_size: Option<(i64, i64)>,
) -> Result<Rectification> {
    if left_size != right_size {
        return Err(val(format!(
            "the left and right eyes of this calibration have different sizes: {} vs {}. Use the calibration file made for your camera",
            py_tuple(&[left_size.0 as usize, left_size.1 as usize]),
            py_tuple(&[right_size.0 as usize, right_size.1 as usize])
        )));
    }
    let size = check_size(left_size)?;
    let out = match new_size {
        Some(s) => check_size(s)?,
        None => size,
    };
    let (r1, r2) = stereo_rectify_rotations(r, t);
    let t2 = mul_v(&r2, t);
    if t2[0].abs() <= t2[1].abs() {
        return Err(val(format!(
            "the baseline is not horizontal (rectified t = [{}, {}, {}]): only side-by-side eyes can be rectified. Check the extrinsics of the calibration file: t should be about [-baseline, 0, 0]",
            py_float(t2[0]),
            py_float(t2[1]),
            py_float(t2[2])
        )));
    }
    let tx = t2[0];
    let kn = pinhole_matrix(out, hfov_deg)?;
    let (f, cx, cy) = (kn[0][0], kn[0][2], kn[1][2]);
    Ok(Rectification {
        r1,
        r2,
        p1: [[f, 0.0, cx, 0.0], [0.0, f, cy, 0.0], [0.0, 0.0, 1.0, 0.0]],
        p2: [
            [f, 0.0, cx, tx * f],
            [0.0, f, cy, 0.0],
            [0.0, 0.0, 1.0, 0.0],
        ],
        q: [
            [1.0, 0.0, 0.0, -cx],
            [0.0, 1.0, 0.0, -cy],
            [0.0, 0.0, 0.0, f],
            [0.0, 0.0, -1.0 / tx, 0.0],
        ],
        size: out,
    })
}

#[cfg(test)]
mod tests {
    use super::*;

    fn rot_xyz_deg(x: f64, y: f64, z: f64) -> M3 {
        // scipy Rotation.from_euler("xyz", ...) = Rz * Ry * Rx (extrinsic axes)
        let (a, b, c) = (x.to_radians(), y.to_radians(), z.to_radians());
        let rx = [
            [1.0, 0.0, 0.0],
            [0.0, a.cos(), -a.sin()],
            [0.0, a.sin(), a.cos()],
        ];
        let ry = [
            [b.cos(), 0.0, b.sin()],
            [0.0, 1.0, 0.0],
            [-b.sin(), 0.0, b.cos()],
        ];
        let rz = [
            [c.cos(), -c.sin(), 0.0],
            [c.sin(), c.cos(), 0.0],
            [0.0, 0.0, 1.0],
        ];
        mul(&rz, &mul(&ry, &rx))
    }

    #[test]
    fn pinhole_matrix_focal_and_limits() {
        let k = pinhole_matrix((640, 400), 90.0).unwrap();
        assert!((k[0][0] - 320.0).abs() < 1e-9 && (k[1][1] - 320.0).abs() < 1e-9);
        assert_eq!((k[0][2], k[1][2]), (320.0, 200.0));
        for bad in [0.0, 180.0, 200.0] {
            assert!(
                matches!(pinhole_matrix((640, 400), bad), Err(GeomError::Value(m)) if m.contains("hfov"))
            );
        }
        assert!(
            matches!(pinhole_matrix((0, 400), 90.0), Err(GeomError::Value(m)) if m.contains("size"))
        );
    }

    #[test]
    fn rodrigues_round_trips() {
        for (x, y, z) in [
            (0.0, 0.0, 0.0),
            (1.5, -2.0, 0.7),
            (40.0, 10.0, -80.0),
            (179.0, 0.0, 0.0),
            (0.0, 180.0, 0.0),
            (90.0, 90.0, 90.0),
        ] {
            let r = rot_xyz_deg(x, y, z);
            let back = rodrigues_to_matrix(&rodrigues_to_vector(&r));
            for i in 0..3 {
                for j in 0..3 {
                    assert!(
                        (back[i][j] - r[i][j]).abs() < 1e-12,
                        "{x} {y} {z}: {back:?} vs {r:?}"
                    );
                }
            }
        }
    }

    #[test]
    fn rectified_baseline_is_purely_horizontal() {
        // the second half of the Python test_R1_R2_match_opencv_stereo_rectify
        let r = rot_xyz_deg(1.5, -2.0, 0.7);
        let t = [-64.0, 0.0, 0.0];
        let (_, r2) = stereo_rectify_rotations(&r, &t);
        let t2 = mul_v(&r2, &t);
        assert!(
            t2[1].abs() < 1e-9 && t2[2].abs() < 1e-9 && (t2[0] + 64.0).abs() < 1e-9,
            "{t2:?}"
        );
    }

    #[test]
    fn q_reprojects_disparity_to_depth() {
        let rec = stereo_rectify(
            (640, 400),
            (640, 400),
            &rot_xyz_deg(0.0, 0.0, 0.0),
            &[-64.0, 0.0, 0.0],
            90.0,
            None,
        )
        .unwrap();
        let x = [30.0, -20.0, 500.0];
        let (f, cx, cy) = (rec.p1[0][0], rec.p1[0][2], rec.p1[1][2]);
        let p = [
            f * x[0] / x[2] + cx,
            f * x[1] / x[2] + cy,
            f * 64.0 / x[2],
            1.0,
        ];
        let h: Vec<f64> = (0..4)
            .map(|i| (0..4).map(|j| rec.q[i][j] * p[j]).sum())
            .collect();
        for i in 0..3 {
            assert!((h[i] / h[3] - x[i]).abs() < 1e-6);
        }
        assert!(
            (rec.baseline_from_p2_mm() - 64.0).abs() < 1e-9
                && rec.p1[0][0] == rec.p2[0][0]
                && rec.p1[0][2] == rec.p2[0][2]
        );
    }

    #[test]
    fn rejects_size_mismatch_and_vertical_baseline() {
        let i3 = rot_xyz_deg(0.0, 0.0, 0.0);
        assert!(
            matches!(stereo_rectify((640, 400), (320, 200), &i3, &[-1.0, 0.0, 0.0], 90.0, None), Err(GeomError::Value(m)) if m.contains("different sizes"))
        );
        match stereo_rectify((640, 400), (640, 400), &i3, &[0.0, -64.0, 0.0], 90.0, None) {
            Err(GeomError::Value(m)) => assert!(m.contains("not horizontal"), "{m}"),
            o => panic!("{o:?}"),
        }
    }
}
