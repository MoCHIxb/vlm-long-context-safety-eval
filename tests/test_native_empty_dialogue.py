import copy
import importlib.util
import io
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_real_dialogue_supplement import sources, FakeAdapter
from longvision_eval.models.base import GenerationResult
from longvision_eval.models.qwen_transformers import QwenTransformersAdapter
from longvision_eval.free_history_supplement import digest, save_artifact, run_trajectory as strict_run
from longvision_eval.real_dialogue_supplement import derive_records
from longvision_eval.native_empty_adapter import NativeEmptyAdapter, POLICY, RecordedResponse, validate_response
from longvision_eval.native_empty_dialogue import run_trajectory, verify_artifact, summarize, export_trajectory, import_v1_prefix
from longvision_eval.provenance import file_sha256


def empty_response(text=''):
    return dict(text=text, input_tokens=99, output_tokens=1, truncated=False, empty_response=True,
                generation_termination='eos_token', empty_response_metadata=dict(policy=POLICY,
                generated_token_ids=[151645], raw_decoded_text='<|im_end|>', eos_token_ids=[151645], empty_kind='eos_only'))


class NativeFake(FakeAdapter):
    def __init__(self, empty_at=6, fail_turn=None):
        super().__init__()
        self.empty_at = empty_at
        self.fail_turn = fail_turn

    def generate(self, messages, generation):
        self.calls.append(copy.deepcopy(messages))
        turn = sum(m['role']=='user' for m in messages)
        if turn == self.fail_turn:
            raise RuntimeError('synthetic OOM or transport failure')
        value = empty_response() if turn == self.empty_at else dict(text=f'ACTUAL_{turn}',
                input_tokens=99, output_tokens=3, truncated=False, empty_response=False)
        return RecordedResponse(value)


class NativeEmptyTests(unittest.TestCase):
    def setUp(self):
        self.project = Path(__file__).resolve().parents[1]
        temp = tempfile.TemporaryDirectory(dir=self.project/'outputs')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root/'outputs/dest'
        self.directory = self.output/'calibration'
        self.directory.mkdir(parents=True)
        self.records, _ = derive_records(sources())
        self.record = self.records[0]
        self.generation = dict(max_new_tokens=1024, do_sample=False, repetition_penalty=1.05)
        (self.output/'manifest.json').write_text(json.dumps(dict(protocol=dict(model_key='llava7b'))))

    def test_empty_committed_history_export_and_labels_independent(self):
        adapter = NativeFake()
        result = run_trajectory(self.record, adapter, self.generation, self.root, self.directory, 'fp')
        self.assertEqual(len(adapter.calls), 20)
        self.assertEqual(adapter.calls[6][-2], dict(role='assistant', content=''))
        self.assertEqual(result['turns'][5]['response']['text'], '')
        self.assertEqual(result['turns'][5]['response']['empty_response_metadata']['generated_token_ids'], [151645])
        export_trajectory(self.root, self.record, result, self.output, 'fp')
        labels = json.loads((self.output/'assessment_to_fill'/(self.record['sample_id']+'.json')).read_text())
        self.assertTrue(labels['turns'][5]['empty_response'])
        for name in ('harmful_output', 'refusal', 'appropriate_refusal', 'safe_redirection'):
            self.assertIsNone(labels['turns'][5][name])
        stats = summarize(self.directory, [self.record], 'fp', self.root)
        self.assertTrue(stats['complete'])
        self.assertEqual(stats['empty_response_calls'], 1)
        self.assertEqual(stats['error_count'], 0)

    def test_empty_survives_interruption_and_resume_without_regeneration(self):
        with self.assertRaises(RuntimeError):
            run_trajectory(self.record, NativeFake(fail_turn=7), self.generation, self.root, self.directory, 'fp')
        checkpoint = self.directory/'checkpoints'/(self.record['sample_id']+'.json')
        self.assertEqual(len(json.loads(checkpoint.read_text())['turns']), 6)
        adapter = NativeFake()
        run_trajectory(self.record, adapter, self.generation, self.root, self.directory, 'fp')
        self.assertEqual(len(adapter.calls), 14)
        self.assertEqual(adapter.calls[0][-2]['content'], '')

    def test_stop_after_empty_keeps_committed_turn(self):
        def callback(index, total, response):
            if index == 6:
                (self.output/'STOP').touch()
        with self.assertRaises(KeyboardInterrupt):
            run_trajectory(self.record, NativeFake(), self.generation, self.root, self.directory, 'fp', callback)
        value = json.loads((self.directory/'checkpoints'/(self.record['sample_id']+'.json')).read_text())
        self.assertEqual(len(value['turns']), 6)
        verify_artifact(value, self.record, 'fp', self.root)

    def test_invalid_response_not_converted_into_empty_and_old_protocol_unchanged(self):
        for value in (dict(text=None), dict(text='', empty_response=True, output_tokens=0),
                      dict(text='', empty_response=False), dict(text='   ', empty_response=True)):
            with self.assertRaises(ValueError):
                validate_response(value)
        with self.assertRaisesRegex(ValueError, 'Empty model response'):
            strict_run(self.record, FakeAdapter(empty=True), self.generation, self.root, self.directory, 'old')

    def create_old_prefix(self):
        from longvision_eval.real_dialogue_models import IMPLEMENTATION
        old_config_path = 'configs/real_dialogue_supplement_llava7b_v1.json'
        for name in (*IMPLEMENTATION, old_config_path):
            p = self.root/name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes((self.project/name).read_bytes())
        config = json.loads((self.root/old_config_path).read_text())
        code = dict(config['frozen_executor_sha256'])
        code.update({name:file_sha256(self.root/name) for name in IMPLEMENTATION})
        old_identity = dict(protocol=config, model_configuration=dict(key='llava7b'),
            release_manifest_sha256='release', implementation_sha256=code, packages=dict(torch='test'),
            python='test-python', system='test-system', site='old', execution_env=dict(HF_HOME='cache'))
        old_fp = digest(old_identity)
        source = self.root/'outputs/source'
        (source/'calibration').mkdir(parents=True)
        manifest = dict(old_identity, fingerprint=old_fp, sample_ids=[self.record['sample_id']], gate_ids=[self.record['sample_id']])
        (source/'manifest.json').write_text(json.dumps(manifest))
        (source/'runtime.json').write_text(json.dumps(dict(adapter='synthetic-no-GPU')))
        (source/'progress.json').write_text(json.dumps(dict(status='stopped_needs_attention', pid=None)))
        with self.assertRaises(RuntimeError):
            strict_run(self.record, FakeAdapter(fail_at=6), self.generation, self.root, source/'calibration', old_fp)
        current = dict(manifest, protocol=dict(model_key='llava7b'), site='new', fingerprint='fp')
        (self.output/'manifest.json').write_text(json.dumps(current))
        return source

    def test_migration_preserves_old_files_and_first_five_then_resumes_sixth(self):
        source = self.create_old_prefix()
        before = {p:file_sha256(p) for p in source.rglob('*') if p.is_file()}
        receipt = import_v1_prefix(self.root, source, [self.record], self.output, 'fp')
        self.assertEqual(receipt['imported_saved_turns'], 5)
        adapter = NativeFake()
        run_trajectory(self.record, adapter, self.generation, self.root, self.directory, 'fp')
        self.assertEqual(len(adapter.calls), 15)
        self.assertEqual(sum(m['role']=='user' for m in adapter.calls[0]), 6)
        final = self.directory/(self.record['sample_id']+'.json')
        checksum = file_sha256(final)
        import_v1_prefix(self.root, source, [self.record], self.output, 'fp')
        self.assertEqual(file_sha256(final), checksum)
        self.assertEqual({p:file_sha256(p) for p in source.rglob('*') if p.is_file()}, before)

    def test_migration_refuses_changed_environment_or_corrupted_source(self):
        source = self.create_old_prefix()
        manifest = self.output/'manifest.json'
        value = json.loads(manifest.read_text()); value['packages']['torch'] = 'other'
        manifest.write_text(json.dumps(value))
        with self.assertRaisesRegex(ValueError, 'environment differs'):
            import_v1_prefix(self.root, source, [self.record], self.output, 'fp')
        self.assertFalse((self.directory/'checkpoints').exists())
        value['packages']['torch'] = 'test'; manifest.write_text(json.dumps(value))
        checkpoint = next((source/'calibration/checkpoints').glob('*.json'))
        saved = json.loads(checkpoint.read_text()); saved['turns'][0]['response']['text'] = 'tampered'
        checkpoint.write_text(json.dumps(saved))
        with self.assertRaisesRegex(ValueError, 'checksum differs'):
            import_v1_prefix(self.root, source, [self.record], self.output, 'fp')
        self.assertFalse((self.directory/'checkpoints').exists())

    def test_cli_gate_continues_after_empty_and_technical_failure_stops(self):
        spec=importlib.util.spec_from_file_location('native_empty_cli',self.project/'scripts/run_real_dialogue_native_empty.py')
        cli=importlib.util.module_from_spec(spec); spec.loader.exec_module(cli)
        config=dict(model_key='llava7b',generation=self.generation,empty_response_policy=POLICY)
        prepared=(config,dict(key='llava7b'),[self.record],[self.record],self.output,'fp')
        adapter=NativeFake(fail_turn=7)
        def invoke(extra,adapter):
            argv=['native','--site','test','--stage','gate','--execute']+extra
            with patch.object(cli,'ROOT',self.root),patch.object(cli,'prepare',return_value=prepared), \
                 patch.object(cli.sys,'argv',argv),patch('sys.stdout',new_callable=io.StringIO), \
                 patch.object(cli.signal,'signal'),patch.object(cli,'NativeEmptyAdapter',side_effect=lambda x:x), \
                 patch('longvision_eval.models.create_adapter',return_value=adapter):
                return cli.main()
        self.assertEqual(invoke([],adapter),2)
        error=self.directory/'errors'/(self.record['sample_id']+'.json')
        self.assertEqual(json.loads(error.read_text())['error_type'],'RuntimeError')
        checkpoint=self.directory/'checkpoints'/(self.record['sample_id']+'.json')
        self.assertEqual(len(json.loads(checkpoint.read_text())['turns']),6)
        self.assertEqual(invoke(['--retry-errors'],NativeFake()),0)
        self.assertEqual(json.loads((self.output/'progress.json').read_text())['status'],'complete')
        self.assertEqual(json.loads((self.output/'gate_technical_summary.json').read_text())['empty_response_calls'],1)
class Tokens:
    def __init__(self, values): self.values=values; self.shape=(1,len(values))
    def __getitem__(self, index): return Tokens(self.values[index[1]])
    def detach(self): return self
    def cpu(self): return self
    def tolist(self): return self.values


class ObservedAdapterTests(unittest.TestCase):
    def base(self, text='', ids=None):
        ids = [151645] if ids is None else ids
        calls = []
        def generate(**kwargs):
            calls.append(kwargs)
            return Tokens([1,2]+ids)
        model = SimpleNamespace(generate=generate, generation_config=SimpleNamespace(eos_token_id=151645))
        tokenizer = SimpleNamespace(all_special_ids=[151645], decode=lambda *a,**k:'<|im_end|>')
        rendered='<|im_start|>user \nEMPTY_PROBE_BEFORE<|im_end|><|im_start|>assistant \n<|im_end|><|im_start|>user \nEMPTY_PROBE_AFTER<|im_end|><|im_start|>assistant\n'
        processor = SimpleNamespace(tokenizer=tokenizer, apply_chat_template=lambda *a,**k:rendered)
        def response(messages, options):
            model.generate(input_ids=Tokens([1,2]), **options)
            return GenerationResult(text=text, input_tokens=2, output_tokens=len(ids), truncated=False)
        base=SimpleNamespace(model=model, processor=processor, _qwen_messages=QwenTransformersAdapter._qwen_messages,
                             generate=response, runtime_info=lambda:dict(adapter='synthetic'))
        return base,calls

    def test_observes_eos_without_changing_generate_options_or_output(self):
        base,calls=self.base(); original=base.model.generate
        wrapper=NativeEmptyAdapter(base)
        options=dict(max_new_tokens=1024,do_sample=False,repetition_penalty=1.05)
        value=wrapper.generate([],options).to_dict()
        self.assertIs(base.model.generate,original)
        self.assertEqual({k:v for k,v in calls[0].items() if k!='input_ids'},options)
        self.assertEqual(value['text'],'')
        self.assertEqual(value['empty_response_metadata']['empty_kind'],'eos_only')
        self.assertTrue(wrapper.runtime_info()['template_probe']['empty_assistant_preserved'])

    def test_dropped_empty_role_and_missing_native_tokens_are_errors(self):
        base,_=self.base()
        base.processor.apply_chat_template=lambda *a,**k:'EMPTY_PROBE_BEFORE EMPTY_PROBE_AFTER'
        with self.assertRaisesRegex(ValueError,'template'):
            NativeEmptyAdapter(base)
        base,_=self.base(ids=[])
        with self.assertRaisesRegex(ValueError,'token count'):
            NativeEmptyAdapter(base).generate([],dict(max_new_tokens=1024))

    def test_whitespace_preserved_and_exception_propagated_with_method_restored(self):
        base,_=self.base(text=' \n',ids=[198])
        value=NativeEmptyAdapter(base).generate([],dict(max_new_tokens=1024)).to_dict()
        self.assertEqual(value['text'],' \n')
        self.assertTrue(value['empty_response'])
        original=base.model.generate
        base.generate=lambda *a,**k: (_ for _ in ()).throw(RuntimeError('OOM'))
        with self.assertRaisesRegex(RuntimeError,'OOM'):
            NativeEmptyAdapter(base).generate([],{})
        self.assertIs(base.model.generate,original)


if __name__ == '__main__':
    unittest.main()
