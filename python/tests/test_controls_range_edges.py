from __future__ import annotations

import json

import pytest

pytest.importorskip("opticmix_vision._core")
from opticmix_vision import controls as C  # noqa: E402
from opticmix_vision import presets  # noqa: E402
from opticmix_vision._ctrl_sim import SimBackend  # noqa: E402

IMAGE_CONTROLS = ("brightness", "contrast", "gamma", "hue", "saturation")


def _spied():
    be = SimBackend()
    calls = []
    real_write = be.write

    def write(key, value, auto):
        calls.append((key, value, auto))
        return real_write(key, value, auto)

    be.write = write
    return C.Controls(be), calls


def _edges(c, name):
    info = c.describe()[name]
    assert info.kind == "int" and info.step
    return info.minimum - info.step, info.maximum + info.step, info


@pytest.mark.parametrize("name", IMAGE_CONTROLS)
def test_one_step_outside_the_range_is_refused_by_set_before_any_write(name):
    c, calls = _spied()
    below, above, info = _edges(c, name)
    for v in (below, above):
        with pytest.raises(ValueError, match=rf"{info.minimum}\.\.{info.maximum}"):
            c.set(name, v)
    c.flush(timeout=5)
    assert calls == []
    c.close()


@pytest.mark.parametrize("name", IMAGE_CONTROLS)
def test_one_step_outside_the_range_is_refused_by_set_many_and_nothing_else_goes_out(name):
    c, calls = _spied()
    below, above, info = _edges(c, name)
    other = "sharpness"
    for v in (below, above):
        with pytest.raises(ValueError, match=rf"{info.minimum}\.\.{info.maximum}"):
            c.set_many({other: 90, name: v})
    c.flush(timeout=5)
    assert calls == []
    c.close()


@pytest.mark.parametrize("name", IMAGE_CONTROLS)
def test_the_range_ends_themselves_are_written(name):
    c, calls = _spied()
    _, _, info = _edges(c, name)
    ends = [v for v in (info.minimum, info.maximum) if v != info.current]
    for v in ends:
        c.set(name, v)
        c.flush(timeout=5)
    assert [(k, v) for k, v, _ in calls] == [(name, v) for v in ends]
    c.close()


@pytest.mark.parametrize("name", IMAGE_CONTROLS)
@pytest.mark.parametrize("side", ("below", "above"))
def test_presets_load_refuses_one_step_outside_the_range_and_writes_nothing(tmp_path, name, side):
    c, calls = _spied()
    below, above, info = _edges(c, name)
    p = c.save_preset(tmp_path / "a.json")
    doc = json.loads(p.read_text(encoding="utf-8"))
    doc["controls"]["sharpness"]["value"] = 90
    doc["controls"][name]["value"] = below if side == "below" else above
    p.write_text(json.dumps(doc), encoding="utf-8")
    w0 = C.write_counts()["_total"]
    with pytest.raises(presets.PresetError, match=rf"{name} must be a whole number within {info.minimum}\.\.{info.maximum}"):
        c.load_preset(p, include_mono=True)
    c.flush(timeout=5)
    assert calls == [] and C.write_counts()["_total"] == w0
    c.close()
