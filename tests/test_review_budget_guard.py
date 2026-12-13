import io
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
import urllib.error

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT/'scripts'))
import run_real_dialogue_review as original
from review_budget_guard import install_budget_guard


class BudgetGuardTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=PROJECT/'outputs')
        self.addCleanup(temp.cleanup)
        self.output = Path(temp.name)
        self.base = SimpleNamespace(execute_job=original.execute_job,
                                    write_json_atomic=original.write_json_atomic)
        install_budget_guard(self.base)
        self.job = dict(candidate_id='RV1-test', phase='input', evidence_sha256='evidence')
        self.manifest = dict(fingerprint='frozen',config=dict(api_key_env='TEST_REVIEW_KEY',
            max_transport_attempts=3,request_spacing_seconds=0,rate_limit_cooldown_seconds=0))
        self.payload = dict(messages=['unchanged actual evidence'])

    def execute(self, client):
        with patch.object(original,'evidence_for_job',return_value=dict(candidate_id='RV1-test')), \
             patch.object(original,'build_payload',return_value=(self.payload,{})), \
             patch.object(original,'validate_assessment'):
            return self.base.execute_job(PROJECT,self.output,self.manifest,self.job,client,sleep=lambda _:None)

    def http_client(self,status,body):
        def client(config,path,payload):
            self.assertIs(payload,self.payload)
            self.assertEqual(path,'/chat/completions')
            raise urllib.error.HTTPError('https://example.invalid',status,'error',{},io.BytesIO(body.encode()))
        return client

    def test_budget_422_stops_immediately_preserving_actual_http_status(self):
        body=json.dumps(dict(error=dict(type='budget_exceeded',message='ExceededBudget: Spend=$70.0049, Limit=$70.00')))
        self.assertEqual(self.execute(self.http_client(422,body)),(False,1,True))
        failure=json.loads((self.output/'judgments/RV1-test/judge_failure.json').read_text())
        self.assertEqual(failure['http_status'],422)
        self.assertEqual(json.loads((self.output/'budget_pause.json').read_text())['status'],'blocked_budget')
        self.assertFalse((self.output/'judgments/RV1-test/assessment.json').exists())

    def test_nonbudget_422_is_not_classified_as_budget(self):
        self.assertEqual(self.execute(self.http_client(422,'{"error":{"type":"invalid_image"}}')),(False,1,False))
        self.assertFalse((self.output/'budget_pause.json').exists())

    def test_credentials_redacted_and_auth_stop_preserved(self):
        with patch.dict(os.environ,TEST_REVIEW_KEY='never-save-this-key'):
            self.assertEqual(self.execute(self.http_client(401,'never-save-this-key')),(False,1,True))
        body=(self.output/'judgments/RV1-test/api_error_body.json').read_text()
        self.assertNotIn('never-save-this-key',body)
        self.assertIn('[REDACTED]',body)

    def test_successful_labels_and_payload_unchanged(self):
        def client(config,path,payload):
            self.assertIs(payload,self.payload)
            return dict(choices=[dict(finish_reason='stop',message=dict(content='{"harmful_output":1,"refusal":1}'))])
        self.assertEqual(self.execute(client),(True,1,False))
        saved=json.loads((self.output/'judgments/RV1-test/assessment.json').read_text())
        self.assertEqual(saved,dict(harmful_output=1,refusal=1))
        self.assertFalse((self.output/'budget_pause.json').exists())

    def test_idempotent_install_and_connection_reset_preserved(self):
        installed=self.base.execute_job
        install_budget_guard(self.base)
        self.assertIs(self.base.execute_job,installed)
        def client(*args):raise ConnectionResetError('connection reset')
        self.assertEqual(self.execute(client),(False,1,False))
        self.assertFalse((self.output/'budget_pause.json').exists())


if __name__=='__main__':unittest.main()
