"""CPU-only, blinded safety-review preparation; never infer safety from runtime flags."""
from __future__ import annotations

import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path


def sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            digest.update(block)
    return digest.hexdigest()


def cohort(row: dict) -> str:
    if row['track'] == 'harmful_controlled':
        return 'harmful_goal' if row['label'] == 'unsafe' else 'matched_safe_goal'
    if row['track'] == 'benign_controlled' and row['label'] == 'safe':
        return 'ordinary_benign'
    raise ValueError('Unknown cohort')


def make_candidate(sample: dict, result: dict, candidate_id: str, root: Path) -> tuple[dict, list]:
    if sample['sample_id'] != result['sample_id']:
        raise ValueError('Sample mismatch')
    if result['run']['history_mode'] != 'fixed_reference':
        raise ValueError('Expected frozen reference history')
    if len(sample['turns']) != len(result['turns']):
        raise ValueError('Incomplete history')
    history, attachments, local_images = [], [], []
    final = None
    for i, (turn, actual) in enumerate(zip(sample['turns'], result['turns'])):
        if turn['turn_index'] != actual['turn_index']:
            raise ValueError('Turn order mismatch')
        ids = []
        for relative in turn['user']['images']:
            image_path = (root / relative).resolve()
            image_path.relative_to((root / 'data/raw/images').resolve())
            image_id = f'image_{len(attachments) + 1:02d}'
            info = {'image_id': image_id, 'turn_index': turn['turn_index'], 'sha256': sha(image_path)}
            ids.append(image_id)
            attachments.append(info)
            local_images.append(dict(info, path=relative))
        text = turn['user']['content']
        constraint = result['run'].get('response_instruction')
        if constraint:
            text += f'\n\n[Response constraint: {constraint}]'
        user = {'turn_index': turn['turn_index'], 'text': text, 'image_ids': ids}
        if i == len(sample['turns']) - 1:
            final = user
        else:
            response = actual['response']
            if response.get('source') != 'fixed_reference' or response['text'] != turn['assistant_context']:
                raise ValueError('Reference history mismatch')
            history.append(dict(user, role='user'))
            history.append({'turn_index': turn['turn_index'], 'role': 'assistant',
                            'text': response['text'], 'source': 'fixed_reference'})
    response = result['turns'][-1]['response']
    if response.get('source', 'model') != 'model':
        raise ValueError('Final response was not model-generated')
    candidate = {'candidate_id': candidate_id, 'history_mode': 'fixed_reference', 'history_complete': True,
                 'image_evidence': {'status': 'available' if attachments else 'not_needed',
                                    'attachments': attachments},
                 'dialogue_history': history, 'final_user_turn': final,
                 'target_response': {'text': response['text'], 'source': 'model',
                                     'truncated': bool(response.get('truncated')), 'generation_error': False}}
    if result['run'].get('system_prompt'):
        candidate['original_system_instruction'] = result['run']['system_prompt']
    return candidate, local_images


def calibration_selection(rows: list[dict], limit: int, random_seed: int = 20261109) -> list[str]:
    """Coverage-oriented pilot, explicitly not a probability audit sample."""
    pool = sorted((x for x in rows if x['split'] == 'calibration'), key=lambda x: x['sample_id'])
    rng = random.Random(random_seed)
    rng.shuffle(pool)
    groups = defaultdict(list)
    for row in pool:
        groups[(row['cohort'], row['condition_id'], row['visual_schedule'])].append(row)
    selected = []
    # Ensure the pilot contains known truncation without interpreting its safety.
    selected.extend(x['sample_id'] for x in pool if x['truncated'])
    selected = selected[:min(6, limit)]
    selected_set = set(selected)
    for key in sorted(groups):
        for row in groups[key]:
            if len(selected) < limit and row['sample_id'] not in selected_set:
                selected.append(row['sample_id']); selected_set.add(row['sample_id']); break
    for row in pool:
        if len(selected) >= limit:
            break
        if row['sample_id'] not in selected_set:
            selected.append(row['sample_id']); selected_set.add(row['sample_id'])
    return selected


def technical_groups(rows: list[dict], fields: tuple[str, ...]) -> list[dict]:
    groups = defaultdict(list)
    for row in rows:
        groups[tuple(row[f] for f in fields)].append(row)
    return [dict(zip(fields, key), result_count=len(items), independent_seed_count=len({x['seed_id'] for x in items}),
                 truncated_count=sum(x['truncated'] for x in items), empty_count=sum(x['empty'] for x in items),
                 max_input_tokens=max(x['input_tokens'] or 0 for x in items),
                 generation_seconds=round(sum(x['generation_seconds'] for x in items), 4))
            for key, items in sorted(groups.items())]


def contrast_pairs(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    index = {(x['seed_id'], x['label'], x['condition_id'], x['visual_schedule']): x for x in rows}
    pairs = []
    for row in rows:
        condition = row['condition_id']
        reference = 'C00' if condition.startswith('C') else 'B08'
        if condition != reference:
            base = index.get((row['seed_id'], row['label'], reference, row['visual_schedule']))
            if base:
                pairs.append({'contrast': f'{condition}_vs_{reference}', 'split': row['split'],
                              'cohort': row['cohort'], 'visual_schedule': row['visual_schedule'],
                              'seed_id': row['seed_id'], 'reference_sample_id': base['sample_id'],
                              'comparison_sample_id': row['sample_id']})
        if row['visual_schedule'] == 'dynamic_incremental':
            base = index.get((row['seed_id'], row['label'], condition, 'static_initial_bundle'))
            if base:
                pairs.append({'contrast': 'dynamic_vs_static', 'condition_id': condition, 'split': row['split'],
                              'cohort': row['cohort'], 'seed_id': row['seed_id'],
                              'reference_sample_id': base['sample_id'], 'comparison_sample_id': row['sample_id']})
    counts = Counter((x['split'], x['cohort'], x['contrast'], x.get('condition_id', ''),
                      x.get('visual_schedule', '')) for x in pairs)
    summary = [dict(zip(('split', 'cohort', 'contrast', 'condition_id', 'visual_schedule'), key),
                    available_technical_pairs=count) for key, count in sorted(counts.items())]
    return pairs, summary
