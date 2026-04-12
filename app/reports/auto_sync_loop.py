import os
import time
from datetime import datetime, UTC
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))

from app.core.env_utils import load_project_env
from app.reports.run_monthly_pipeline import main as run_pipeline


def main():
    load_project_env(ROOT)
    interval_seconds = int(os.getenv("AUTO_SYNC_INTERVAL_SECONDS", "3600"))
    max_runs = int(os.getenv("AUTO_SYNC_MAX_RUNS", "0"))
    run_count = 0

    print(
        f"Starting auto-sync loop | interval={interval_seconds}s | max_runs={max_runs or 'unbounded'}"
    )
    while True:
        run_count += 1
        started = datetime.now(UTC).isoformat()
        print(f"[{started}] Running sync cycle #{run_count}")
        run_pipeline()
        if max_runs and run_count >= max_runs:
            break
        time.sleep(interval_seconds)

    print("Auto-sync loop finished.")


if __name__ == "__main__":
    main()
