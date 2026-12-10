//! record_with_robot_state — record both eyes and your robot's state on one clock, then pair each recorded frame
//! with a state sample.
//!
//! ```text
//! cargo run --release --example record_with_robot_state                     # 5 s into the new folder robot_take/
//! cargo run --release --example record_with_robot_state -- --seconds 30 --state-hz 200 --pair before
//! cargo run --release --features test-support --example record_with_robot_state -- --synthetic --seconds 1
//! ```
//!
//! The steps and files of the Python `record_with_robot_state.py`: a thread stamps each state sample with
//! `host_now_ns()` (the clock of `StereoFrame::host_ns`, within this process); `read_state` returns made-up joint
//! values, replace it with your robot's driver. Writes `recording.avi` / `.csv` / `.json` (`Recorder`, queue 64),
//! `state.csv` and `paired.csv` (`--pair nearest` or `before`). Run without a camera only. Writes to the camera: none.

mod common;

use std::io::Write;
use std::path::Path;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

use opticmix_vision::{host_now_ns, Recorder};

const USAGE: &str = "usage: record_with_robot_state [--seconds S] [--state-hz HZ] [--pair nearest|before] \
                     [--out DIR] [--synthetic]";
const JOINTS: usize = 6;

fn read_state() -> [f64; JOINTS] {
    let t = host_now_ns() as f64 / 1e9;
    std::array::from_fn(|k| (t * (k + 1) as f64).sin())
}

fn main() -> std::process::ExitCode {
    let a = common::Args::parse(USAGE, &["--seconds", "--state-hz", "--pair", "--out", "--synthetic"]);
    let seconds: f64 = a.value("--seconds", 5.0);
    let hz: f64 = a.value("--state-hz", 100.0);
    let how: String = a.value("--pair", "nearest".to_string());
    let out: String = a.value("--out", "robot_take".to_string());
    if !(seconds > 0.0 && hz > 0.0) {
        a.fail("--seconds and --state-hz need a value above 0");
    }
    if how != "nearest" && how != "before" {
        a.fail("--pair takes nearest or before");
    }
    let dir = Path::new(&out);
    if dir.exists() && (!dir.is_dir() || dir.read_dir().map_or(true, |mut d| d.next().is_some())) {
        a.fail(&format!("--out {out} is not an empty folder: give a new one"));
    }
    common::report(run(a.flag("--synthetic"), seconds, hz, how == "before", dir))
}

fn pair(state: &[u64], t: u64, before: bool) -> Option<usize> {
    let after = state.partition_point(|&s| s <= t);
    if before {
        return after.checked_sub(1);
    }
    let earlier = after.saturating_sub(1);
    let later = after.min(state.len() - 1);
    Some(if state[later].abs_diff(t) < state[earlier].abs_diff(t) { later } else { earlier })
}

fn run(synthetic: bool, seconds: f64, hz: f64, before: bool, dir: &Path) -> Result<(), Box<dyn std::error::Error>> {
    std::fs::create_dir_all(dir)?;
    let mut cam = common::open_camera(synthetic)?;
    println!("negotiated: {}", common::mode_line(&cam.mode()));
    let mut rec = Recorder::create_with_queue(dir.join("recording.avi"), &mut cam, 64)?;
    let done = Arc::new(AtomicBool::new(false));
    let stop = done.clone();
    let period = Duration::from_secs_f64(1.0 / hz);
    let logger = std::thread::spawn(move || {
        let mut samples = Vec::new();
        let mut due = Instant::now();
        while !stop.load(Ordering::Relaxed) {
            let values = read_state();
            samples.push((host_now_ns(), values));
            due += period;
            std::thread::sleep(due.saturating_duration_since(Instant::now()));
        }
        samples
    });
    let end = Instant::now() + Duration::from_secs_f64(seconds);
    let captured = (|| -> opticmix_vision::Result<()> {
        while Instant::now() < end {
            rec.write(&cam.read()?)?;
        }
        rec.close()
    })();
    done.store(true, Ordering::Relaxed);
    let samples = logger.join().map_err(|_| "read_state() panicked: fix the call to your robot's driver")?;
    captured?;
    if samples.is_empty() {
        return Err("No state sample was taken while recording. Record for longer, or raise --state-hz.".into());
    }

    let names: Vec<String> = (0..JOINTS).map(|k| format!("joint_{k}")).collect();
    let mut state_csv = std::io::BufWriter::new(std::fs::File::create(dir.join("state.csv"))?);
    writeln!(state_csv, "host_ns,{}", names.join(","))?;
    for (t, v) in &samples {
        writeln!(state_csv, "{t},{}", v.map(|x| format!("{x:.6}")).join(","))?;
    }
    state_csv.flush()?;

    let times: Vec<u64> = samples.iter().map(|(t, _)| *t).collect();
    let recorded = std::fs::read_to_string(dir.join("recording.csv"))?;
    let mut paired = std::io::BufWriter::new(std::fs::File::create(dir.join("paired.csv"))?);
    writeln!(paired, "frame,host_ns,state_host_ns,offset_ms,{}", names.join(","))?;
    let (mut offsets, mut frames) = (Vec::new(), 0usize);
    for row in recorded.lines().skip(1) {
        let mut cells = row.split(',');
        let (Some(frame), Some(t)) = (cells.next(), cells.next().and_then(|c| c.parse::<u64>().ok())) else {
            continue;
        };
        frames += 1;
        match pair(&times, t, before) {
            Some(k) => {
                let offset = (times[k] as f64 - t as f64) / 1e6;
                offsets.push(offset.abs());
                let v = samples[k].1.map(|x| format!("{x:.6}"));
                writeln!(paired, "{frame},{t},{},{offset:.3},{}", times[k], v.join(","))?;
            }
            None => writeln!(paired, "{frame},{t},,{}", ",".repeat(JOINTS))?,
        }
    }
    paired.flush()?;

    println!("recorded {frames} frames and {} state samples to {}", samples.len(), dir.display());
    if !offsets.is_empty() {
        let limit = 1000.0 / hz;
        let far = offsets.iter().filter(|&&o| o > limit).count();
        offsets.sort_by(f64::total_cmp);
        let m = offsets.len() / 2;
        let median = if offsets.len() % 2 == 1 { offsets[m] } else { (offsets[m - 1] + offsets[m]) / 2.0 };
        println!(
            "pairing '{}': |offset| ms median {median:.3}, max {:.3}; frames paired further than {limit:.3} ms: {far}",
            if before { "before" } else { "nearest" },
            offsets[offsets.len() - 1]
        );
    }
    println!("frames without a state sample at or before them: {}", frames - offsets.len());
    Ok(())
}
