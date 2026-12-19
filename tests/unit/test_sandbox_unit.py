"""Sandbox security settings and helpers, checked without Docker."""

from __future__ import annotations

import io
import tarfile

from devagent.tools.code_executor import (
    DockerSandboxExecutor,
    ExecResult,
    build_tar,
    filter_allowed_packages,
    read_tar_files,
    requirement_names,
)


def test_container_is_locked_down(settings):
    kwargs = DockerSandboxExecutor(settings, client=object())._container_kwargs(network=False)
    assert kwargs["network_disabled"] is True and "network" not in kwargs
    assert kwargs["read_only"] is True
    assert kwargs["privileged"] is False
    assert kwargs["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in kwargs["security_opt"]
    assert kwargs["user"] == "1000:1000"
    assert kwargs["mem_limit"] == kwargs["memswap_limit"] == "512m"
    assert kwargs["nano_cpus"] == 1_000_000_000
    assert kwargs["pids_limit"] == 128
    assert "noexec" in kwargs["tmpfs"]["/tmp"]
    assert "volumes" not in kwargs  # nothing from the host is mounted


def test_install_container_uses_network_and_runtime(make_settings):
    settings = make_settings(sandbox={"runtime": "runsc"})
    kwargs = DockerSandboxExecutor(settings, client=object())._container_kwargs(network=True)
    assert kwargs["network"] == "bridge" and "network_disabled" not in kwargs
    assert kwargs["runtime"] == "runsc"


def test_requirements_filtering():
    reqs = (
        "fastapi>=0.100\nPyJWT==2.8  # auth\nevil-package\n-r other.txt\n"
        "git+https://x.com/y.git\nrequests @ https://x/y.whl\n\n# comment\n"
    )
    keep, rejected = filter_allowed_packages(reqs, ["fastapi", "pyjwt", "requests"])
    assert keep == ["fastapi>=0.100", "PyJWT==2.8"]
    assert "evil-package" in rejected and "-r other.txt" in rejected
    assert any("git+" in r for r in rejected) and any("@" in r for r in rejected)
    assert requirement_names("Flask_Login>=1\n") == ["flask-login"]


def test_tar_roundtrip():
    data = build_tar({"a/b/c.py": "x", "d.py": "y"}, 1000, 1000)
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        members = {m.name: m for m in tar.getmembers()}
    assert members["a/b/c.py"].uid == 1000
    assert members["a"].isdir() and members["a/b"].isdir()
    files = read_tar_files([data[:100], data[100:]])
    assert files == {"c.py": b"x", "d.py": b"y"}


def test_report_pass_requires_zero_exit_and_min_tests(settings):
    executor = DockerSandboxExecutor(settings, client=object())
    no_tests = executor._build_test_report(ExecResult(0, "", False, 1.0), {}, [])
    assert no_tests.passed is False and "at least 1" in no_tests.notes[0]
    timeout = executor._build_test_report(ExecResult(137, "", True, 5.0), {}, [])
    assert timeout.passed is False and timeout.timed_out is True
    garbage = executor._build_test_report(ExecResult(1, "", False, 1.0), {"junit.xml": b"<bad"}, [])
    assert garbage.passed is False and "JUnit" in garbage.notes[0]
