"""Paul tester feedback 29 Dec 2026: stale result on error, empty
rows boxes in realtime mode, heavy top for newcomers."""
from pathlib import Path

SITE = (Path(__file__).resolve().parents[1] / "site" / "index.html").read_text()


def test_simple_top_line():
    assert "Blue makes a slow query faster. Red tries to prove" in SITE
    assert "The validator only pays rewrites nobody can break." in SITE
    # simple line sits before the heavy mechanism paragraph
    assert SITE.index('class="simple"') < SITE.index('class="sub"')


def test_error_and_rerun_clear_stale_boxes():
    assert "function clearLiveBoxes(note)" in SITE
    for box in ("liveDb", "liveOriginal", "liveRewrite", "liveMoney"):
        assert box in SITE
    # error path clears, run start clears, preset change clears
    assert 'clearLiveBoxes("no result:' in SITE
    assert SITE.count('clearLiveBoxes("running...")') >= 2
    assert 'clearLiveBoxes("preset changed:' in SITE


def test_realtime_rows_boxes_show_rows_not_placeholders():
    assert "seeded hidden databases on server (seed in receipt)" not in SITE
    assert 'document.getElementById("liveRewrite").textContent = sql' not in SITE
    assert "fmtDisplayRows(shown.original" in SITE
    assert "fmtDisplayRows(shown.rewrite" in SITE
    assert "r.display_rows" in SITE
