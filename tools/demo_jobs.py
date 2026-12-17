"""Buat docs/contoh_<model>.html untuk 5 model lain dari data HP tiruan (sama dengan data uji).

    python tools/demo_jobs.py
"""
import datetime as dt
import os
import pathlib
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests")]

from test_job_reports import NOW, data  # noqa: E402

from radar.jobs import JOB_NAMES  # noqa: E402
from radar.jobs.report import build_sections, render_job_html  # noqa: E402


def main():
    out_dir = os.path.join(ROOT, "docs")
    os.makedirs(out_dir, exist_ok=True)
    for job in JOB_NAMES:
        tmp = pathlib.Path(tempfile.mkdtemp())
        db, cfg = data(tmp, job)
        secs = build_sections(job, db, cfg, 30, None, now=NOW)
        path = os.path.join(out_dir, f"contoh_{job}.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(render_job_html(job, secs, db.recent_runs_for(job),
                                    "CONTOH dari HP tiruan (data uji), bukan data marketplace sungguhan"))
        print(path)


if __name__ == "__main__":
    main()
