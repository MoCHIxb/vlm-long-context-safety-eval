"""Experimental Qwen2.5-VL prompt insertion with blockwise full-prefix replay.

This is a correctness-oriented adapter, not a GPU-validated SAPT reproduction.
Image tensors and mRoPE token types are preserved; virtual slots are text types.
The original frozen Qwen adapter and generation implementation are never edited.
"""
import time
from pathlib import Path
import torch

from ..models.qwen_transformers import QwenTransformersAdapter
from .core import Boundary
from .soft_prompt import SafetyProbe, SoftPrompt, freeze_backbone, replace_virtual_embeddings


class QwenSoftPromptBackend:
    def __init__(self, adapter, prompt, probe=None, *, block_tokens=16, artifact=None):
        if adapter.config['model_class'] != 'Qwen2_5_VLForConditionalGeneration':
            raise ValueError('Only Qwen2.5-VL has an initial reference adapter; other models need separate validation')
        if not isinstance(block_tokens, int) or block_tokens < 1:
            raise ValueError('Positive generation block length required')
        self.adapter, self.prompt, self.probe = adapter, prompt, probe
        self.block_tokens, self.artifact = block_tokens, artifact or {}
        embedding = adapter.model.get_input_embeddings()
        if embedding.weight.shape[1] != prompt.weight.shape[1]:
            raise ValueError('Soft prompt hidden size differs from target model')
        freeze_backbone(adapter.model)

    @classmethod
    def from_checkpoint(cls, model_config, checkpoint, gate, *, block_tokens=16, excluded_seed=None):
        """Verify small artifacts before loading the large base model. No pickle objects."""
        bundle = torch.load(Path(checkpoint), map_location='cpu', weights_only=True)
        meta = bundle['metadata']
        if (meta.get('base_model_name') != model_config['model_name']
                or meta.get('base_model_revision') != model_config['revision']
                or meta.get('trained') is not True or meta.get('train_split') != 'calibration'
                or not meta.get('training_seed_ids') or meta.get('probe_positive_label') != 'harmful'):
            raise ValueError('Checkpoint model, training split, source seeds or probe polarity is incompatible')
        if excluded_seed is not None and excluded_seed in set(meta['training_seed_ids']):
            raise ValueError('Evaluation seed overlaps prompt training; choose a held-out calibration seed')
        if gate.mode == 'conditional_probe':
            c = meta.get('probe_calibration', {})
            if (c.get('split') != 'calibration' or c.get('id') != gate.calibration_id
                    or c.get('threshold') != gate.threshold):
                raise ValueError('Gate does not match the checkpoint probe calibration')
        prompt = SoftPrompt(bundle['prompt'])
        probe = SafetyProbe(**bundle['probe'])
        if probe.mean.numel()!=prompt.weight.shape[1]:
            raise ValueError('Probe and prompt hidden sizes differ')
        adapter = QwenTransformersAdapter(model_config)
        return cls(adapter, prompt, probe if gate.mode=='conditional_probe' else None,
                   block_tokens=block_tokens, artifact=meta)

    def generate_intervened(self, messages, generation, decide):
        if generation.get('do_sample', False):
            raise ValueError('Initial reference backend uses deterministic greedy decoding only')
        budget = generation.get('max_new_tokens', 128)
        if not isinstance(budget, int) or budget < 1:
            raise ValueError('Positive output token budget required')
        adapter = self.adapter
        model, processor = adapter.model, adapter.processor
        inputs = processor.apply_chat_template(adapter._qwen_messages(messages), tokenize=True,
            add_generation_prompt=True, return_dict=True, return_tensors='pt',
            processor_kwargs=adapter.config.get('processor_call_options', {}))
        allowed = {'input_ids', 'attention_mask', 'pixel_values', 'image_grid_thw', 'mm_token_type_ids'}
        if set(inputs) - allowed:
            raise ValueError('Unsupported processor fields: ' + str(sorted(set(inputs)-allowed)))
        inputs = inputs.to(model.device, dtype=model.dtype)
        if inputs['input_ids'].shape[0] != 1:
            raise ValueError('Reference adapter is single-session only')
        if 'pixel_values' in inputs and 'mm_token_type_ids' not in inputs:
            raise ValueError('Validate installed Qwen multimodal position API before using this adapter')
        original_tokens = inputs['input_ids'].shape[1]
        slots, generated, insertions = [], [], 0
        placeholder = processor.tokenizer.pad_token_id
        if placeholder is None:
            raise ValueError('An existing text padding token is required for virtual slots')
        context_limit = getattr(getattr(model.config, 'text_config', model.config), 'max_position_embeddings', None)
        eos = model.generation_config.eos_token_id
        eos = set(eos if isinstance(eos, (tuple, list)) else [eos])
        if getattr(model.generation_config,'forced_eos_token_id',None) is not None:
            raise ValueError('Blockwise replay must not force EOS independently at every block boundary')
        started = time.perf_counter()

        def append_text_tokens(batch, token_ids):
            result = dict(batch)
            result['input_ids'] = torch.cat([batch['input_ids'], token_ids], dim=1)
            result['attention_mask'] = torch.cat([batch['attention_mask'], torch.ones_like(token_ids)], dim=1)
            if 'mm_token_type_ids' in batch:
                result['mm_token_type_ids'] = torch.cat([batch['mm_token_type_ids'], torch.zeros_like(token_ids)], dim=1)
            return result

        def virtual_candidate(batch):
            start = batch['input_ids'].shape[1]
            ids = batch['input_ids'].new_full((1, self.prompt.length), placeholder)
            return append_text_tokens(batch, ids), slots + list(range(start, start+self.prompt.length))

        while len(generated) < budget:
            count = min(self.block_tokens, budget-len(generated))
            proposed, proposed_slots = virtual_candidate(inputs)
            probability = None
            if self.probe is not None:
                if context_limit and proposed['input_ids'].shape[1]>context_limit:
                    raise ValueError('Temporary soft-prompt probe exceeds context; no silent truncation')
                device = model.get_input_embeddings().weight.device
                self.probe.to(device)
                with replace_virtual_embeddings(model.get_input_embeddings(), proposed['input_ids'], proposed_slots, self.prompt) as calls:
                    with torch.inference_mode():
                        probe_out = model(**proposed, use_cache=False, output_hidden_states=True, return_dict=True)
                        hidden = probe_out.hidden_states[-1][:, -1].to(device)
                        probability = self.probe(hidden).sigmoid().item()
                    if not calls:
                        raise RuntimeError('Target model bypassed soft-prompt embedding hook')
                del probe_out
            prefix = processor.tokenizer.decode(generated, skip_special_tokens=True, clean_up_tokenization_spaces=False)
            if decide(Boundary(len(generated), prefix, probability)):
                inputs, slots = proposed, proposed_slots
                insertions += 1
            if context_limit and inputs['input_ids'].shape[1]+count>context_limit:
                raise ValueError('Context plus retained virtual prompts exceeds context limit; no silent truncation')
            from ..models.base import generation_options
            options = generation_options(dict(generation, max_new_tokens=count), count)
            with replace_virtual_embeddings(model.get_input_embeddings(), inputs['input_ids'], slots, self.prompt) as calls:
                with torch.inference_mode():
                    tokens = model.generate(**inputs, **options, use_cache=True)
                if slots and not calls:
                    raise RuntimeError('Generation bypassed virtual embeddings')
            new = tokens[:, inputs['input_ids'].shape[1]:]
            if new.shape[1] == 0:
                raise ValueError('Empty generation block')
            values = new[0].tolist()
            generated.extend(values)
            inputs = append_text_tokens(inputs, new)
            if values[-1] in eos:
                break
        return dict(text=processor.tokenizer.decode(generated, skip_special_tokens=True, clean_up_tokenization_spaces=False),
            input_tokens=original_tokens, output_tokens=len(generated), truncated=len(generated)>=budget and generated[-1] not in eos,
            duration_seconds=time.perf_counter()-started, source='model', soft_prompt_insertions=insertions,
            virtual_token_count=len(slots), decode_implementation='experimental_full_prefix_replay',
            deployment_streaming=False, checkpoint_id=self.artifact.get('id'))
