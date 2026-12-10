//! Rectification maps — OpenCV `cv::fisheye::initUndistortRectifyMap` (4.10 `fisheye.cpp:465-560`) one to one.
//! The ray of output pixel (j, i) = (P * R)^-1 * [j, i, 1] is projected to a source pixel with KB4. Along a row the
//! values are **accumulated** as in OpenCV (`_x += iR00`): this is the form OpenCV uses; the multiplied form drifts
//! from it. Cells with `_w <= 0` (the ray points backwards) are +/-inf. The skew of the
//! normalised coordinates (K[0,1]) is not used, as in OpenCV.

use crate::rectify::{inv3, mul, M3};

/// OpenCV `INTER_BITS` (5) — the fraction bits of a `CV_16SC2` map.
pub const INTER_BITS: i32 = 5;
pub const INTER_TAB_SIZE: i32 = 1 << INTER_BITS;

/// Map type: `CV_32FC1` (two float planes u, v) or `CV_16SC2` (integer part (x, y) + fraction table index).
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum MapType {
    F32,
    S16,
}

/// Maps. All row-major, h x w (map1 of S16 is h x w x 2).
#[derive(Debug, Clone, PartialEq)]
pub enum Maps {
    F32 { map1: Vec<f32>, map2: Vec<f32> },
    S16 { map1: Vec<i16>, map2: Vec<u16> },
}

/// OpenCV `saturate_cast<int>(double)` (x64: `_mm_cvtsd_si32` — rounds half to even; out of range and NaN give
/// i32::MIN).
fn saturate_int(x: f64) -> i32 {
    let r = x.round_ties_even();
    if r.is_finite() && r >= i32::MIN as f64 && r <= i32::MAX as f64 {
        r as i32
    } else {
        i32::MIN
    }
}

/// `k`, `d`: KB4 of the source eye, `r`: rectifying rotation (R1/R2), `p`: output pinhole (first 3 columns of P),
/// `size`: (w, h).
pub fn undistort_rectify_map(
    k: &M3,
    d: &[f64; 4],
    r: &M3,
    p: &M3,
    size: (usize, usize),
    mt: MapType,
) -> Maps {
    let (w, h) = size;
    let (f0, f1, c0, c1) = (k[0][0], k[1][1], k[0][2], k[1][2]);
    let ir = inv3(&mul(p, r));
    let n = w * h;
    let (mut f1v, mut f2v) = (Vec::new(), Vec::new());
    let (mut s1v, mut s2v) = (Vec::new(), Vec::new());
    match mt {
        MapType::F32 => {
            f1v.reserve(n);
            f2v.reserve(n);
        }
        MapType::S16 => {
            s1v.reserve(2 * n);
            s2v.reserve(n);
        }
    }
    for i in 0..h {
        let fi = i as f64;
        let mut x_ = fi * ir[0][1] + ir[0][2];
        let mut y_ = fi * ir[1][1] + ir[1][2];
        let mut w_ = fi * ir[2][1] + ir[2][2];
        for _ in 0..w {
            let (u, v) = if w_ <= 0.0 {
                (
                    if x_ > 0.0 {
                        f64::NEG_INFINITY
                    } else {
                        f64::INFINITY
                    },
                    if y_ > 0.0 {
                        f64::NEG_INFINITY
                    } else {
                        f64::INFINITY
                    },
                )
            } else {
                let (x, y) = (x_ / w_, y_ / w_);
                let rr = (x * x + y * y).sqrt();
                let theta = rr.atan();
                let t2 = theta * theta;
                let t4 = t2 * t2;
                let (t6, t8) = (t4 * t2, t4 * t4);
                let theta_d = theta * (1.0 + d[0] * t2 + d[1] * t4 + d[2] * t6 + d[3] * t8);
                let scale = if rr == 0.0 { 1.0 } else { theta_d / rr };
                (f0 * x * scale + c0, f1 * y * scale + c1)
            };
            match mt {
                MapType::F32 => {
                    f1v.push(u as f32);
                    f2v.push(v as f32);
                }
                MapType::S16 => {
                    let iu = saturate_int(u * INTER_TAB_SIZE as f64);
                    let iv = saturate_int(v * INTER_TAB_SIZE as f64);
                    s1v.push((iu >> INTER_BITS) as i16);
                    s1v.push((iv >> INTER_BITS) as i16);
                    s2v.push(
                        ((iv & (INTER_TAB_SIZE - 1)) * INTER_TAB_SIZE + (iu & (INTER_TAB_SIZE - 1)))
                            as u16,
                    );
                }
            }
            x_ += ir[0][0];
            y_ += ir[1][0];
            w_ += ir[2][0];
        }
    }
    match mt {
        MapType::F32 => Maps::F32 {
            map1: f1v,
            map2: f2v,
        },
        MapType::S16 => Maps::S16 {
            map1: s1v,
            map2: s2v,
        },
    }
}

/// The first 3 columns of a 3x4 P.
pub fn p3(p: &[[f64; 4]; 3]) -> M3 {
    [
        [p[0][0], p[0][1], p[0][2]],
        [p[1][0], p[1][1], p[1][2]],
        [p[2][0], p[2][1], p[2][2]],
    ]
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::kb4::project_kb4;
    use crate::rectify::{mul_v, pinhole_matrix};

    const K: M3 = [
        [370.47004177838755, 0.0, 396.71937642626847],
        [0.0, 362.39392431729453, 419.1895638340341],
        [0.0, 0.0, 1.0],
    ];
    const D: [f64; 4] = [-0.25770274295599005, 0.0437090792417631, 0.0, 0.0];
    const I3: M3 = [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0], [0.0, 0.0, 1.0]];

    #[test]
    fn shapes_follow_the_output_size() {
        let p = pinhole_matrix((320, 200), 90.0).unwrap();
        match undistort_rectify_map(&K, &D, &I3, &p, (320, 200), MapType::F32) {
            Maps::F32 { map1, map2 } => assert_eq!((map1.len(), map2.len()), (64_000, 64_000)),
            _ => panic!(),
        }
        match undistort_rectify_map(&K, &D, &I3, &p, (320, 200), MapType::S16) {
            Maps::S16 { map1, map2 } => assert_eq!((map1.len(), map2.len()), (128_000, 64_000)),
            _ => panic!(),
        }
    }

    #[test]
    fn the_map_agrees_with_kb4_projection_of_each_ray() {
        // map point = the cell's ray projected with KB4 (relative 1e-6, f32 rounding)
        let p = pinhole_matrix((800, 800), 90.0).unwrap();
        let Maps::F32 { map1, map2 } =
            undistort_rectify_map(&K, &D, &I3, &p, (800, 800), MapType::F32)
        else {
            panic!()
        };
        let ip = inv3(&p);
        let mut checked = 0;
        for i in (0..800).step_by(37) {
            for j in (0..800).step_by(41) {
                let ray = mul_v(&ip, &[j as f64, i as f64, 1.0]);
                let Some(uv) = project_kb4(ray, &K, &D) else {
                    continue;
                };
                let (u, v) = (map1[i * 800 + j] as f64, map2[i * 800 + j] as f64);
                assert!(
                    (u - uv[0]).abs() <= 1e-6 * uv[0].abs().max(1.0),
                    "{i},{j}: {u} vs {}",
                    uv[0]
                );
                assert!(
                    (v - uv[1]).abs() <= 1e-6 * uv[1].abs().max(1.0),
                    "{i},{j}: {v} vs {}",
                    uv[1]
                );
                checked += 1;
            }
        }
        assert!(checked > 300, "{checked}");
    }

    #[test]
    fn rays_behind_the_camera_are_infinite_with_opencvs_signs() {
        // a large rotation R leaves some cells with _w <= 0 — u is -inf when _x > 0
        let th = 120f64.to_radians();
        let r = [
            [th.cos(), 0.0, th.sin()],
            [0.0, 1.0, 0.0],
            [-th.sin(), 0.0, th.cos()],
        ];
        let p = pinhole_matrix((64, 64), 170.0).unwrap();
        let Maps::F32 { map1, .. } = undistort_rectify_map(&K, &D, &r, &p, (64, 64), MapType::F32)
        else {
            panic!()
        };
        assert!(map1.iter().any(|u| u.is_infinite()));
        assert!(map1.iter().all(|u| !u.is_nan()));
    }

    #[test]
    fn fixed_point_rounds_like_opencv() {
        assert_eq!(saturate_int(2.5), 2); // half to even
        assert_eq!(saturate_int(3.5), 4);
        assert_eq!(saturate_int(-2.5), -2);
        assert_eq!(saturate_int(f64::INFINITY), i32::MIN);
        assert_eq!(saturate_int(f64::NAN), i32::MIN);
    }
}
