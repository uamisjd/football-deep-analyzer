"""Workflow manuali: input trattati come dati, mai interpolati nel codice shell."""

import os
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ["daily.yml", "diag-fetch-log.yml", "lab.yml", "understat-storico.yml"]


def workflow(name):
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())


@pytest.mark.parametrize("name", WORKFLOWS)
def test_workflow_shell_scripts_parse_and_do_not_interpolate_expressions(name):
    for job in workflow(name)["jobs"].values():
        for step in job.get("steps", []):
            if "run" not in step:
                continue
            script = step["run"]
            assert "${{" not in script
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)


def test_diagnostic_rejects_injected_run_id(tmp_path):
    steps = workflow("diag-fetch-log.yml")["jobs"]["fetch"]["steps"]
    script = next(step["run"] for step in steps if step.get("id") == "rid")
    output = tmp_path / "output"
    env = {**os.environ, "INPUT_RUN_ID": '123"; touch PWNED; #', "GITHUB_OUTPUT": str(output)}
    result = subprocess.run(["bash", "-e", "-c", script], cwd=tmp_path, env=env, capture_output=True, check=False)
    assert result.returncode != 0
    assert not (tmp_path / "PWNED").exists()
    assert not output.exists()


def test_historic_download_rejects_injected_number(tmp_path):
    steps = workflow("understat-storico.yml")["jobs"]["storico"]["steps"]
    script = next(step["run"] for step in steps if step.get("name") == "Scarica lo storico Understat")
    env = {**os.environ, "SEASONS_BACK": '5"; touch PWNED; #'}
    result = subprocess.run(["bash", "-c", script], cwd=tmp_path, env=env, capture_output=True, check=False)
    assert result.returncode != 0
    assert not (tmp_path / "PWNED").exists()
