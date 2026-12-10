//! record_on_motion — record only while the image changes (something moves in view), and for a moment after.
//!
//! ```text
//! cargo run --release --example record_on_motion                       # watch for 30 s, record into motion.avi
//! cargo run --release --example record_on_motion -- --seconds 600 --threshold 6 --hold 2
//! cargo run --release --example record_on_motion -- --frames 900          # stop after 900 frames (or 30 s)
//! cargo run --release --features test-support --example record_on_motion -- --synthetic --seconds 2
//! ```
//!
//! The steps of the Python `record_on_motion.py`: both eyes averaged over 8x8 blocks, the mean absolute difference
//! from the frame before; above `--threshold` (default 4) `Recorder::resume`, `--hold` seconds (default 1) after the
//! last frame above it `Recorder::pause` (a queue of 64 frames, as `record_video`). The threshold is a starting
//! point, not a tuned value. `--synthetic`: generated frames, the same image for 60 frames, then changing for 60,
//! and so on. Run without a camera only. Writes to the camera: none.

mod common;

use opticmix_vision::{GrayImage, Recorder};

const USAGE: &str = "usage: record_on_motion [--seconds S] [--frames N] [--threshold T] [--hold S] [--out FILE.avi] \
                     [--synthetic]";

fn blocks(g: &GrayImage) -> Vec<f64> {
    let (w, h) = (g.width as usize / 8, g.height as usize / 8);
    let mut out = vec![0.0; w * h];
    for y in 0..h * 8 {
        for x in 0..w * 8 {
            out[(y / 8) * w + x / 8] += f64::from(g.data[y * g.width as usize + x]) / 64.0;
        }
    }
    out
}

fn main() -> std::process::ExitCode {
    let a = common::Args::parse(USAGE, &["--seconds", "--frames", "--threshold", "--hold", "--out", "--synthetic"]);
    let seconds: f64 = a.value("--seconds", 30.0);
    let threshold: f64 = a.value("--threshold", 4.0);
    let hold: f64 = a.value("--hold", 1.0);
    let frames: u64 = a.value("--frames", 0);
    let out: String = a.value("--out", "motion.avi".to_string());
    if !(seconds > 0.0 && threshold >= 0.0 && hold >= 0.0) {
        a.fail("--seconds needs a value above 0; --threshold and --hold 0 or more");
    }
    common::report(run(a.flag("--synthetic"), seconds, frames, threshold, hold, &out))
}

fn run(
    synthetic: bool,
    seconds: f64,
    frames: u64,
    threshold: f64,
    hold: f64,
    out: &str,
) -> Result<(), Box<dyn std::error::Error>> {
    let mut cam = common::open_camera_still_then_moving(synthetic, 60)?;
    println!("negotiated: {}", common::mode_line(&cam.mode()));
    let mut rec = Recorder::create_with_queue(out, &mut cam, 64)?;
    rec.pause();
    let (mut paused, mut stretches, mut seen, mut peak) = (true, 0u64, 0u64, 0.0f64);
    let (mut prev, mut last_motion): (Option<Vec<f64>>, u64) = (None, 0);
    let end = std::time::Instant::now() + std::time::Duration::from_secs_f64(seconds);
    while std::time::Instant::now() < end && (frames == 0 || seen < frames) {
        let f = cam.read()?;
        seen += 1;
        let cur: Vec<f64> = blocks(&f.left).into_iter().chain(blocks(&f.right)).collect();
        let diff = prev.as_ref().map_or(0.0, |p| {
            p.iter().zip(&cur).map(|(a, b)| (a - b).abs()).sum::<f64>() / cur.len() as f64
        });
        prev = Some(cur);
        peak = peak.max(diff);
        if diff > threshold {
            last_motion = f.host_ns;
            if paused {
                rec.resume();
                paused = false;
                stretches += 1;
                println!("frame {}: difference {diff:.1} > {threshold}: recording", f.index);
            }
        } else if !paused && (f.host_ns - last_motion) as f64 / 1e9 > hold {
            rec.pause();
            paused = true;
            println!("frame {}: no motion for {hold} s: paused", f.index);
        }
        rec.write(&f)?;
    }
    rec.close()?;
    let recorded = rec.frames();
    if recorded == 0 {
        println!(
            "watched {seen} frames: no difference above {threshold} (the largest was {peak:.1}), so nothing was \
             recorded. Lower --threshold, or move something in view."
        );
        return Ok(());
    }
    println!("recorded {recorded} of {seen} frames in {stretches} stretches to {out}; the largest difference was {peak:.1}");
    Ok(())
}
