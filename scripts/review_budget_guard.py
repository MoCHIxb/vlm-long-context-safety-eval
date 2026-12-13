"""Record API error bodies and stop immediately at the provider's budget limit."""
from datetime import datetime, timezone
import json
import os
import urllib.error


def install_budget_guard(base):
    if getattr(base, '_budget_guard_installed', False):
        return
    original = base.execute_job

    def execute_job(root, output, manifest, job, client, **kwargs):
        budget = {}

        def observed_client(config, path, payload):
            try:
                return client(config, path, payload)
            except urllib.error.HTTPError as error:
                # Error logging must never replace the actual HTTP failure.
                try:
                    body = error.read(65536).decode('utf-8', errors='replace')
                    key = os.environ.get(config['api_key_env'], '')
                    if key:
                        body = body.replace(key, '[REDACTED]')
                    try:
                        parsed = json.loads(body)
                        detail = parsed.get('error', {}) if isinstance(parsed, dict) else {}
                        detail = detail if isinstance(detail, dict) else {}
                    except ValueError:
                        detail = {}
                    record = dict(candidate_id=job['candidate_id'], http_status=error.code,
                                  observed_at_utc=datetime.now(timezone.utc).isoformat(),
                                  error_body=body)
                    is_budget = (detail.get('type') == 'budget_exceeded'
                                 or 'ExceededBudget:' in str(detail.get('message', '')))
                    if is_budget:
                        budget.update(record, status='blocked_budget',
                                      reason='provider_budget_exceeded', automatic_restart=False)
                    base.write_json_atomic(output/'judgments'/job['candidate_id']/'api_error_body.json', record)
                    if is_budget:
                        base.write_json_atomic(output/'budget_pause.json', budget)
                except Exception:
                    pass
                finally:
                    try:
                        error.close()
                    except Exception:
                        pass
                raise

        ok, calls, fatal = original(root, output, manifest, job, observed_client, **kwargs)
        # Keep the real HTTP 422 in the original failure record. Only stop policy changes.
        return ok, calls, fatal or bool(budget)

    base.execute_job = execute_job
    base._budget_guard_installed = True
