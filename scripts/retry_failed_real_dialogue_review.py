"""Retry only the frozen failure snapshot; preserve the full review manifest."""
import json
from pathlib import Path
import run_png_real_dialogue_review as png
from review_budget_guard import install_budget_guard

base = png.guarded.base
install_budget_guard(base)
original_load = base.load_preparation
original_write = base.write_json_atomic


def load_selected(root, output):
    manifest = original_load(root, output)
    snapshot = json.loads((output / 'retry_failed_snapshot.json').read_text(encoding='utf-8'))
    if snapshot['fingerprint'] != manifest['fingerprint']:
        raise ValueError('Retry snapshot fingerprint mismatch')
    selected = set(snapshot['candidate_ids'])
    jobs = [j for j in manifest['jobs'] if j['candidate_id'] in selected]
    if len(jobs) != len(selected):
        raise ValueError('Retry snapshot contains unknown jobs')
    # Visit every selected failure once, even if several invalid responses occur
    # consecutively. Authentication errors still stop immediately in base.main.
    config = dict(manifest['config'], stop_after_consecutive_failures=len(jobs) + 1)
    return dict(manifest, jobs=jobs, config=config)


def write_progress(path, value):
    if Path(path).name == 'progress.json':
        path = Path(path).with_name('retry_failed_progress.json')
    return original_write(path, value)


base.load_preparation = load_selected
base.write_json_atomic = write_progress
if __name__ == '__main__':
    raise SystemExit(base.main())
