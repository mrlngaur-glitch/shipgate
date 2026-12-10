"""tests/unit/test_release_workflow.py

The release workflow can write to a published release, so its limits are pinned here:
who may write, which actions run, the order of check -> attest -> attach, and the
version check itself, which is executed from the workflow file rather than copied.

None of this runs the workflow. Only a real release on GitHub does that.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import zipfile
from pathlib import Path

import pytest
import yaml

WORKFLOWS = Path(__file__).resolve().parents[2] / ".github" / "workflows"


def _load(name: str) -> dict:
    data = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    assert data.get("jobs"), f"{name} has no jobs -- nothing to check"
    return data


def _release_jobs() -> dict:
    return _load("release.yml")["jobs"]


def _step_index(job: dict, needle: str) -> int:
    for index, step in enumerate(job["steps"]):
        if needle in step.get("uses", "") or needle in step.get("run", ""):
            return index
    raise AssertionError(f"no step contains {needle!r}")


def test_only_the_attach_job_may_write_contents():
    writers = []
    for path in sorted(WORKFLOWS.glob("*.yml")):
        data = _load(path.name)
        assert data["permissions"] == {"contents": "read"}, path.name
        writers += [
            (path.name, job_name)
            for job_name, job in data["jobs"].items()
            if job.get("permissions", {}).get("contents") == "write"
        ]
    assert writers == [("release.yml", "attach")]


def test_every_action_is_a_github_action_pinned_by_full_sha():
    used = [
        step["uses"]
        for path in sorted(WORKFLOWS.glob("*.yml"))
        for job in _load(path.name)["jobs"].values()
        for step in job["steps"]
        if "uses" in step
    ]
    assert used
    for action in used:
        assert re.fullmatch(r"actions/[a-z-]+@[0-9a-f]{40}", action), action


def test_release_jobs_are_skipped_in_a_private_repository():
    for name, job in _release_jobs().items():
        assert job["if"] == "github.event.repository.private == false", name


def test_the_version_is_checked_before_anything_is_attested_or_handed_on():
    build = _release_jobs()["build"]
    check = _step_index(build, "METADATA")
    attest = _step_index(build, "actions/attest-build-provenance@")
    upload = _step_index(build, "actions/upload-artifact@")
    assert check < attest < upload


def test_the_attach_job_runs_no_repository_code_and_verifies_before_uploading():
    attach = _release_jobs()["attach"]
    assert attach["needs"] == "build"
    assert not [step for step in attach["steps"] if "uses" in step]
    assert _step_index(attach, "gh attestation verify") < _step_index(attach, "gh release upload")
    assert "--clobber" not in "".join(step["run"] for step in attach["steps"])


def _run_version_check(folder: Path, tag: str) -> subprocess.CompletedProcess:
    build = _release_jobs()["build"]
    step = build["steps"][_step_index(build, "METADATA")]
    assert step["shell"] == "python"
    return subprocess.run(
        [sys.executable, "-c", step["run"]],
        cwd=folder,
        env={**os.environ, "TAG": tag},
        capture_output=True,
        check=False,
        text=True,
    )


def _fake_wheel(folder: Path, version: str) -> None:
    (folder / "dist").mkdir(exist_ok=True)
    with zipfile.ZipFile(folder / "dist" / f"shipgate-{version}-py3-none-any.whl", "w") as wheel:
        wheel.writestr(
            f"shipgate-{version}.dist-info/METADATA",
            f"Metadata-Version: 2.1\nName: shipgate\nVersion: {version}\n",
        )


def test_a_wheel_that_matches_the_tag_passes(tmp_path):
    _fake_wheel(tmp_path, "0.1.3")
    result = _run_version_check(tmp_path, "v0.1.3")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("versions", "tag"),
    [(["0.1.2"], "v0.1.3"), (["0.1.3"], "main"), ([], "v0.1.3"), (["0.1.2", "0.1.3"], "v0.1.3")],
    ids=["other-version", "not-a-version-tag", "no-wheel", "two-wheels"],
)
def test_a_wheel_that_does_not_match_the_tag_fails(tmp_path, versions, tag):
    for version in versions:
        _fake_wheel(tmp_path, version)
    result = _run_version_check(tmp_path, tag)
    assert result.returncode != 0
    assert "::error::" in result.stderr
