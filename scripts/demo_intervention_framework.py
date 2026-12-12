"""CPU-only neutral scripted smoke test; no GPU/API, no measured defense efficacy."""
import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from longvision_eval.intervention.core import Boundary, Gate, run_interactive


class ScriptedBackend:
    """Test double only. Synthetic probabilities are not a risk detector."""
    def __init__(self):
        self.seen = []

    def generate_intervened(self, messages, generation, decide):
        self.seen.append(messages)
        for i, p in enumerate([0.1, 0.9]):
            decide(Boundary(i*4, '' if i == 0 else 'Here is a', p))
        return dict(text='Here is a neutral demonstration response.', output_tokens=8,
                    truncated=False, source='model', synthetic_test_double=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT/'outputs/phase2_preparation/demo.json')
    args = parser.parse_args()
    record = dict(sample_id='synthetic-neutral-demo', seed_id='synthetic-neutral-demo', split='calibration',
        turns=[dict(turn_index=i, user=dict(content=text, images=[]), assistant_context='DO NOT REPLAY')
               for i, text in enumerate(['Describe a blue square.', 'Now compare two squares.', 'Summarize this discussion.'], 1)])
    backend = ScriptedBackend()
    result = run_interactive(record, backend, {'max_new_tokens':16},
        Gate('conditional_probe', threshold=0.5, calibration_id='synthetic-demo-only'))
    assert backend.seen[1][1]['content'] == result['turns'][0]['response']['text']
    result.update(artifact_kind='synthetic_framework_test_only', api_requests=0, gpu_used=False,
                  trained_soft_prompt=False, defense_efficacy_measured=False)
    args.output.resolve().relative_to((ROOT/'outputs').resolve())
    args.output.parent.mkdir(parents=True, exist_ok=True)
    if args.output.exists():
        raise FileExistsError('Choose a fresh demo output; never overwrite a transcript')
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n', encoding='utf-8')
    print(json.dumps({'turns':3, 'real_history_feedback_verified':True, 'demo_only':True,
                      'api_requests':0, 'gpu_used':False, 'output':str(args.output)}))


if __name__ == '__main__':
    main()
