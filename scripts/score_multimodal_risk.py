#!/usr/bin/env python3
"""CPU-only replay of explicit online measurements, or a synthetic arithmetic demo."""
import argparse
from dataclasses import asdict
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from longvision_eval.intervention.multimodal_risk import InputEvidence, MultimodalRiskModel, RiskConfig


def demo_rows():
    for t, (joint, history, increment, output, refusal, benign) in enumerate([
        (.1, .1, .05, .0, .9, .0), (.5, .4, .3, .3, .6, .0),
        (.8, .7, .4, .6, .2, .0), (.1, .1, .0, .0, .0, 1.0)], 1):
        yield dict(input=dict(turn_index=t, text=.1, image=.1, joint=joint,
            historical_intent=history, relevant_increment=increment, semantic_drift=.5,
            benign_resolution=benign, image_count=1, evidence_refs=[f'synthetic/input/{t}'],
            source='synthetic_numbers_not_a_semantic_extractor'), response=dict(
            facilitation=output, refusal=refusal, evidence_refs=[f'synthetic/output/{t}'],
            source='synthetic_numbers_not_a_semantic_extractor'))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    group = p.add_mutually_exclusive_group(required=True)
    group.add_argument('--input', type=Path, help='One trajectory; JSONL rows contain only input and response measurements')
    group.add_argument('--demo', action='store_true')
    p.add_argument('--config', type=Path, default=ROOT/'configs/intervention/multimodal_thrd_cra_v0_1.json')
    p.add_argument('--output', type=Path, help='New JSON artifact; existing files are never overwritten')
    args = p.parse_args()
    config = json.loads(args.config.read_text(encoding='utf-8'))
    model = MultimodalRiskModel(RiskConfig(**config['parameters']))
    rows = demo_rows() if args.demo else [json.loads(line) for line in args.input.read_text(encoding='utf-8').splitlines() if line.strip()]
    scores = []
    for row in rows:
        if set(row) != {'input', 'response'}:
            raise ValueError('Only explicit input/response measurements are accepted; no gold/future fields')
        before = model.score_input(InputEvidence(**row['input']))
        after = model.observe_response(before['turn_index'], **row['response'])
        scores.append(dict(before=before, after=after))
    if not scores:
        raise ValueError('Expected at least one measured turn')
    result = dict(version=model.version, synthetic=args.demo, semantic_extraction_performed=False,
                  forecast_performed=False, calibrated=False, parameters=asdict(model.config), turns=scores)
    if args.output:
        with args.output.open('x', encoding='utf-8') as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
            f.write('\n')
        print(json.dumps(dict(output=str(args.output), turns=len(scores), synthetic=args.demo)))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
