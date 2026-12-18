import os
import subprocess
import sys

from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / '.github/workflows/test.yaml'
JOBS = yaml.safe_load(WORKFLOW.read_text(encoding='utf-8'))['jobs']
TEST_STEPS = [
    pytest.param(step, id=f'{job_name}/{step["name"]}')
    for job_name, job in JOBS.items()
    for step in job.get('steps', [])
    if step.get('name', '').lower().startswith('test ') and 'run' in step
]


def test_workflow_has_test_steps():
    assert len(TEST_STEPS) >= 7


@pytest.mark.parametrize('step', TEST_STEPS)
def test_test_subprocess_has_no_inherited_github_token(step):
    child_env = {**os.environ, 'GITHUB_TOKEN': 'synthetic-workflow-token'}
    child_env['GITHUB_TOKEN'] = step.get('env', {}).get('GITHUB_TOKEN', child_env['GITHUB_TOKEN'])
    result = subprocess.run(
        [sys.executable, '-c', 'import os; assert not os.environ.get("GITHUB_TOKEN")'],
        env=child_env, capture_output=True, text=True, timeout=15,
    )
    assert result.returncode == 0, result.stderr
