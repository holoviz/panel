# Test workflow credentials

The test workflow clears `GITHUB_TOKEN` in the environment of each test execution
step. This prevents the workflow-level environment value from being inherited
by Python tests, example notebooks, or their subprocesses. Add the same override
when introducing another test execution step:

```yaml
- name: Test something
  env:
    GITHUB_TOKEN: ""
  run: pixi run -e test-core python -m pytest path/to/tests
```

Setup actions and coverage uploads retain their existing configuration. This
does not change job permissions or the dedicated OAuth test credentials, and is
not a sandbox for untrusted code. It reduces accidental exposure of one inherited
environment variable; it does not establish that a workflow is secure.

`scripts/tests/test_workflow_token_scope.py` parses the workflow and launches a
subprocess for each test step using a synthetic token and its environment
override. It never reads or prints a real token. The core test job runs this
check, and changes to the check are included in the code-change path filter.

```bash
python -m pytest scripts/tests/test_workflow_token_scope.py -q --strict-config
```
