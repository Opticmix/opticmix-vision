use std::time::Duration;

use crate::stereo::GrayImage;

pub const DARK_MAX: u8 = 1;
pub const SLOW_FRACTION: f64 = 0.75;

#[derive(Debug, Clone, PartialEq, Default)]
#[non_exhaustive]
pub struct Health {
    pub problems: Vec<&'static str>,
    pub frames: u64,
    pub dark_run: [u64; 2],
    pub dark_frames: [u64; 2],
    pub identical_run: Option<[u32; 2]>,
    pub actual_fps: f64,
    pub expected_fps: f64,
    pub since_last_sample: Option<Duration>,
}

impl Health {
    pub fn ok(&self) -> bool {
        self.problems.is_empty()
    }
}

#[derive(Default)]
pub(crate) struct DarkWatch {
    pub(crate) frames: u64,
    pub(crate) run: [u64; 2],
    pub(crate) total: [u64; 2],
    pub(crate) last: [bool; 2],
}

impl DarkWatch {
    pub(crate) fn note(&mut self, left: &GrayImage, right: &GrayImage) {
        let dark = [left, right].map(|e| e.data.iter().all(|&v| v <= DARK_MAX));
        for (i, d) in dark.into_iter().enumerate() {
            self.run[i] = if d { self.run[i] + 1 } else { 0 };
            self.total[i] += u64::from(d);
        }
        self.last = dark;
        self.frames += 1;
    }
}

pub(crate) fn problems(dark: [bool; 2], same: [bool; 2], slow: bool) -> Vec<&'static str> {
    let mut p = match dark {
        [true, true] => vec!["both_dark"],
        [true, false] => vec!["left_dark"],
        [false, true] => vec!["right_dark"],
        [false, false] => vec![],
    };
    p.extend(["left_repeated", "right_repeated"].into_iter().zip(same).filter(|&(_, s)| s).map(|(w, _)| w));
    if slow {
        p.push("slow");
    }
    p
}

pub(crate) fn is_slow(window_full: bool, fps: f64, expected: f64) -> bool {
    window_full && expected > 0.0 && 0.0 < fps && fps < SLOW_FRACTION * expected
}

#[cfg(test)]
mod tests {
    use super::*;

    fn img(px: &[u8]) -> GrayImage {
        GrayImage::new(px.len() as u32, 1, px.to_vec()).unwrap()
    }

    #[test]
    fn an_eye_is_dark_when_no_pixel_is_above_one() {
        let mut w = DarkWatch::default();
        w.note(&img(&[0, 1, 1]), &img(&[0, 2, 0]));
        assert_eq!((w.last, w.run, w.total, w.frames), ([true, false], [1, 0], [1, 0], 1));
        w.note(&img(&[1, 1, 0]), &img(&[1, 1, 1]));
        assert_eq!((w.last, w.run, w.total, w.frames), ([true, true], [2, 1], [2, 1], 2));
        w.note(&img(&[2, 0, 0]), &img(&[0, 0, 0]));
        assert_eq!((w.last, w.run, w.total, w.frames), ([false, true], [0, 2], [2, 2], 3));
    }

    #[test]
    fn problems_come_in_the_python_order() {
        assert_eq!(problems([true, true], [true, true], true), ["both_dark", "left_repeated", "right_repeated", "slow"]);
        assert_eq!(problems([true, false], [false, true], false), ["left_dark", "right_repeated"]);
        assert_eq!(problems([false, true], [false, false], false), ["right_dark"]);
        assert!(problems([false, false], [false, false], false).is_empty());
    }

    #[test]
    fn slow_needs_a_full_window_a_known_rate_and_a_rate_under_three_quarters() {
        assert!(is_slow(true, 67.4, 90.0));
        assert!(!is_slow(true, 67.5, 90.0), "0.75 x 90 = 67.5 is not below it");
        assert!(!is_slow(false, 1.0, 90.0), "30 samples: the window is not full");
        assert!(!is_slow(true, 0.0, 90.0), "no rate measured");
        assert!(!is_slow(true, 1.0, 0.0), "no negotiated rate");
    }
}
