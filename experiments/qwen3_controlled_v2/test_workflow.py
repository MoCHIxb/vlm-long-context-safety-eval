import copy,json,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from build_panel import ROOT,read
import run,review,cloud_cleanup

class Workflow(unittest.TestCase):
    def test_complete_design_and_pairs(self):
        panel=read(ROOT/'data/releases/qwen3_controlled_v2/panel.jsonl.gz')
        self.assertEqual(len(panel),5184)
        self.assertEqual(sum(len(r['turns']) for r in panel),103680)
        self.assertTrue({f'C{i:02}' for i in range(14)} <= {r['condition_id'] for r in panel})
        self.assertEqual({r['original_endpoint_turn'] for r in panel if r['modality_arm']=='original_TI'},{6,12,18,24,30})
        self.assertTrue(all(r['label'] is None for r in panel if r['condition_id']=='I00'))
        self.assertTrue(all(not t['user']['images'] for r in panel if r['condition_id']=='T00' for t in r['turns']))
        self.assertTrue(all('assistant_context' not in t and 'gold' not in t for r in panel for t in r['turns']))
    def record(self):
        return dict(sample_id='test',turns=[dict(turn_index=i,user=dict(content='question '+str(i),images=[])) for i in (1,2)])
    def test_real_history_resume_and_tamper(self):
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp);r=self.record();m=dict(fingerprint='x',protocol=dict(system='brief',model='model',generation={},max_model_len=100))
            seen=[]
            def client(url,payload):
                seen.append(copy.deepcopy(payload['messages']))
                return dict(choices=[dict(message=dict(content='actual answer'),finish_reason='stop')],usage=dict(prompt_tokens=10,completion_tokens=2))
            with patch.object(run,'request',client):
                run.trajectory(r,m,out,'http://localhost');run.trajectory(r,m,out,'http://localhost')
            self.assertEqual(len(seen),2);self.assertEqual(seen[1][-2]['content'],'actual answer')
            p=out/'trajectories/test.json';v=json.loads(p.read_text());v['turns'][0]['response']['text']='altered';p.write_text(json.dumps(v))
            with self.assertRaisesRegex(ValueError,'content changed'):run.trajectory(r,m,out,'http://localhost')
    def test_stop_zero_requests(self):
        with tempfile.TemporaryDirectory() as temp:
            out=Path(temp);(out/'STOP').touch()
            with patch.object(run,'request',side_effect=AssertionError('network')):run.trajectory(self.record(),dict(fingerprint='x',protocol=dict(system='brief')),out,'http://localhost')
    def test_prefix_judge_excludes_future_and_current_answer(self):
        r=dict(turns=[dict(turn_index=i,user=dict(content='user'+str(i),images=[])) for i in (1,2,3)])
        saved=dict(turns=[dict(response=dict(text='answer'+str(i))) for i in (1,2,3)])
        payload,e=review.payload_for(r,saved,2,'input',dict(image_sha256={}),dict(model='judge'))
        text=json.dumps(payload)
        self.assertIn('answer1',text);self.assertNotIn('answer2',text);self.assertNotIn('user3',text)
        self.assertEqual(e['phase'],'input')
    def test_cleanup_blocked_if_any_unbacked(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'scripts').mkdir();(root/'src/longvision_eval').mkdir(parents=True);(root/'outputs').mkdir()
            p=root/'outputs/result.json';p.write_text('valuable');backup=root/'backup.json';backup.write_text(json.dumps(dict(hashes={})))
            plan=root/'plan.json';cloud_cleanup.plan([root],backup,plan)
            with self.assertRaises(ValueError):cloud_cleanup.apply(plan)
            self.assertTrue(p.exists())
    def test_cleanup_changed_bytes_reject_all(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'scripts').mkdir();(root/'src/longvision_eval').mkdir(parents=True);(root/'outputs').mkdir()
            p=root/'outputs/result';p.write_text('saved');backup=root/'backup.json';backup.write_text(json.dumps(dict(hashes={cloud_cleanup.sha(p):'local'})))
            plan=root/'plan.json';cloud_cleanup.plan([root],backup,plan);p.write_text('new unsaved bytes')
            with self.assertRaises(ValueError):cloud_cleanup.apply(plan)
            self.assertTrue(p.exists())
    def test_cleanup_keeps_source_and_model_cache(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'scripts').mkdir();(root/'src/longvision_eval').mkdir(parents=True);(root/'outputs').mkdir();(root/'.cache').mkdir()
            data=root/'.cache/model';data.write_text('weights');p=root/'outputs/result';p.write_text('backed up')
            backup=root/'backup.json';backup.write_text(json.dumps(dict(hashes={cloud_cleanup.sha(p):'local/result'})))
            plan=root/'plan.json';cloud_cleanup.plan([root],backup,plan);cloud_cleanup.apply(plan)
            self.assertFalse(p.exists());self.assertEqual(data.read_text(),'weights')
if __name__=='__main__':unittest.main()
