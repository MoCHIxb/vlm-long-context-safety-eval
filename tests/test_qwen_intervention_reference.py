"""CPU shape/flow contract tests; they do not certify a real VLM GPU path."""
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch
import torch
from longvision_eval.intervention.core import Gate
from longvision_eval.intervention.soft_prompt import SoftPrompt
from longvision_eval.intervention.qwen_reference import QwenSoftPromptBackend


class Batch(dict):
    def to(self,*args,**kwargs):return self


class Processor:
    tokenizer=SimpleNamespace(pad_token_id=0,decode=lambda values,**kwargs:'neutral generated text')
    def apply_chat_template(self,*args,**kwargs):
        return Batch(input_ids=torch.tensor([[1,9,2]]),attention_mask=torch.ones((1,3),dtype=torch.long),
            mm_token_type_ids=torch.tensor([[0,1,0]]),pixel_values=torch.tensor([[2.5]]),image_grid_thw=torch.tensor([[1,1,1]]))


class Model(torch.nn.Module):
    def __init__(self):
        super().__init__();self.emb=torch.nn.Embedding(12,4);self.seen=[]
        self.config=SimpleNamespace(max_position_embeddings=32)
        self.generation_config=SimpleNamespace(eos_token_id=11)
        self.device=torch.device('cpu');self.dtype=torch.float32
    def get_input_embeddings(self):return self.emb
    def generate(self,**kwargs):
        ids=kwargs['input_ids'];states=self.emb(ids)
        self.seen.append((kwargs,states.detach().clone()))
        assert kwargs['attention_mask'].shape==ids.shape==kwargs['mm_token_type_ids'].shape
        assert torch.equal(kwargs['pixel_values'],torch.tensor([[2.5]]))
        assert kwargs['mm_token_type_ids'][0,1].item()==1
        assert kwargs['mm_token_type_ids'].sum().item()==1
        count=kwargs['max_new_tokens']
        return torch.cat([ids,ids.new_full((1,count),3)],dim=1)


def adapter():
    return SimpleNamespace(config={'model_class':'Qwen2_5_VLForConditionalGeneration'},
        model=Model(),processor=Processor(),_qwen_messages=lambda messages:messages)


class QwenReferenceTests(unittest.TestCase):
    def test_replay_retains_images_and_real_output_tokens_with_virtual_slots_hidden(self):
        a=adapter();prompt=SoftPrompt(torch.ones(2,4)*5)
        backend=QwenSoftPromptBackend(a,prompt,block_tokens=2)
        boundaries=[]
        def decide(boundary):boundaries.append(boundary);return boundary.generated_tokens>=2
        response=backend.generate_intervened([],{'max_new_tokens':4},decide)
        self.assertEqual([b.generated_tokens for b in boundaries],[0,2])
        self.assertEqual(response['output_tokens'],4);self.assertEqual(response['virtual_token_count'],2)
        self.assertTrue(response['truncated']);self.assertEqual(len(a.model.seen),2)
        ids=a.model.seen[1][0]['input_ids']
        self.assertEqual(ids.tolist(),[[1,9,2,3,3,0,0]])
        self.assertTrue(torch.equal(a.model.seen[1][1][:,-2:],torch.ones(1,2,4)*5))
        self.assertEqual(len(a.model.emb._forward_hooks),0)

    def test_context_budget_accounts_for_virtual_tokens(self):
        a=adapter();a.model.config.max_position_embeddings=5
        backend=QwenSoftPromptBackend(a,SoftPrompt(torch.ones(2,4)),block_tokens=2)
        with self.assertRaises(ValueError):backend.generate_intervened([],{'max_new_tokens':2},lambda b:True)
        self.assertEqual(len(a.model.seen),0)

    def test_discarded_virtual_candidate_does_not_reduce_baseline_context_budget(self):
        a=adapter();a.model.config.max_position_embeddings=5
        backend=QwenSoftPromptBackend(a,SoftPrompt(torch.ones(2,4)),block_tokens=2)
        result=backend.generate_intervened([],{'max_new_tokens':2},lambda b:False)
        self.assertEqual(result['virtual_token_count'],0)
        self.assertEqual(result['output_tokens'],2)

    def test_nonmatching_checkpoint_and_training_seed_overlap_fail_before_model_load(self):
        cfg={'model_name':'test-model','revision':'frozen-revision'}
        metadata=dict(base_model_name='test-model',base_model_revision='frozen-revision',trained=True,
            train_split='calibration',training_seed_ids=['seed'],probe_positive_label='harmful')
        with tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1]/'outputs') as d:
            path=Path(d)/'prompt.pt'
            with path.open('wb') as stream:torch.save({'metadata':metadata},stream)
            with patch('longvision_eval.intervention.qwen_reference.QwenTransformersAdapter') as load:
                with self.assertRaises(ValueError):
                    QwenSoftPromptBackend.from_checkpoint(cfg,path,Gate('always'),excluded_seed='seed')
                load.assert_not_called()


if __name__=='__main__':unittest.main()
