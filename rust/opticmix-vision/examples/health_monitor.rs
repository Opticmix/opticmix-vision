//! health_monitor — watch `Device::health()` while reading, and say what each problem means and what to do next.
//!
//! ```text
//! cargo run --release --example health_monitor                       # the Weevia S1, 900 frames
//! cargo run --release --features test-support --example health_monitor -- --synthetic --frames 120
//! ```
//!
//! The steps of the Python `health_monitor.py`: a line when a problem of `health().problems` starts (what happened,
//! what to do next) and when it ends, then the counts. `--synthetic`: generated frames where the right eye repeats
//! from frame 60 (no dark eye: the generated frames are never dark). Run without a camera only. Writes to the
//! camera: none.

mod common;

use std::collections::BTreeMap;

use opticmix_vision::DeviceConfig;

const USAGE: &str = "usage: health_monitor [--frames N] [--synthetic]";
const README: &str = "the Python package README, 'When something goes wrong'";

fn guidance(problem: &str) -> (String, String) {
    let eye = problem.split('_').next().unwrap_or("");
    match problem {
        "left_dark" | "right_dark" => (
            format!("The {eye} eye's image is dark (every pixel 0 or 1) while the other eye's is not."),
            format!(
                "Check that nothing covers the {eye} lens. If it stays dark, close the camera, re-insert the USB \
                 cable and open it again ({README}: 'One eye goes black or stops moving')."
            ),
        ),
        "both_dark" => (
            "Both eyes' images are dark (every pixel 0 or 1).".into(),
            "Check that both lenses are uncovered and the illuminator is on (the led_level example reads and sets \
             it). If it stays dark, re-insert the USB cable and open the camera again."
                .into(),
        ),
        "left_repeated" | "right_repeated" => (
            format!("The {eye} eye sent the same image as the frame before, byte for byte."),
            "If it keeps repeating, read() fails after stall_frames frames (default 90): re-insert the USB cable \
             and open the camera again (the handle_stall example)."
                .into(),
        ),
        "slow" => (
            "Over the last 30 intervals frames came at under 0.75 of the negotiated frame rate.".into(),
            format!(
                "Check that the camera is on a USB 3 port directly ({README}: 'The frame rate is far below 90', \
                 'Which USB port')."
            ),
        ),
        other => (format!("health() reports '{other}'."), "See the crate documentation of Health.".into()),
    }
}

fn main() -> std::process::ExitCode {
    let a = common::Args::parse(USAGE, &["--frames", "--synthetic"]);
    let frames: u64 = a.value("--frames", 900);
    if frames == 0 {
        a.fail("--frames needs at least 1");
    }
    common::report(run(a.flag("--synthetic"), frames))
}

fn run(synthetic: bool, frames: u64) -> Result<(), Box<dyn std::error::Error>> {
    let mut cam = common::open_camera_with(DeviceConfig::weevia_s1(), synthetic, Some(60))?;
    println!("negotiated: {}", common::mode_line(&cam.mode()));
    let mut started: BTreeMap<&'static str, u64> = BTreeMap::new();
    for n in 0..frames {
        cam.read()?;
        let now = cam.health().problems;
        for &p in &now {
            if !started.contains_key(p) {
                started.insert(p, n);
                let (what, next) = guidance(p);
                println!("frame {n}: {p}: {what}\n    next: {next}");
            }
        }
        let ended: Vec<&'static str> = started.keys().copied().filter(|p| !now.contains(p)).collect();
        for p in ended {
            println!("frame {n}: {p} ended after {} frames", n - started.remove(p).unwrap_or(n));
        }
    }
    let h = cam.health();
    println!(
        "read {} frames; dark frames left {}, right {}; recent rate {:.1} of {:.1} frames/s negotiated; \
         problems at the last frame: {}",
        h.frames,
        h.dark_frames[0],
        h.dark_frames[1],
        h.actual_fps,
        h.expected_fps,
        if h.problems.is_empty() { "none".to_string() } else { h.problems.join(", ") }
    );
    Ok(())
}
