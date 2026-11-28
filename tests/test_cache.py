"""build_cache end-to-end with the network replaced by fakes (needs xarray)."""
import sys
import types

import numpy as np
import pandas as pd
import pytest

xr = pytest.importorskip("xarray")

from hrrr_wind import cache as cachemod  # noqa: E402


class FakeHerbie:
    """Stands in for herbie.Herbie: serves a tiny grid around Caseville with one land column."""
    def __init__(self, ref_time, *a, **k):
        pd.Timestamp(ref_time)      # the real Herbie parses its date argument; garbage must fail
        assert "source" not in k    # the real Herbie silently ignores it

    def xarray(self, search, overwrite=False):
        assert overwrite            # a partly downloaded file must never be reused
        lat = 43.94 + 0.03 * np.arange(8)[:, None] * np.ones((1, 8))
        lon = (-83.28 + 0.04 * np.arange(8)[None, :] * np.ones((8, 1))) % 360   # 0..360 like cfgrib
        land = np.zeros((8, 8)); land[:, :2] = 1
        return xr.Dataset({"lsm": (("y", "x"), land)},
                          coords={"latitude": (("y", "x"), lat), "longitude": (("y", "x"), lon)})


def fake_fetch(dates, slices, priority=None, max_threads=50):
    vt = pd.DatetimeIndex(dates)
    n = len(vt)
    return vt, {k: (np.full((n, ys.stop - ys.start, xs.stop - xs.start), 3.0, "float32"),
                    np.zeros((n, ys.stop - ys.start, xs.stop - xs.start), "float32"))
                for k, (ys, xs) in slices.items()}


def test_build_cache_writes_cache_checkpoint_and_progress(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "herbie", types.SimpleNamespace(Herbie=FakeHerbie))
    monkeypatch.setattr(cachemod, "fetch_wind", fake_fetch)
    seen = []
    cachemod.build_cache(tmp_path, ["hyc"], [2020, 2021], "t", "09-08", "09-09", chunk_hours=24,
                         progress=lambda y, i, n: seen.append((y, i, n)))
    c = cachemod.load_cache(tmp_path, "hyc", "t")
    assert len(c["time"]) == 2 * 2 * 24 and c["u"].shape[1:] == c["land"].shape
    assert (tmp_path / "missing_t.json").read_text().count("[]") == 2     # nothing missing
    assert seen == [(2020, 0, 2), (2020, 1, 2), (2021, 0, 2), (2021, 1, 2)]
    assert not (tmp_path / "ckpt_t").exists()          # checkpoints are removed once the caches are written
    # rerunning a finished tag does nothing (and never refetches or overwrites)
    monkeypatch.setattr(cachemod, "fetch_wind", lambda *a, **k: pytest.fail("refetched a finished cache"))
    cachemod.build_cache(tmp_path, ["hyc"], [2020, 2021], "t", "09-08", "09-09", chunk_hours=24)
    assert len(cachemod.load_cache(tmp_path, "hyc", "t")["time"]) == 96


def test_memory_cap_aborts_cleanly(monkeypatch):
    monkeypatch.setattr(cachemod, "current_rss_gb", lambda: 9.0)
    with pytest.raises(cachemod.MemoryLimitExceeded):
        cachemod.check_memory(4.0, "unit test")


@pytest.fixture(autouse=True)
def _restore_socket_timeout():
    import socket
    before = socket.getdefaulttimeout()
    yield
    socket.setdefaulttimeout(before)


def test_transient_errors_are_retried(monkeypatch):
    calls = []

    def flaky(dates, slices, priority=None, max_threads=50):
        calls.append(priority)
        if len(calls) < 3:
            raise OSError("connection reset")
        return fake_fetch(dates, slices)

    monkeypatch.setattr(cachemod, "fetch_wind", flaky)
    res, failed = cachemod.fetch_with_retry(pd.date_range("2020-09-08", periods=2, freq="h").tolist(),
                                            "aws", {}, pause=(0,))
    assert res is not None and not failed
    # AWS first (Herbie's own order), then Google first, then AWS again
    assert calls == [None, ["google", "aws", "nomads"], None]


def test_absent_files_are_not_a_network_error(monkeypatch):
    monkeypatch.setattr(cachemod, "fetch_wind", lambda *a, **k: None)
    assert cachemod.fetch_with_retry([pd.Timestamp("2020-09-08")], "aws", {}) == (None, False)


def test_network_outage_saves_nothing_for_the_year(tmp_path, monkeypatch):
    def down(dates, slices, priority=None, max_threads=50):
        raise OSError("network is down")

    monkeypatch.setitem(sys.modules, "herbie", types.SimpleNamespace(Herbie=FakeHerbie))
    monkeypatch.setattr(cachemod, "fetch_wind", down)
    monkeypatch.setattr(cachemod, "RETRY_PAUSE_S", (0,))
    with pytest.raises(cachemod.NetworkTrouble):
        cachemod.build_cache(tmp_path, ["hyc"], [2020], "t", "09-08", "09-09", chunk_hours=24)
    assert not (tmp_path / "ckpt_t" / "year_2020.npz").exists()
    assert not (tmp_path / "cache_hyc_t.npz").exists()
    # the link comes back: a rerun completes normally
    monkeypatch.setattr(cachemod, "fetch_wind", fake_fetch)
    cachemod.build_cache(tmp_path, ["hyc"], [2020], "t", "09-08", "09-09", chunk_hours=24)
    assert len(cachemod.load_cache(tmp_path, "hyc", "t")["time"]) == 48


def test_interrupted_run_keeps_checkpoints_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "herbie", types.SimpleNamespace(Herbie=FakeHerbie))
    monkeypatch.setattr(cachemod, "RETRY_PAUSE_S", (0,))

    def fail_2021(dates, slices, priority=None, max_threads=50):
        if dates[0].year == 2021:
            raise OSError("network is down")
        return fake_fetch(dates, slices)

    monkeypatch.setattr(cachemod, "fetch_wind", fail_2021)
    with pytest.raises(cachemod.NetworkTrouble):
        cachemod.build_cache(tmp_path, ["hyc"], [2020, 2021], "t", "09-08", "09-09", chunk_hours=24)
    assert (tmp_path / "ckpt_t" / "year_2020.npz").exists() and not (tmp_path / "ckpt_t" / "year_2021.npz").exists()
    seen = []

    def resumed(dates, slices, priority=None, max_threads=50):
        seen.append(dates[0].year)
        return fake_fetch(dates, slices)

    monkeypatch.setattr(cachemod, "fetch_wind", resumed)
    cachemod.build_cache(tmp_path, ["hyc"], [2020, 2021], "t", "09-08", "09-09", chunk_hours=24)
    assert set(seen) == {2021}                          # 2020 came from its checkpoint
    assert len(cachemod.load_cache(tmp_path, "hyc", "t")["time"]) == 96 and not (tmp_path / "ckpt_t").exists()


def test_no_files_after_an_error_is_a_failure(monkeypatch):
    answers = [OSError("connection reset"), None]

    def fetch(dates, slices, priority=None, max_threads=50):
        a = answers.pop(0)
        if isinstance(a, Exception):
            raise a
        return a

    monkeypatch.setattr(cachemod, "fetch_wind", fetch)
    assert cachemod.fetch_with_retry([pd.Timestamp("2020-09-08")], "aws", {}, pause=(0,)) == (None, True)


def test_fetch_wind_selects_mirrors_with_priority(monkeypatch):
    seen = []

    class FakeFastHerbie:
        file_exists = []

        def __init__(self, dates, **kwargs):
            seen.append(kwargs)

    monkeypatch.setitem(sys.modules, "herbie", types.SimpleNamespace(FastHerbie=FakeFastHerbie))
    assert cachemod.fetch_wind([pd.Timestamp("2020-09-08")], {}) is None
    assert cachemod.fetch_wind([pd.Timestamp("2020-09-08")], {}, priority=["google"]) is None
    assert "priority" not in seen[0] and seen[1]["priority"] == ["google"]
    assert not any("source" in kwargs for kwargs in seen)


def test_hour_wind_is_read_with_a_fresh_download():
    class Hour:
        def xarray(self, search, overwrite=False):
            assert overwrite
            grid = (("y", "x"), np.ones((2, 2)))
            return xr.Dataset({"u10": grid, "v10": grid},
                              coords={"valid_time": np.datetime64("2020-09-08T00:00", "ns")})

    vt, boxes = cachemod._read_cropped(Hour(), {"k": (slice(0, 1), slice(0, 2))})
    assert vt == pd.Timestamp("2020-09-08") and boxes["k"][0].shape == (1, 2)


def _one_hour_missing_from_the_chunk(monkeypatch, single):
    """Chunks return every hour but the first; `single(priority)` answers the one-hour retries."""
    asked = []

    def fetch(dates, slices, priority=None, max_threads=50):
        if len(dates) > 1:
            return fake_fetch(dates[1:], slices)
        asked.append(priority)
        return single(dates, slices, priority)

    monkeypatch.setitem(sys.modules, "herbie", types.SimpleNamespace(Herbie=FakeHerbie))
    monkeypatch.setattr(cachemod, "fetch_wind", fetch)
    return asked


def test_missing_hour_is_fetched_from_another_mirror(tmp_path, monkeypatch):
    def single(dates, slices, priority):
        if priority == ["aws"]:
            raise OSError("bad file on this mirror")
        return fake_fetch(dates, slices)

    asked = _one_hour_missing_from_the_chunk(monkeypatch, single)
    cachemod.build_cache(tmp_path, ["hyc"], [2020], "t", "09-08", "09-08", chunk_hours=24)
    assert asked == [["aws"], ["google"]]
    assert len(cachemod.load_cache(tmp_path, "hyc", "t")["time"]) == 24     # the AWS error did not matter


@pytest.mark.parametrize("error", [False, True])
def test_hour_no_mirror_supplies(tmp_path, monkeypatch, error):
    def single(dates, slices, priority):
        if error and priority == ["aws"]:
            raise OSError("connection reset")
        return None

    asked = _one_hour_missing_from_the_chunk(monkeypatch, single)
    build = lambda: cachemod.build_cache(tmp_path, ["hyc"], [2020], "t", "09-08", "09-08", chunk_hours=24)
    if error:                       # not known to be absent: save nothing, so a rerun tries again
        with pytest.raises(cachemod.NetworkTrouble):
            build()
        assert not (tmp_path / "cache_hyc_t.npz").exists()
    else:                           # absent everywhere: recorded as an archive gap
        build()
        assert "2020-09-08T00:00:00" in (tmp_path / "missing_t.json").read_text()
    assert asked == [["aws"], ["google"], ["azure"]]
