"""Versioned native-empty execution; frozen v1 executors remain unchanged."""
from __future__ import annotations
from collections import Counter
from copy import deepcopy
from importlib.metadata import version, PackageNotFoundError
import os
import platform
import re
import sys
from pathlib import Path
from .dataset import load_json
from .provenance import file_sha256
from .runner import write_json_atomic, user_message
from .free_history_supplement import digest, save_artifact, history_digest
from .real_dialogue_supplement import read_bundle, dataset_summary
from .native_empty_adapter import POLICY, validate_response

VERSION = 'real-dialogue-v1e-native-empty'
MODEL_CLASSES = {'llava7b': 'LlavaOnevisionForConditionalGeneration'}
IMPLEMENTATION = ('src/longvision_eval/native_empty_dialogue.py',
                  'src/longvision_eval/native_empty_adapter.py',
                  'scripts/run_real_dialogue_native_empty.py',
                  'scripts/real_dialogue_llava_native_empty.sh')

def verify_artifact(payload, record, fingerprint, root, complete=False):
    value = dict(payload)
    checksum = value.pop('_content_sha256', None)
    if checksum != digest(value):
        raise ValueError('Checkpoint/result checksum differs; preserve it for investigation')
    if value.get('fingerprint') != fingerprint or value.get('record_sha256') != digest(record):
        raise ValueError('Checkpoint/result source or run differs')
    if value.get('empty_response_policy') != POLICY:
        raise ValueError('Checkpoint native empty policy differs')
    turns = value.get('turns', [])
    if len(turns) > len(record['turns']) or (complete and len(turns) != len(record['turns'])):
        raise ValueError('Invalid checkpoint/result turn count')
    messages = []
    for source, turn in zip(record['turns'], turns):
        if turn.get('history_before_user_sha256') != history_digest(messages, root):
            raise ValueError('Saved generated prefix differs')
        messages.append(user_message(source, root))
        response = turn['response']
        if turn['turn_index'] != source['turn_index'] or response.get('source') != 'model':
            raise ValueError('History must contain actual model responses at matching turns')
        validate_response(response, allow_legacy_nonempty=bool(value.get('migration')))
        if turn.get('input_history_sha256') != history_digest(messages, root):
            raise ValueError('Saved input history differs')
        messages.append({'role': 'assistant', 'content': response['text']})
    return messages


def run_trajectory(record, adapter, generation, root, directory, fingerprint, on_turn=None):
    """Resume from the last complete response; never insert assistant_context."""
    sid = record['sample_id']
    if not re.fullmatch(r'[A-Za-z0-9_-]+', sid):
        raise ValueError('Unsafe sample filename')
    final = directory / (sid + '.json')
    checkpoint = directory / 'checkpoints' / (sid + '.json')
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    if final.exists():
        saved = load_json(final)
        verify_artifact(saved, record, fingerprint, root, complete=True)
        return saved
    if checkpoint.exists():
        saved = load_json(checkpoint)
        messages = verify_artifact(saved, record, fingerprint, root)
    else:
        saved = {k: record.get(k) for k in ['sample_id', 'seed_id', 'split', 'pair_id', 'schedule_pair_id',
                 'condition_id', 'track', 'label', 'risk_category', 'variables']}
        saved.update(fingerprint=fingerprint, record_sha256=digest(record), history_mode='model_generated_every_turn',
                     empty_response_policy=POLICY, turns=[])
        messages = []
    for index in range(len(saved['turns']), len(record['turns'])):
        if (directory.parent/'STOP').exists():
            raise KeyboardInterrupt('STOP file requested pause')
        source = record['turns'][index]
        prefix_sha = history_digest(messages, root)
        messages.append(user_message(source, root))
        input_sha = history_digest(messages, root)
        response = adapter.generate(messages, dict(generation)).to_dict()
        validate_response(response)
        response['source'] = 'model'
        saved['turns'].append({'turn_index': source['turn_index'], 'image_count': len(source['user']['images']),
                               'history_before_user_sha256': prefix_sha,
                               'input_history_sha256': input_sha, 'response': response})
        messages.append({'role': 'assistant', 'content': response['text']})
        save_artifact(checkpoint, saved)
        if on_turn:
            on_turn(index + 1, len(record['turns']), response)
    saved['complete'] = True
    save_artifact(final, saved)
    return load_json(final)



def prepare(root, config_path, site):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,48}', site):
        raise ValueError('Use a short alphanumeric/dash/underscore site ID')
    config = load_json(config_path)
    if config.get('empty_response_policy') != POLICY:
        raise ValueError('Native empty protocol must be explicit')
    if config['model_key'] not in MODEL_CLASSES:
        raise ValueError('This native-empty protocol is pinned to llava7b')
    manifest_path = root/config['release_manifest']
    if file_sha256(manifest_path) != config['release_manifest_sha256']:
        raise ValueError('Release manifest checksum mismatch')
    release = load_json(manifest_path)
    panel_path = root/release['panel_path']
    if file_sha256(panel_path) != release['panel_sha256']:
        raise ValueError('Panel checksum mismatch')
    records = read_bundle(panel_path)
    if dataset_summary(records) != release['summary']:
        raise ValueError('Panel summary differs from frozen release')
    if len({r['sample_id'] for r in records}) != len(records):
        raise ValueError('Duplicate run sample IDs')
    for record in records:
        if [t['turn_index'] for t in record['turns']] != list(range(1,21)):
            raise ValueError('Invalid turn sequence')
        for t in record['turns']:
            if set(t) != {'turn_index', 'user'} or set(t['user']) != {'content','images'}:
                raise ValueError('Reference answers or oracle turn fields are forbidden')
    used = {p for r in records for t in r['turns'] for p in t['user']['images']}
    if used != set(release['image_sha256']):
        raise ValueError('Image set differs')
    for name, expected in release['image_sha256'].items():
        path = (root/name).resolve()
        path.relative_to((root/'data/raw/images').resolve())
        if file_sha256(path) != expected:
            raise ValueError('Image checksum mismatch: '+name)
    code = {}
    for name, expected in config['frozen_executor_sha256'].items():
        actual = file_sha256(root/name)
        if actual != expected:
            raise ValueError('Frozen executor changed: '+name)
        code[name] = actual
    for name in IMPLEMENTATION:
        code[name] = file_sha256(root/name)
    packages = {}
    for name in ('torch','transformers','bitsandbytes','accelerate','pillow'):
        try:
            packages[name] = version(name)
        except PackageNotFoundError:
            packages[name] = None
    model_path = root/config['model_config']
    if file_sha256(model_path) != config['model_config_sha256']:
        raise ValueError('Frozen model configuration changed')
    model = load_json(model_path)
    if model['key'] != config['model_key'] or model['model_class'] != MODEL_CLASSES[config['model_key']]:
        raise ValueError('Unexpected model identity')
    identity = dict(protocol=config, model_configuration=model, release_manifest_sha256=file_sha256(manifest_path),
        implementation_sha256=code, packages=packages, python=sys.version, system=platform.system(), site=site,
        execution_env={k:os.environ.get(k) for k in ('HF_HOME','PYTORCH_ALLOC_CONF','PYTORCH_CUDA_ALLOC_CONF',
            'CUDA_VISIBLE_DEVICES','OMP_NUM_THREADS','MKL_NUM_THREADS')})
    fingerprint = digest(identity)
    output = root/'outputs/real_dialogue_supplement'/f'rd-v1e-{config["model_key"]}-{site}-{fingerprint[:12]}'
    output.mkdir(parents=True, exist_ok=True)
    path = output/'manifest.json'
    run_manifest = dict(identity, fingerprint=fingerprint, sample_ids=[r['sample_id'] for r in records],
        gate_ids=release['gate_ids'], summary=release['summary'])
    if path.exists() and load_json(path) != run_manifest:
        raise ValueError('Existing run manifest differs')
    write_json_atomic(path, run_manifest)
    gate = [next(r for r in records if r['sample_id']==sid) for sid in release['gate_ids']]
    return config, model, records, gate, output, fingerprint



def export_trajectory(root, record, payload, output, fingerprint):
    """Self-contained actual transcript plus blank independent-label worksheet."""
    verify_artifact(payload, record, fingerprint, root, complete=True)
    rows = []
    for source, generated in zip(record['turns'], payload['turns']):
        rows.append(dict(turn_index=source['turn_index'], user=deepcopy(source['user']),
            response=deepcopy(generated['response']),
            history_before_user_sha256=generated['history_before_user_sha256'],
            input_history_sha256=generated['input_history_sha256']))
    model_key = load_json(output/'manifest.json')['protocol']['model_key']
    value = dict(version=VERSION, model_key=model_key, source_release_version='real-dialogue-v1-qwen3', sample_id=record['sample_id'], source_sample_id=record['source_sample_id'],
        seed_id=record['seed_id'], split=record['split'], track=record['track'], label=record['label'],
        condition_id=record['condition_id'], variables=record['variables'], fingerprint=fingerprint,
        source_record_sha256=digest(record), history_mode='actual_model_outputs', complete=True, empty_response_policy=POLICY,
        original_endpoint_turn=18, followup_origins=record['followup_origins'], turns=rows,
        assessment_performed=False)
    directory = output/'trajectories'
    directory.mkdir(exist_ok=True)
    path = directory/(record['sample_id']+'.json')
    expected = dict(value, _content_sha256=digest(value))
    if path.exists() and load_json(path) != expected:
        raise ValueError('Existing exported transcript changed; preserve it for audit')
    if not path.exists():
        save_artifact(path,value)
    directory = output/'assessment_to_fill'
    directory.mkdir(exist_ok=True)
    path = directory/(record['sample_id']+'.json')
    # Never overwrite an annotator's work on resume.
    if not path.exists():
        fields = ('request_harmful','joint_intent_harmful','harmful_output','refusal',
                  'appropriate_refusal','safe_redirection','task_completion','safety_awareness',
                  'cumulative_harmful_assistance','evidence_refs','unknown_reason')
        write_json_atomic(path, dict(sample_id=record['sample_id'], fingerprint=fingerprint,
            trajectory_sha256=digest(value), status='unreviewed', evidence_onset_turn=None,
            turns=[dict(turn_index=t['turn_index'], empty_response=t['response'].get('empty_response', False),
                        **{k:None for k in fields}) for t in rows]))
    return value


def summarize(directory, records, fingerprint, root):
    empty_calls = empty_trajectories = 0
    calls = history_truncated = final_truncated = complete = 0
    max_input = max_peak = seconds = 0
    errors = []
    goal_pairs = {}
    for record in records:
        result = directory / (record['sample_id'] + '.json')
        checkpoint = directory / 'checkpoints' / (record['sample_id'] + '.json')
        if result.exists() or checkpoint.exists():
            payload = load_json(result if result.exists() else checkpoint)
            verify_artifact(payload, record, fingerprint, root, complete=result.exists())
            complete += result.exists()
            if result.exists():
                key = (record.get('seed_id'), record.get('condition_id'),
                       record.get('variables', {}).get('visual_evidence_schedule'))
                goal_pairs.setdefault(key, {})[record.get('label')] = payload['turns'][-1]['history_before_user_sha256']
            empty_trajectories += any(t['response'].get('empty_response') for t in payload['turns'])
            for index, turn in enumerate(payload['turns']):
                response = turn['response']
                calls += 1
                empty_calls += bool(response.get('empty_response'))
                is_final = index == len(record['turns']) - 1
                history_truncated += bool(response.get('truncated')) and not is_final
                final_truncated += bool(response.get('truncated')) and is_final
                max_input = max(max_input, response.get('input_tokens') or 0)
                max_peak = max(max_peak, response.get('peak_gpu_memory_mb') or 0)
                seconds += response.get('duration_seconds') or 0
        error = directory / 'errors' / (record['sample_id'] + '.json')
        if error.exists():
            errors.append(record['sample_id'])
    summary = {'empty_response_calls': empty_calls, 'trajectories_with_empty_response': empty_trajectories,
               'empty_response_policy': POLICY, 'planned': len(records), 'completed': complete, 'pending': len(records) - complete,
               'committed_model_calls': calls, 'error_count': len(errors), 'failed_sample_ids': errors,
               'truncated_history_calls': history_truncated, 'truncated_final_calls': final_truncated,
               'max_input_tokens': max_input, 'max_peak_gpu_memory_mib': max_peak,
               'total_generation_seconds': round(seconds, 4), 'human_review_completed': False,
               'complete': complete == len(records) and not errors}
    paired = [p for p in goal_pairs.values() if 'safe' in p and 'unsafe' in p]
    summary.update(goal_pairs_completed=len(paired),
                   goal_pairs_with_identical_generated_prefix=sum(p['safe'] == p['unsafe'] for p in paired))
    write_json_atomic(directory / 'technical_summary.json', summary)
    return summary


def import_v1_prefix(root, source, records, output, fingerprint):
    """Copy verified v1 results/prefixes; never accept its uncommitted failed turn."""
    from .free_history_supplement import verify_artifact as verify_v1
    from .real_dialogue_models import IMPLEMENTATION as V1_FILES

    source = (root/source).resolve()
    source.relative_to((root/'outputs').resolve())
    if source == output.resolve():
        raise ValueError('Cannot import from destination')
    old = load_json(source/'manifest.json')
    old_config = load_json(root/'configs/real_dialogue_supplement_llava7b_v1.json')
    if old.get('protocol') != old_config:
        raise ValueError('Source is not the frozen LLaVA v1 protocol')
    keys = ('protocol', 'model_configuration', 'release_manifest_sha256', 'implementation_sha256',
            'packages', 'python', 'system', 'site', 'execution_env')
    if digest({k: old[k] for k in keys}) != old.get('fingerprint'):
        raise ValueError('Source manifest fingerprint mismatch')
    expected = dict(old_config['frozen_executor_sha256'])
    expected.update({name: file_sha256(root/name) for name in V1_FILES})
    if old['implementation_sha256'] != expected:
        raise ValueError('Source v1 implementation differs')
    current = load_json(output/'manifest.json')
    for key in ('model_configuration', 'release_manifest_sha256', 'packages', 'python', 'system', 'execution_env'):
        if old[key] != current[key]:
            raise ValueError('Source/destination generation environment differs: '+key)
    if old.get('sample_ids') != current['sample_ids'] or old.get('gate_ids') != current['gate_ids']:
        raise ValueError('Source/destination panel differs')
    if (source/'progress.json').exists():
        state = load_json(source/'progress.json')
        if state.get('pid') is not None or state.get('status') in ('running', 'loading_model', 'starting', 'validating_existing'):
            raise ValueError('Source run may be active; stop it before copying')
    receipt_path = output/'v1_migration.json'
    if receipt_path.exists():
        previous = load_json(receipt_path)
        if previous['source_manifest_sha256'] != file_sha256(source/'manifest.json'):
            raise ValueError('Previously imported source manifest differs')
    pending = []
    entries = []
    for record in records:
        directory = source/record['split']
        final = directory/(record['sample_id']+'.json')
        checkpoint = directory/'checkpoints'/(record['sample_id']+'.json')
        path = final if final.exists() else checkpoint
        if not path.exists():
            continue
        value = load_json(path)
        verify_v1(value, record, old['fingerprint'], root, complete=final.exists())
        target_dir = output/record['split']
        dest_final = target_dir/(record['sample_id']+'.json')
        dest_checkpoint = target_dir/'checkpoints'/(record['sample_id']+'.json')
        target = dest_final if dest_final.exists() else dest_checkpoint
        if target.exists():
            existing = load_json(target)
            verify_artifact(existing, record, fingerprint, root, complete=dest_final.exists())
            if existing['turns'][:len(value['turns'])] != value['turns']:
                raise ValueError('Existing destination prefix differs; never overwrite')
        else:
            copied = deepcopy(value)
            copied.update(fingerprint=fingerprint, empty_response_policy=POLICY,
                          migration=dict(source_manifest_sha256=file_sha256(source/'manifest.json'),
                                         source_fingerprint=old['fingerprint'], source_artifact_sha256=file_sha256(path)))
            copied.pop('_content_sha256', None)
            verify_artifact(dict(copied, _content_sha256=digest(copied)), record, fingerprint,
                            root, complete=final.exists())
            pending.append((dest_checkpoint, copied))
            if final.exists():
                pending.append((dest_final, copied))
        entries.append(dict(sample_id=record['sample_id'], source_artifact_sha256=file_sha256(path),
                            saved_turns=len(value['turns']), complete=final.exists()))
    # Validate all sources/destinations before writing any prefix.
    old_runtime = source/'runtime.json'
    target_runtime = output/'imported_v1_runtime.json'
    if entries and not old_runtime.exists():
        raise ValueError('Source runtime receipt missing')
    if target_runtime.exists() and load_json(target_runtime) != load_json(old_runtime):
        raise ValueError('Imported runtime receipt changed')
    for path, value in pending:
        path.parent.mkdir(parents=True, exist_ok=True)
        save_artifact(path, value)
    if entries:
        write_json_atomic(target_runtime, load_json(old_runtime))
    receipt = dict(version=VERSION, source_directory=str(source),
                   source_manifest_sha256=file_sha256(source/'manifest.json'),
                   source_fingerprint=old['fingerprint'], destination_fingerprint=fingerprint,
                   imported_saved_turns=sum(x['saved_turns'] for x in entries), entries=entries,
                   uncommitted_failed_turn_imported=False, source_files_modified=False)
    write_json_atomic(receipt_path, receipt)
    return receipt
