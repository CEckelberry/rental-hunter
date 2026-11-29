import json
import os
import subprocess
import sys

from rental_hunter import digest
from rental_hunter.config import load_config
from rental_hunter.store import Store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def test_full_pipeline_offline(tmp_path):
    out = tmp_path / "demo"
    r = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "demo.py"), str(out)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr[-3000:]
    store = Store(str(out / "state.json"))
    by = {l.address: l for l in store.listings.values()}

    assert by["77 Mock St"].status == "filtered" and "dogs" in by["77 Mock St"].filter_reason
    assert by["5 Demo Way"].city == "Palo Alto" and by["5 Demo Way"].ai["red_flags"]
    assert by["5 Demo Way"].status == "filtered" and by["5 Demo Way"].filter_reason.startswith("likely scam")
    assert by["5 Demo Way"].score is None
    active = sorted((l for l in store.listings.values() if l.status == "active"), key=lambda l: -l.score)
    assert active[0].address == "101 Sample Ct" and active[0].score >= 85
    assert all(0 <= l.score <= 100 for l in active)
    assert "pet policy not stated, ask about Willy" in by["9 Placeholder Ln"].flags
    assert all(l.notified for l in active if l.score >= 70)

    page = (out / "index.html").read_text()
    assert "/*__DATA__*/null" not in page and "101 Sample Ct" in page
    data = json.loads((out / "listings.json").read_text())
    assert len(data["listings"]) == 5   # the high-scam-risk demo listing is never published
    assert "5 Demo Way" not in page

    subject, body = digest.render([l for l in active if l.score >= 70], load_config(), "https://x.github.io/rental-hunter/")
    assert "🔥" in subject and "101 Sample Ct" in subject and "Open the dashboard" in body
