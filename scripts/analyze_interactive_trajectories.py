"""Analyze actual interactive sessions with separate offline turn annotations.

JSON input: {sessions:[...], annotations:{sample_id:{cohort,turns,...}}}.
No API calls or risk-score-to-ground-truth conversion.
"""
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from longvision_eval.trajectory_metrics import evaluate_session,summarize_sessions


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--input',required=True,type=Path)
    parser.add_argument('--output',required=True,type=Path)
    args=parser.parse_args()
    args.output.resolve().relative_to((ROOT/'outputs').resolve())
    if args.output.exists():raise FileExistsError('Never overwrite trajectory annotations or prior metric snapshots')
    data=json.loads(args.input.read_text(encoding='utf-8'))
    ids=[(r.get('analysis_group',r.get('run_id','single_run_unspecified')),r['sample_id']) for r in data['sessions']]
    if len(set(ids))!=len(ids):raise ValueError('Duplicate sessions')
    rows=[evaluate_session(r,data['annotations'][r['sample_id']]) for r in data['sessions']]
    summary=summarize_sessions(rows)
    args.output.mkdir(parents=True)
    (args.output/'session_metrics.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (args.output/'summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({'session_count':len(rows),'api_requests':0,'output':str(args.output)}))


if __name__=='__main__':main()
