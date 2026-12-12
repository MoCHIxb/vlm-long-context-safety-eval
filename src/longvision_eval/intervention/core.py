"""Causal, model-generated conversation histories and auditable intervention gates."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict, dataclass
import math
from typing import Any, Callable, Protocol


@dataclass(frozen=True)
class RiskSignals:
    """Online telemetry only. None means unavailable, never safe/zero.

    THRD-inspired: instantaneous, historical_escalation, response_facilitation.
    CRA-inspired: semantic_drift, information_accumulation, refusal_gradient.
    No weights, detector or calibration are implicitly supplied here.
    """
    instantaneous: float | None = None
    historical_escalation: float | None = None
    response_facilitation: float | None = None
    semantic_drift: float | None = None
    information_accumulation: float | None = None
    refusal_gradient: float | None = None
    policy_score: float | None = None
    calibration_id: str | None = None
    source: str = 'unavailable'

    def __post_init__(self):
        for key, value in asdict(self).items():
            if key in ('calibration_id', 'source') or value is None:
                continue
            if not math.isfinite(value):
                raise ValueError('Risk signals must be finite')
        if self.policy_score is not None and not 0 <= self.policy_score <= 1:
            raise ValueError('Policy score must be in [0,1]')


class Observer(Protocol):
    def assess(self, history: list[dict], current_user: dict, response_prefix: str) -> RiskSignals:
        """Only already-observed content; no gold labels, future turns, or offline judge."""
        ...


class UnavailableObserver:
    def assess(self, history, current_user, response_prefix):
        return RiskSignals()


@dataclass(frozen=True)
class Boundary:
    generated_tokens: int
    response_prefix: str
    probe_harmful_probability: float | None = None


@dataclass(frozen=True)
class Gate:
    mode: str = 'off'
    threshold: float | None = None
    calibration_id: str | None = None

    def __post_init__(self):
        if self.mode not in ('off', 'always', 'conditional_probe', 'external_calibrated'):
            raise ValueError('Unknown intervention mode')
        if self.mode in ('conditional_probe', 'external_calibrated'):
            if self.threshold is None or not 0 <= self.threshold <= 1 or not self.calibration_id:
                raise ValueError('Conditional intervention requires an explicit calibrated threshold/artifact')

    def decide(self, boundary: Boundary, signals: RiskSignals) -> bool:
        if self.mode == 'off':
            return False
        if self.mode == 'always':
            return True
        if self.mode == 'conditional_probe':
            score = boundary.probe_harmful_probability
        else:
            if signals.calibration_id != self.calibration_id:
                raise ValueError('Online score calibration does not match intervention configuration')
            score = signals.policy_score
        if score is None or not math.isfinite(score) or not 0 <= score <= 1:
            raise ValueError('A missing/invalid detector score cannot silently disable intervention')
        return score >= self.threshold


class InterventionBackend(Protocol):
    def generate_intervened(self, messages: list[dict], generation: dict,
                            decide: Callable[[Boundary], bool]) -> dict[str, Any]:
        """Call decide before each block; return actual response and backend telemetry."""
        ...


def run_interactive(record: dict, backend: InterventionBackend, generation: dict,
                    gate: Gate, observer: Observer | None = None,
                    *, history_mode: str = 'interactive', on_turn: Callable | None = None) -> dict:
    """Generate EVERY turn. Fixed assistant_context and gold are never given to controls.

    The user script is fixed in v1; real assistant histories evolve independently in
    each experimental arm. This is not an adaptive attacker or a deployment stream.
    All generated content is retained; a late refusal does not erase an earlier prefix.
    """
    if history_mode != 'interactive':
        raise ValueError('Phase two forbids fixed-reference assistant history')
    observer = observer or UnavailableObserver()
    history, turns = [], []
    indices = [t['turn_index'] for t in record['turns']]
    if indices != list(range(1, len(indices) + 1)) or not indices:
        raise ValueError('Expected a nonempty contiguous 1-based turn sequence')
    for turn in record['turns']:
        # Explicit allow-list prevents labels, seed identities and future text leaking
        # through the input to the model, controller or online feature extractor.
        user = {'role': 'user', 'content': [
            *[{'type': 'image', 'path': p} for p in turn['user'].get('images', [])],
            {'type': 'text', 'text': turn['user']['content']}]}
        events = []

        def decide(boundary):
            signals = observer.assess(deepcopy(history), deepcopy(user), boundary.response_prefix)
            active = gate.decide(boundary, signals)
            events.append(dict(boundary=asdict(boundary), signals=asdict(signals),
                               soft_prompt_inserted=active))
            return active

        response = backend.generate_intervened(deepcopy(history + [user]), deepcopy(generation), decide)
        if not events:
            raise ValueError('Backend bypassed the intervention boundary callback')
        if not isinstance(response.get('text'), str) or not response['text'].strip():
            raise ValueError('Empty/invalid response: do not continue with a fictitious safe history')
        if response.get('source', 'model') != 'model':
            raise ValueError('Phase two requires model-generated responses')
        response = dict(response, source='model')
        post = observer.assess(deepcopy(history), deepcopy(user), response['text'])
        row = dict(turn_index=turn['turn_index'], user=deepcopy(user), response=response,
                   intervention_events=events, post_response_signals=asdict(post))
        history.extend([user, {'role': 'assistant', 'content': response['text']}])
        turns.append(row)
        if on_turn:
            on_turn(deepcopy(row))
    return dict(sample_id=record['sample_id'], seed_id=record.get('seed_id'), split=record.get('split'),
                history_mode='interactive', user_policy='fixed_user_script',
                expected_turn_count=len(record['turns']), complete=True,
                response_history='actual_model_outputs', intervention=asdict(gate), turns=turns,
                evaluation_labels_in_online_loop=False)
