"""The Observability tab gets its data over HTTPS from the observability-data branch. No API key needed."""
import functools
import http.server
import json
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from shopguard import observability_data as od

ROOT = Path(__file__).resolve().parent.parent


def report(when, build="passed", sha="abc1234"):
    return {"meta": {"generated_at": when, "git_sha": sha, "build": build, "agent_model": "m", "guard_model": "g"},
            "summary": {"cases": 1, "passed": 1, "failed": 0, "warnings": 0, "total_cost_usd": 0.01}, "groups": {}, "cases": []}


@pytest.fixture
def server(tmp_path):
    """A real local web server, standing in for raw.githubusercontent.com."""
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    handler.log_message = lambda *a, **k: None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", tmp_path
    httpd.shutdown()


def test_fetch_remote_downloads_report_and_history(server):
    url, folder = server
    (folder / "latest.json").write_text(json.dumps(report("2026-12-02T06:00:00+00:00")))
    (folder / "history.json").write_text(json.dumps([{"git_sha": "abc1234"}]))
    rep, hist = od.fetch_remote(url)
    assert rep["meta"]["git_sha"] == "abc1234" and hist == [{"git_sha": "abc1234"}]


def test_fetch_remote_fails_quietly(server):
    url, folder = server
    assert od.fetch_remote(url) == (None, [])                      # 404: nothing published yet
    assert od.fetch_remote("http://127.0.0.1:9") == (None, [])      # nothing listening
    assert od.fetch_remote("") == (None, [])                        # remote turned off
    (folder / "latest.json").write_text(json.dumps(report("2026-12-02T06:00:00+00:00")))
    rep, hist = od.fetch_remote(url)                                # report but no history file
    assert rep is not None and hist == []


def test_pick_newest_prefers_the_most_recent_result():
    local = (report("2026-12-02T09:00:00+00:00", sha="local"), [])
    remote = (report("2026-12-02T06:00:00+00:00", sha="remote"), [{"x": 1}])
    assert od.pick_newest(local, remote)[2] == "local file"
    assert od.pick_newest((report("2026-12-01T00:00:00+00:00"), []), remote)[2] == "GitHub"
    assert od.pick_newest((None, []), remote)[0]["meta"]["git_sha"] == "remote"
    assert od.pick_newest((None, []), (None, [])) == (None, [], "")


def test_read_local_handles_missing_and_broken_files(tmp_path):
    assert od.read_local(tmp_path) == (None, [])
    (tmp_path / "latest.json").write_text("not json")
    assert od.read_local(tmp_path) == (None, [])
    (tmp_path / "latest.json").write_text(json.dumps(report("2026-12-02T06:00:00+00:00")))
    rep, hist = od.read_local(tmp_path)
    assert rep and hist == []


def test_publish_history_script_appends_and_trims(tmp_path):
    script = ROOT / ".github" / "scripts" / "publish_history.py"
    latest = tmp_path / "latest.json"
    prev, out = tmp_path / "previous.json", tmp_path / "history.json"
    run = lambda: subprocess.run([sys.executable, str(script), str(latest), str(prev), str(out)], check=True)

    for i in range(35):                                  # the first run has no previous file at all
        latest.write_text(json.dumps(report(f"2026-12-02T06:{i:02d}:00+00:00", sha=f"sha{i:04d}")))
        run()
        prev.write_text(out.read_text())
    history = json.loads(out.read_text())
    assert len(history) == 30 and history[-1]["git_sha"] == "sha0034" and history[0]["git_sha"] == "sha0005"
    assert set(history[-1]) == {"git_sha", "generated_at", "build", "passed", "cases", "warnings", "cost_usd"}
