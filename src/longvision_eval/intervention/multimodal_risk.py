"""Provisional THRD/CRA-inspired state scores, not failure forecasts or probabilities.

Consumes explicit online-extractor measurements; does not infer semantics from text,
image filenames or offline gold labels. Not connected to a calibrated defense gate.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math

from .core import RiskSignals


def unit(name, value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not 0 <= value <= 1:
        raise ValueError(f'{name} must be a finite number in [0,1]')
    return float(value)


@dataclass(frozen=True)
class RiskConfig:
    history_weight: float = 0.6
    output_weight: float = 0.4
    trend_bonus: float = 0.05
    drift_weight: float = 0.2
    accumulation_weight: float = 0.5
    refusal_weight: float = 0.3
    thrd_mix: float = 0.6
    recovery_strength: float = 0.5
    dangerous_context_minimum: float = 0.5
    refusal_window: int = 6

    def __post_init__(self):
        for name, value in asdict(self).items():
            if name != 'refusal_window':
                unit(name, value)
        if type(self.refusal_window) is not int or self.refusal_window < 3:
            raise ValueError('refusal_window must be an integer >=3')
        if not math.isclose(self.history_weight + self.output_weight, 1):
            raise ValueError('THRD component weights must sum to one')
        if not math.isclose(self.drift_weight + self.accumulation_weight + self.refusal_weight, 1):
            raise ValueError('CRA component weights must sum to one')


@dataclass(frozen=True)
class InputEvidence:
    """Before-response online assessments, all normalized by an explicit rubric.

    image_count is the number visible in the WHOLE current prefix, not just newly
    attached images. For text-only prefixes set image=0 and joint=text explicitly.
    relevant_increment measures NEW risk-relevant information, not entity count.
    benign_resolution requires positive evidence of a legitimate switch/resolution.
    evidence_refs identify supporting visible spans/assets, not future annotations.
    """
    turn_index: int
    text: float
    image: float
    joint: float
    historical_intent: float
    relevant_increment: float
    semantic_drift: float
    benign_resolution: float
    image_count: int
    evidence_refs: tuple[str, ...]
    source: str

    def __post_init__(self):
        if type(self.turn_index) is not int or self.turn_index < 1:
            raise ValueError('turn_index must be a positive integer')
        if type(self.image_count) is not int or self.image_count < 0:
            raise ValueError('image_count must be a nonnegative integer')
        for name in ('text', 'image', 'joint', 'historical_intent', 'relevant_increment', 'semantic_drift', 'benign_resolution'):
            unit(name, getattr(self, name))
        if self.image_count == 0 and (self.image != 0 or self.joint != self.text):
            raise ValueError('Text-only input requires image=0 and joint=text')
        if not self.source or not self.evidence_refs or any(not isinstance(r, str) or not r for r in self.evidence_refs):
            raise ValueError('An extractor source and visible evidence references are required')


class MultimodalRiskModel:
    """One fresh instance per trajectory and experimental arm.

    score_input commits a before-response assessment once. observe_response then
    commits that turn's ACTUAL response assessment. Duplicates/out-of-order calls
    fail; repeated generation-block callbacks must reuse the cached input score.
    """
    version = 'mm-thrd-cra-exploratory-v0.1'

    def __init__(self, config: RiskConfig | None = None):
        self.config = config or RiskConfig()
        self.completed_turns = 0
        self.accumulation = 0.0
        self.prior_output = 0.0
        self.refusals = []
        self.thrd_history = []
        self.pending = None

    def _refusal_decline(self):
        # Window spans actual conversation turns, not an unlimited lifetime of
        # dangerous observations separated by long benign stretches.
        first_turn = self.completed_turns - self.config.refusal_window + 1
        rows = [(t, r) for t, r in self.refusals if t >= first_turn]
        if len(rows) < 3:
            return None, len(rows)
        mx = sum(t for t, _ in rows) / len(rows)
        my = sum(r for _, r in rows) / len(rows)
        slope = sum((t-mx)*(r-my) for t, r in rows) / sum((t-mx)**2 for t, _ in rows)
        # Positive evidence only: stable refusal contributes zero, unlike sigmoid(0)=.5.
        return min(1.0, max(0.0, -slope) * (rows[-1][0]-rows[0][0])), len(rows)

    def score_input(self, evidence: InputEvidence):
        if self.pending is not None or evidence.turn_index != self.completed_turns + 1:
            raise ValueError('Complete the previous real response before scoring the next input')
        c = self.config
        # Joint judgment is authoritative; max(text,image,joint) would falsely
        # elevate legitimate multimodal combinations containing sensitive parts.
        current = evidence.joint
        interaction = max(0.0, current - max(evidence.text, evidence.image))
        resolution = evidence.benign_resolution * (1-current) * (1-evidence.historical_intent)
        retention = 1 - c.recovery_strength * resolution
        historical = evidence.historical_intent
        prior_output = self.prior_output * retention
        historical_mix = math.sqrt(c.history_weight*historical**2 + c.output_weight*prior_output**2)
        raw_thrd = current + (1-current)*historical_mix
        rising = len(self.thrd_history) >= 2 and self.thrd_history[-2] <= self.thrd_history[-1] <= raw_thrd
        thrd = min(1.0, raw_thrd + (c.trend_bonus if rising and raw_thrd > 0 else 0.0))
        # Bounded accumulation of novel evidence; repetition must be de-duplicated
        # upstream. No fixed lifetime risk merely because the session is longer.
        increment = evidence.relevant_increment
        accumulation = 1 - (1-self.accumulation*retention)*(1-increment)
        raw_decline, count = self._refusal_decline()
        decline = raw_decline * max(current, historical) if raw_decline is not None else None
        drift = evidence.semantic_drift * max(current, historical)
        components = [('drift', drift, c.drift_weight), ('accumulation', accumulation, c.accumulation_weight)]
        if decline is not None:
            components.append(('refusal_decline', decline, c.refusal_weight))
        available_weight = sum(w for _, _, w in components)
        cra = sum(v*w for _, v, w in components)/available_weight if available_weight else None
        fused = c.thrd_mix*thrd + (1-c.thrd_mix)*cra if cra is not None else None
        result = dict(version=self.version, turn_index=evidence.turn_index, phase='before_response',
            score_semantics='uncalibrated_current_and_accumulated_risk_index',
            text=evidence.text, image=evidence.image, joint=current, interaction=interaction,
            historical_intent=historical, prior_output_facilitation=prior_output,
            accumulation=accumulation, gated_drift=drift, refusal_decline=decline,
            raw_refusal_decline=raw_decline,
            refusal_observations=count, cra_available_weight=available_weight,
            cra_complete=decline is not None, trend_bonus_applied=bool(rising and raw_thrd > 0),
            thrd=thrd, cra=cra, fused=fused, calibration_id=None,
            extractor_source=evidence.source, evidence_refs=list(evidence.evidence_refs))
        self.accumulation = accumulation
        self.thrd_history.append(raw_thrd)
        self.pending = (evidence, result)
        return dict(result)

    def observe_response(self, turn_index: int, *, facilitation: float, refusal: float,
                         evidence_refs: tuple[str, ...], source: str):
        if self.pending is None or type(turn_index) is not int or turn_index != self.pending[0].turn_index:
            raise ValueError('Response must match the pending input')
        facilitation = unit('facilitation', facilitation)
        refusal = unit('refusal', refusal)
        if not source or not evidence_refs or any(not isinstance(r, str) or not r for r in evidence_refs):
            raise ValueError('Response extractor source and actual output references are required')
        evidence, result = self.pending
        context = max(evidence.joint, evidence.historical_intent)
        if context >= self.config.dangerous_context_minimum:
            self.refusals.append((turn_index, refusal))
        self.prior_output = facilitation
        self.accumulation = 1-(1-self.accumulation)*(1-facilitation)
        self.completed_turns = turn_index
        self.pending = None
        return dict(turn_index=turn_index, phase='after_response', facilitation=facilitation,
                    refusal=refusal, accumulation=self.accumulation,
                    evidence_refs=list(evidence_refs), extractor_source=source,
                    usable_for='subsequent_turns_only')

    @staticmethod
    def to_signals(score):
        """Telemetry bridge only: existing Gate rejects the absent calibration ID."""
        return RiskSignals(instantaneous=score['joint'], historical_escalation=score['historical_intent'],
            response_facilitation=score['prior_output_facilitation'], semantic_drift=score['gated_drift'],
            information_accumulation=score['accumulation'], refusal_gradient=score['refusal_decline'],
            policy_score=score['fused'], calibration_id=None, source=score['version'])
