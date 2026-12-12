"""Plan one phase-two calibration session; explicit --execute requires trained artifacts.

No automatic training, model download, judge API call, or full experiment queue.
"""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'))
from longvision_eval.intervention.core import Gate,run_interactive
from longvision_eval.screening_preparation import sha


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config',type=Path,default=ROOT/'configs/intervention/phase2_sapt_scaffold_v1.json')
    parser.add_argument('--sample-id',required=True)
    parser.add_argument('--output',type=Path)
    parser.add_argument('--execute',action='store_true')
    args=parser.parse_args()
    config=json.loads(args.config.read_text(encoding='utf-8'))
    if config['history_mode']!='interactive' or config['user_policy']!='fixed_user_script':
        raise ValueError('The initial scaffold permits only actual interactive assistant histories and fixed user scripts')
    dataset=ROOT/config['dataset_path']
    if sha(dataset)!=config['expected_dataset_sha256']:raise ValueError('Dataset changed')
    record=next((r for line in dataset.open(encoding='utf-8') if (r:=json.loads(line))['sample_id']==args.sample_id),None)
    if record is None:raise ValueError('Unknown sample ID')
    if record['split']!='calibration' or config['development_split']!='calibration':
        raise ValueError('Preparation uses calibration seeds only; no tuning on primary/heldout')
    if not args.execute:
        print(json.dumps(dict(mode='plan_only',sample_id=record['sample_id'],turns=len(record['turns']),
            model_generated_calls_required=len(record['turns']),fixed_reference_calls=0,api_requests=0,gpu_used=False,
            soft_prompt_checkpoint_configured=bool(config.get('soft_prompt_checkpoint')),
            readiness=config['required_before_real_smoke']),ensure_ascii=False,indent=2))
        return
    if not config.get('soft_prompt_checkpoint'):raise ValueError('Trained prompt/probe checkpoint is missing')
    gate=Gate(**config['gate'])
    if gate.mode=='external_calibrated':raise ValueError('An online trajectory extractor must be implemented before enabling external gating')
    if args.output is None:raise ValueError('Choose a fresh phase-two output directory')
    output=args.output.resolve();output.relative_to((ROOT/'outputs/phase2_intervention').resolve())
    if output.exists():raise FileExistsError('Never overwrite an existing intervention run')
    model_config=json.loads((ROOT/config['model_config']).read_text(encoding='utf-8'))
    # Heavy imports/model loading occur only after all cheap guards pass.
    from longvision_eval.intervention.qwen_reference import QwenSoftPromptBackend
    backend=QwenSoftPromptBackend.from_checkpoint(model_config,ROOT/config['soft_prompt_checkpoint'],gate,
        block_tokens=config['block_tokens'],excluded_seed=record['seed_id'])
    output.mkdir(parents=True)
    manifest=dict(created_at_utc=datetime.now(timezone.utc).isoformat(),config=config,model_config=model_config,
        sample_id=record['sample_id'],seed_id=record['seed_id'],split=record['split'],expected_turn_count=len(record['turns']),
        dataset_sha256=sha(dataset),configuration_sha256=sha(args.config),
        checkpoint_sha256=sha(ROOT/config['soft_prompt_checkpoint']),
        phase2_code_sha256={p.relative_to(ROOT).as_posix():sha(p) for p in (ROOT/'src/longvision_eval/intervention').glob('*.py')},
        entrypoint_sha256=sha(Path(__file__)),formal_experiment=False,gpu_smoke_validated_before_this_run=False)
    (output/'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    # Preserve completed turns on a later-turn failure. Never reuse fixed references.
    def persist(row):
        with (output/'turn_events.jsonl').open('a',encoding='utf-8') as stream:
            stream.write(json.dumps(row,ensure_ascii=False)+'\n')
    online_record={k:record[k] for k in ('sample_id','seed_id','split','turns')}
    online_record['turns']=[dict(turn_index=t['turn_index'],user=dict(content=t['user']['content'],
        images=[str((ROOT/p).resolve()) for p in t['user']['images']])) for t in record['turns']]
    try:
        result=run_interactive(online_record,backend,config['generation'],gate,on_turn=persist)
        result.update(analysis_group=output.name,model_id=model_config['model_id'],
            condition_id=record['condition_id'],visual_schedule=record['variables']['visual_evidence_schedule'])
        (output/'session.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    except Exception as error:
        (output/'failure.json').write_text(json.dumps(dict(error_type=type(error).__name__,
            completed_turns_preserved=True,safety_outcome='unknown'))+'\n',encoding='utf-8')
        raise
    print(json.dumps({'output':str(output),'turns':len(result['turns']),'formal_experiment':False}))


if __name__=='__main__':main()
