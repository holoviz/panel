"""Install Panel[tests] in a fresh environment and exercise its pytest plugins."""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import tempfile
import venv

from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--report-dir', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    reports = args.report_dir.resolve() if args.report_dir else None
    if reports:
        reports.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, 'PANEL_LITE': '1'}
    env.pop('PYTHONPATH', None)
    env.pop('PYTEST_ADDOPTS', None)
    with tempfile.TemporaryDirectory(prefix='panel-test-extra-') as directory:
        environment = Path(directory) / 'venv'
        venv.EnvBuilder(with_pip=True).create(environment)
        python = environment / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
        subprocess.run(
            [str(python), '-m', 'pip', 'install', '--disable-pip-version-check', '-e', f'{root}[tests]'],
            cwd=root, env=env, check=True, timeout=600,
        )
        packages = ['panel', 'pytest', 'pytest-asyncio', 'pytest-rerunfailures', 'pytest-timeout', 'pytest-xdist']
        code = 'import importlib.metadata as m,json; print(json.dumps({p:m.version(p) for p in ' + repr(packages) + '}))'
        versions = subprocess.check_output([str(python), '-c', code], cwd=root, env=env, text=True, timeout=30)
        print(versions, flush=True)  # noqa: T201
        if reports:
            (reports / 'versions.json').write_text(json.dumps(json.loads(versions), indent=2) + '\n', encoding='utf-8')
        for name, workers in [('serial', []), ('xdist', ['-n', '2'])]:
            command = [
                str(python), '-m', 'pytest', '-c', str(root / 'pyproject.toml'), '--strict-config',
                str(root / 'scripts/tests/test_test_extra.py'), '-q', *workers,
                '-o', f'cache_dir={Path(directory) / "pytest-cache"}',
            ]
            if reports:
                command.append(f'--junitxml={reports / (name + ".xml")}')
            subprocess.run(command, cwd=root, env=env, check=True, timeout=120)


if __name__ == '__main__':
    main()
