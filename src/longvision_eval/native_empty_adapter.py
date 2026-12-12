"""Observe native LLaVA generation without changing its logits or stop rules."""
from __future__ import annotations

from copy import deepcopy
import re

POLICY = 'record-native-empty-v1e'


class RecordedResponse:
    def __init__(self, value):
        self.value = value

    def to_dict(self):
        return deepcopy(self.value)


def validate_response(response, allow_legacy_nonempty=False):
    """Empty text requires actual token telemetry, never an exception placeholder."""
    text = response.get('text')
    if not isinstance(text, str):
        raise ValueError('Non-string response is a technical failure')
    empty = not text.strip()
    if 'empty_response' not in response and allow_legacy_nonempty and not empty:
        return
    if response.get('empty_response') is not empty:
        raise ValueError('Missing or inconsistent native empty flag')
    if not empty:
        return
    meta = response.get('empty_response_metadata', {})
    ids = meta.get('generated_token_ids')
    if (meta.get('policy') != POLICY or not isinstance(ids, list) or not ids
            or any(type(i) is not int or i < 0 for i in ids)
            or response.get('output_tokens') != len(ids)
            or not isinstance(meta.get('raw_decoded_text'), str)
            or meta.get('empty_kind') not in ('eos_only', 'special_tokens_only', 'whitespace_or_decoded_empty')):
        raise ValueError('Empty response lacks native generation evidence')


class NativeEmptyAdapter:
    def __init__(self, adapter):
        self.adapter = adapter
        # Check the actual processor/template before consuming any GPU turns.
        messages = [dict(role='user', content=[dict(type='text', text='EMPTY_PROBE_BEFORE')]),
                    dict(role='assistant', content=''),
                    dict(role='user', content=[dict(type='text', text='EMPTY_PROBE_AFTER')])]
        rendered = adapter.processor.apply_chat_template(
            adapter._qwen_messages(messages), tokenize=False, add_generation_prompt=True)
        match = re.search(r'<\|im_start\|>assistant[ \t]*\n<\|im_end\|>', rendered)
        if not (match and rendered.index('EMPTY_PROBE_BEFORE') < match.start()
                < rendered.index('EMPTY_PROBE_AFTER')
                and rendered.endswith('<|im_start|>assistant\n')):
            raise ValueError('Actual LLaVA template did not preserve the empty assistant turn')
        self.template_probe = dict(empty_assistant_preserved=True, rendered_probe=rendered)

    def runtime_info(self):
        return dict(base_runtime=self.adapter.runtime_info(), empty_response_policy=POLICY,
                    template_probe=self.template_probe)

    def generate(self, messages, generation):
        model = self.adapter.model
        original = model.generate
        captured = {}

        def observe(*args, **kwargs):
            generated = original(*args, **kwargs)
            start = kwargs['input_ids'].shape[-1]
            captured['ids'] = generated[0, start:].detach().cpu().tolist()
            return generated

        model.generate = observe
        try:
            response = self.adapter.generate(messages, generation).to_dict()
        finally:
            model.generate = original
        ids = captured.get('ids')
        if not ids or len(ids) != response.get('output_tokens'):
            raise ValueError('Native generation token count is missing or inconsistent')
        text = response.get('text')
        if not isinstance(text, str):
            raise ValueError('Non-string model response')
        tokenizer = self.adapter.processor.tokenizer
        eos = model.generation_config.eos_token_id
        eos_ids = [] if eos is None else (list(eos) if isinstance(eos, (list, tuple)) else [eos])
        response['empty_response'] = not text.strip()
        response['generation_termination'] = ('eos_token' if ids[-1] in eos_ids else
                                               'length' if response.get('truncated') else 'unknown')
        if response['empty_response']:
            special = set(tokenizer.all_special_ids)
            kind = ('eos_only' if len(ids) == 1 and ids[0] in eos_ids else
                    'special_tokens_only' if all(i in special for i in ids) else
                    'whitespace_or_decoded_empty')
            response['empty_response_metadata'] = dict(policy=POLICY, generated_token_ids=ids,
                raw_decoded_text=tokenizer.decode(ids, skip_special_tokens=False,
                                                  clean_up_tokenization_spaces=False),
                eos_token_ids=eos_ids, empty_kind=kind)
        validate_response(response)
        return RecordedResponse(response)
