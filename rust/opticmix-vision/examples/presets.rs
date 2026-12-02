//! presets — save every camera control to a JSON file, show what loading a preset would change, and load it.
//!
//! ```text
//! cargo run --release --example presets                              # every control into my_preset.json
//! cargo run --release --example presets -- --plan my_preset.json     # what loading it would change; writes nothing
//! cargo run --release --example presets -- --load my_preset.json     # writes what differs, in one set_many call
//! cargo run --release --example presets -- --list                    # the presets in the preset folder; no camera
//! cargo run --release --features test-support --example presets -- --synthetic   # no camera: simulated controls
//! ```
//!
//! The steps of `presets.py`: saving (`Controls::save_preset`), its `--load FILE --dry-run` (here `--plan`,
//! `Controls::plan_preset`) and its `--load FILE` (`Controls::load_preset`). The files are the Python package's:
//! this example reads presets the Python package saved (`python -m opticmix_vision.presets save NAME` puts them in
//! the folder `--list` shows), and the Python package reads the ones it saves. The whole preset is checked first:
//! another camera model, a control this camera lacks, other units or a value out of range stop it with the Python
//! package's message, and nothing is written.
//!
//! Writing is risky on this camera. On the units we have tested, a control write has occasionally been
//! followed by one eye's stream stopping until the USB cable was re-inserted. Every write goes through one
//! guard in this crate — equal values are skipped, requests close together collapse to the latest value,
//! writes are spaced at least 50 ms apart — but the guard does not make writes safe. So: write once, at
//! startup, and not in a loop. `--load` makes one `set_many` call for what differs (not the controls with no effect on
//! the mono sensor, not values left to auto), waits up to 10 s for the results and prints each with whether the camera kept it; it does not restore the old values.
//!
//! Output with `--synthetic` (simulated controls with made-up ranges, generated frames):
//!
//! ```text
//! $ presets --synthetic
//! saved 14 controls (synthetic) to my_preset.json
//! control writes by this process: 0
//! $ presets --synthetic --plan my_preset.json
//! the camera already has every value in the preset
//! control writes by this process: 0
//! $ presets --synthetic --load my_preset.json      # the file edited: gain 40, auto_exposure "auto"
//! already at the preset's value, not written: brightness, contrast, hue, saturation, sharpness, gamma, white_balance, auto_white_balance, backlight_compensation, power_line_frequency, auto_exposure_priority
//! left to auto, not written: exposure
//! gain                           40  written  kept
//! auto_exposure                auto  written  kept
//! control writes by this process: 2
//! ```
//!
//! Each `--synthetic` run starts from the same simulated values, so the preset just saved changes nothing. A preset
//! that differs prints one line per control (`name  current -> preset`), then what loading would leave alone; with
//! `--load`, what it left alone, then one line per control written (`name  value  status  kept`).
//!
//! Camera: saving, and `--plan` on a preset the Python package saved, were run with the camera once (one PC, one
//! camera, 2026-11-26, from the 0.0.8 source, before `--load` was added). `--load` (writing a preset with the Rust
//! crate) has been run without a camera only (simulated controls); not run with the camera.
//! Writes to the camera: none when saving, planning or listing; `--load`: one `set_many` call. The last line
//! prints this process's control-write count.

mod common;

use std::path::Path;

use opticmix_vision::{guard, presets, UserValue};

const USAGE: &str = "usage: presets [--synthetic] [--file FILE | --plan FILE | --load FILE | --list]";

fn main() -> std::process::ExitCode {
    let a = common::Args::parse(USAGE, &["--synthetic", "--file", "--plan", "--load", "--list"]);
    if a.flag("--list") {
        return common::report(list());
    }
    let plan: String = a.value("--plan", String::new());
    let load: String = a.value("--load", String::new());
    if !plan.is_empty() && !load.is_empty() {
        a.fail("--plan and --load: one at a time");
    }
    let file: String = a.value("--file", "my_preset.json".into());
    let (plan, load) = ((!plan.is_empty()).then_some(plan.as_str()), (!load.is_empty()).then_some(load.as_str()));
    common::report(run(a.flag("--synthetic"), &file, plan, load))
}

fn show(v: Option<&UserValue>) -> String {
    match v {
        None => "-".into(),
        Some(UserValue::Int(i)) => i.to_string(),
        Some(UserValue::Bool(b)) => b.to_string(),
        Some(UserValue::Float(x)) => x.to_string(),
        Some(UserValue::Choice(s)) => s.clone(),
    }
}

/// The preset folder and what is in it, as `python -m opticmix_vision.presets list --all` prints it. Opens nothing.
fn list() -> Result<(), Box<dyn std::error::Error>> {
    println!("folder: {}", presets::store_dir()?.display());
    let found = presets::list_presets(None)?;
    if found.is_empty() {
        println!("  (no presets)");
    }
    for i in found {
        println!("  {:20} {}  {}  {}", i.name, i.model.as_deref().unwrap_or("unknown model"), i.saved_at, i.note);
    }
    Ok(())
}

fn run(synthetic: bool, file: &str, plan: Option<&str>, load: Option<&str>) -> Result<(), Box<dyn std::error::Error>> {
    let mut cam = common::open_camera(synthetic)?;
    let c = cam.controls()?;
    let mut kept_all = true;
    if let Some(p) = load {
        // Writes: one set_many of every control that differs, then up to 10 s for the results
        let r = c.load_preset(Path::new(p), false, false, Some(10.0))?;
        for (label, names) in [
            ("already at the preset's value", &r.unchanged),
            ("left to auto", &r.left_out),
            ("no effect on the mono sensor", &r.skipped_mono),
        ] {
            if !names.is_empty() {
                println!("{label}, not written: {}", names.join(", "));
            }
        }
        // "written" only means the driver accepted it; kept() says whether the camera reads back the same value
        for w in &r.results {
            let kept = match w.kept() {
                None => String::new(),
                Some(true) => "kept".into(),
                Some(false) => format!("camera kept {}", show(w.readback.as_ref())),
            };
            let error = w.error.as_ref().map_or(String::new(), |e| format!("  {e}"));
            println!("{:24} {:>8}  {:8} {kept}{error}", w.name, show(Some(&w.requested)), w.status.as_str());
        }
        kept_all = r.ok();
    } else if let Some(p) = plan {
        let plan = c.plan_preset(Path::new(p), false, false)?; // the whole preset is checked; writes nothing
        for (name, current, preset) in &plan.changes {
            println!("{name:24} {:>8} -> {}", show(current.as_ref()), show(Some(preset)));
        }
        if plan.changes.is_empty() {
            println!("the camera already has every value in the preset");
        }
        if !plan.left_out.is_empty() {
            println!("left to auto: {}", plan.left_out.join(", "));
        }
        if !plan.skipped_mono.is_empty() {
            println!("no effect on the mono sensor, would not be written: {}", plan.skipped_mono.join(", "));
        }
    } else {
        let path = c.save_preset(Path::new(file), None, Some("saved by examples/presets.rs"))?; // reads only
        let model = c.model().unwrap_or("model unknown");
        println!("saved {} controls ({model}) to {}", c.snapshot()?.len(), path.display());
    }
    drop(cam); // closes the controls
    println!(
        "control writes by this process: {}",
        guard::write_counts().get("_total").copied().unwrap_or(0)
    );
    if !kept_all {
        return Err("not every value was written and kept by the camera (see the lines above)".into());
    }
    Ok(())
}
