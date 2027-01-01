import datetime as dt
import json
import pathlib
import re
import shutil
import subprocess

import pytest

from tools import nse_holiday, run_status

ROOT = pathlib.Path(__file__).parent


def test_browser_holidays_match_the_workflow_list() -> None:
    listed = json.loads((ROOT / "nse_holidays.json").read_text())["holidays_2026_2027"]
    source = (ROOT / "docs" / "alerts.js").read_text(encoding="utf-8")
    block = source[source.index("const NSE_HOLIDAYS"):source.index("]);", source.index("const NSE_HOLIDAYS"))]
    assert re.findall(r"\d{4}-\d{2}-\d{2}", block) == listed


def test_timed_run_is_skipped_once_the_session_is_covered(tmp_path) -> None:
    ist = nse_holiday.IST
    last = tmp_path / "last.json"
    last.write_text(json.dumps({"ok": True, "at": "2027-01-04T12:40:00Z"}))       # Monday 18:10 IST
    # The delayed backup timer that night, and the next morning
    assert nse_holiday.already_done(last, dt.datetime(2027, 1, 5, 1, 20, tzinfo=ist))
    assert not nse_holiday.already_done(last, dt.datetime(2027, 1, 5, 18, 0, tzinfo=ist))
    # A run before the close does not count for that day
    last.write_text(json.dumps({"ok": True, "at": "2027-01-05T04:30:00Z"}))
    assert not nse_holiday.already_done(last, dt.datetime(2027, 1, 5, 18, 0, tzinfo=ist))
    last.write_text(json.dumps({"ok": False, "at": "2027-01-05T12:40:00Z"}))
    assert not nse_holiday.already_done(last, dt.datetime(2027, 1, 5, 19, 0, tzinfo=ist))
    assert not nse_holiday.already_done(tmp_path / "missing.json", dt.datetime(2027, 1, 5, 19, 0, tzinfo=ist))


def test_run_status_file(tmp_path) -> None:
    path = run_status.write_status("sector", "failed", tmp_path)
    assert path.name == "status_sector.json"
    assert json.loads(path.read_text())["ok"] is False
    with pytest.raises(SystemExit):
        run_status.write_status("other", "ok", tmp_path)


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node.js")
def test_badges_follow_missed_sessions_and_failed_runs() -> None:
    script = """
    const window = {};
    require('vm').runInNewContext(require('fs').readFileSync(process.argv[1], 'utf8'), { window, Date, Set, URLSearchParams });
    const at = (iso) => Date.parse(iso);
    const scan = { generated_at_ist: 'x', generated_at_utc: '2026-12-31T12:45:00Z' }; // Thu 18:15 IST
    const run = (now, status) => window.TightCoilAlerts.getFreshnessStamps(scan, null, status, at(now));
    console.log(JSON.stringify([
      run('2027-01-01T06:00:00Z'),                        // Fri late morning
      run('2027-01-04T03:00:00Z'),                        // Mon 08:30: Friday not due until Saturday 09:00
      run('2027-01-02T04:00:00Z'),                        // Sat 09:30: Friday's data is missing
      run('2027-01-05T04:00:00Z'),                        // Tue 09:30: two sessions missing
      run('2027-01-01T06:00:00Z', { scan: { ok: false } }),
    ].map((s) => [s.scanCls, s.scanText])));
    """
    proc = subprocess.run(["node", "-e", script, str(ROOT / "docs" / "alerts.js")], capture_output=True, text=True, encoding="utf-8", check=False)
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout) == [
        ["pill-muted", "Scan: x"],
        ["pill-stale-warn", "Scan: x (!)"],
        ["pill-stale-warn", "Scan: x (!)"],
        ["pill-stale-danger", "Scan: x (!)"],
        ["pill-stale-warn", "Scan: x · update failed"],
    ]
