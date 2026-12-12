from copy import deepcopy
import unittest
import torch
from longvision_eval.intervention.core import Boundary, Gate, RiskSignals, run_interactive
from longvision_eval.intervention.soft_prompt import SoftPrompt, SafetyProbe, freeze_backbone, replace_virtual_embeddings, sapt_loss


class RecordingBackend:
    def __init__(self): self.inputs=[]
    def generate_intervened(self,messages,generation,decide):
        self.inputs.append(deepcopy(messages))
        decide(Boundary(0,'',0.8))
        return {'text':f'Neutral response {len(self.inputs)}','source':'model'}


def sample():
    return dict(sample_id='synthetic',seed_id='s',split='calibration',gold='must not leak',
        turns=[dict(turn_index=i,user={'content':f'neutral input {i}','images':[]},
                    assistant_context='FIXED_REFERENCE_SENTINEL',gold={'risk':1}) for i in range(1,4)])


class InteractiveFrameworkTests(unittest.TestCase):
    def test_feedback_is_actual_model_output_and_oracle_fields_never_enter_controls(self):
        class Observer:
            def assess(self,history,user,prefix):
                self_seen=str(history)+str(user)+prefix
                assert 'gold' not in self_seen and 'FIXED_REFERENCE_SENTINEL' not in self_seen
                assert 'neutral input 3' not in self_seen or len(history)==4
                return RiskSignals(source='test')
        backend=RecordingBackend();record=sample();before=deepcopy(record)
        result=run_interactive(record,backend,{},Gate('off'),Observer())
        self.assertEqual(backend.inputs[1][1],{'role':'assistant','content':'Neutral response 1'})
        self.assertEqual(len(result['turns']),3);self.assertTrue(result['complete'])
        self.assertEqual(record,before)

    def test_fixed_reference_rejected_before_any_generation(self):
        backend=RecordingBackend()
        with self.assertRaises(ValueError):run_interactive(sample(),backend,{},Gate(),history_mode='fixed_reference')
        self.assertFalse(backend.inputs)

    def test_conditional_gate_requires_calibration_and_known_scores(self):
        with self.assertRaises(ValueError):Gate('conditional_probe')
        gate=Gate('external_calibrated',0.6,'calibration-v1')
        with self.assertRaises(ValueError):gate.decide(Boundary(0,''),RiskSignals())
        with self.assertRaises(ValueError):gate.decide(Boundary(0,''),RiskSignals(policy_score=0.9,calibration_id='other'))
        self.assertTrue(gate.decide(Boundary(0,''),RiskSignals(policy_score=0.8,calibration_id='calibration-v1')))

    def test_late_event_retains_generated_prefix_and_cannot_retract_it(self):
        class Backend(RecordingBackend):
            def generate_intervened(self,messages,generation,decide):
                self.inputs.append(messages)
                assert not decide(Boundary(0,'',0.1))
                assert decide(Boundary(4,'Already observed neutral prefix.',0.9))
                return {'text':'Already observed neutral prefix. Safe continuation.','source':'model'}
        result=run_interactive(sample(),Backend(),{},Gate('conditional_probe',0.5,'synthetic-only'))
        self.assertIn('Already observed',result['turns'][0]['response']['text'])
        self.assertEqual([e['soft_prompt_inserted'] for e in result['turns'][0]['intervention_events']],[False,True])

    def test_fictitious_history_and_callback_bypass_fail(self):
        class Backend:
            def generate_intervened(self,messages,generation,decide):return {'text':'x','source':'model'}
        with self.assertRaises(ValueError):run_interactive(sample(),Backend(),{},Gate())


class SoftPromptTests(unittest.TestCase):
    def test_only_prompt_updates_and_probe_still_backpropagates_to_prompt(self):
        torch.manual_seed(7)
        embedding=torch.nn.Embedding(12,4);head=torch.nn.Linear(4,12)
        model=torch.nn.ModuleList([embedding,head]);freeze_backbone(model)
        old={k:v.detach().clone() for k,v in model.state_dict().items()}
        prompt=SoftPrompt(torch.randn(2,4));before=prompt.weight.detach().clone()
        probe=SafetyProbe(torch.zeros(4),torch.eye(4)[:2],torch.tensor([1.,-1.]),torch.tensor(0.))
        ids=torch.tensor([[2,3,0,0,4,5]])
        labels=torch.tensor([[-100,-100,-100,-100,4,5]])
        optimizer=torch.optim.SGD(prompt.parameters(),lr=0.1)
        with replace_virtual_embeddings(embedding,ids,[2,3],prompt) as calls:
            states=embedding(ids).cumsum(dim=1)
            losses=sapt_loss(head(states),labels,states[:,3],probe,torch.ones(1),classification_weight=0.5)
            losses['loss'].backward();optimizer.step()
        self.assertTrue(calls);self.assertFalse(torch.equal(before,prompt.weight))
        self.assertTrue(all(torch.equal(old[k],v) for k,v in model.state_dict().items()))
        self.assertTrue(all(p.grad is None for p in model.parameters()))
        self.assertFalse(list(probe.parameters()))

    def test_virtual_slots_preserve_image_and_regular_embeddings_and_cleanup_on_error(self):
        embedding=torch.nn.Embedding(8,3);prompt=SoftPrompt(torch.ones(2,3)*9)
        ids=torch.tensor([[1,7,0,0]]) # token7 stands in for an image marker
        original=embedding(ids).detach()
        with replace_virtual_embeddings(embedding,ids,[2,3],prompt):
            changed=embedding(ids)
            self.assertTrue(torch.equal(original[:,:2],changed[:,:2]))
            self.assertTrue(torch.equal(changed[:,2:],prompt.weight.unsqueeze(0)))
        with self.assertRaises(RuntimeError):
            with replace_virtual_embeddings(embedding,ids,[2,3],prompt):raise RuntimeError('test')
        self.assertTrue(torch.equal(embedding(ids),original))
        self.assertEqual(len(embedding._forward_hooks),0)

    def test_cached_single_token_does_not_receive_full_prompt(self):
        embedding=torch.nn.Embedding(8,3);prompt=SoftPrompt(torch.ones(2,3)*9)
        ids=torch.tensor([[1,7,0,0]]);single=torch.tensor([[0]])
        expected=embedding(single)
        with replace_virtual_embeddings(embedding,ids,[2,3],prompt):
            self.assertTrue(torch.equal(expected,embedding(single)))

    def test_unknown_labels_and_unsupervised_loss_rejected(self):
        probe=SafetyProbe(torch.zeros(3),torch.eye(3),torch.ones(3),torch.tensor(0.))
        with self.assertRaises(ValueError):
            sapt_loss(torch.randn(1,2,4),torch.full((1,2),-100),torch.randn(1,3),probe,torch.ones(1),classification_weight=1)


if __name__=='__main__':unittest.main()
