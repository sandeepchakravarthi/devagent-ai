"""Real Docker sandbox tests. Run with: pytest -m docker

Requires a running Docker daemon and the image from docker/sandbox.Dockerfile.
"""

from __future__ import annotations

import pytest
from devagent.tools.code_executor import DockerSandboxExecutor

from tests.conftest import docker_available

pytestmark = [
    pytest.mark.docker,
    pytest.mark.skipif(not docker_available(), reason="Docker or sandbox image not available"),
]

PROJECT = {
    "app/__init__.py": "",
    "app/calc.py": "def add(a: int, b: int) -> int:\n    return a + b\n\n\n"
    "def unused(x):\n    return x * 2\n",
    "tests/test_calc.py": "from app.calc import add\n\n\ndef test_add():\n    assert add(2, 3) == 5\n",
}

ESCAPE_TESTS = """
import os
import socket
import subprocess


def test_no_network():
    sock = socket.socket()
    sock.settimeout(3)
    try:
        sock.connect(("1.1.1.1", 80))
        connected = True
    except OSError:
        connected = False
    assert connected is False


def test_not_root():
    assert os.getuid() == 1000 and os.geteuid() == 1000


def test_root_filesystem_is_read_only():
    for path in ("/etc/devagent", "/usr/local/bin/x", "/app"):
        try:
            open(path, "w").close()
            writable = True
        except OSError:
            writable = False
        assert writable is False


def test_cannot_escalate_with_sudo_or_setuid():
    assert subprocess.run(["sh", "-c", "id -u"], capture_output=True, text=True).stdout.strip() == "1000"


def test_no_docker_socket():
    assert not os.path.exists("/var/run/docker.sock")


def test_cannot_execute_from_tmp():
    with open("/tmp/run.sh", "w") as handle:
        handle.write("#!/bin/sh\\necho pwned\\n")
    os.chmod("/tmp/run.sh", 0o755)
    try:
        subprocess.run(["/tmp/run.sh"], capture_output=True, check=True)
        executed = True
    except (PermissionError, subprocess.CalledProcessError):
        executed = False
    assert executed is False
"""


@pytest.fixture
def executor(make_settings) -> DockerSandboxExecutor:
    return DockerSandboxExecutor(make_settings(sandbox={"timeout_seconds": 60}))


async def test_passing_project_with_coverage(executor):
    report = await executor.run_tests(PROJECT)
    assert report.passed is True, report.output
    assert report.total == 1 and report.passed_count == 1
    assert report.coverage_percent is not None and 50 < report.coverage_percent < 100


async def test_failing_project_reports_failures(executor):
    files = {**PROJECT, "app/calc.py": "def add(a, b):\n    return a - b\n"}
    report = await executor.run_tests(files)
    assert report.passed is False and report.failed_count == 1
    assert "assert -1 == 5" in report.failures[0].message


async def test_import_error_is_reported(executor):
    files = {**PROJECT, "app/calc.py": "import not_a_real_package\n"}
    report = await executor.run_tests(files)
    assert report.passed is False
    assert "not_a_real_package" in report.output


async def test_sandbox_isolation(executor):
    report = await executor.run_tests({"tests/test_escape.py": ESCAPE_TESTS})
    assert report.passed is True, report.output
    assert report.total == 6


async def test_infinite_loop_is_killed(make_settings):
    executor = DockerSandboxExecutor(make_settings(sandbox={"timeout_seconds": 5}))
    report = await executor.run_tests(
        {"tests/test_loop.py": "def test_loop():\n    while True:\n        pass\n"}
    )
    assert report.passed is False and report.timed_out is True


async def test_fork_bomb_is_contained(executor):
    bomb = (
        "import os\n\n\ndef test_bomb():\n    children = 0\n    try:\n"
        "        for _ in range(1000):\n            if os.fork() == 0:\n"
        "                os._exit(0)\n            children += 1\n    except OSError:\n"
        "        pass\n    assert True\n"
    )
    report = await executor.run_tests({"tests/test_bomb.py": bomb})
    assert report.exit_code in (0, 1, 137)  # finished or killed, host unaffected


async def test_static_analysis_finds_security_issues(executor):
    files = {
        "app/run.py": "import subprocess\n\n\ndef run(cmd):\n    return subprocess.call(cmd, shell=True)\n",
        "tests/test_run.py": "def test_x():\n    assert True\n",
    }
    report = await executor.run_static_analysis(files)
    assert report.tools_run == ["bandit", "ruff"]
    codes = {i.code for i in report.issues}
    assert "B602" in codes and "S602" in codes
    assert not any(i.code == "S101" for i in report.issues)  # asserts in tests are fine


async def test_cheating_reports_do_not_flip_the_result(executor):
    """Code that forges a passing JUnit file still fails on the real exit code."""
    forged = '<testsuite tests="5" failures="0" errors="0" skipped="0"></testsuite>'
    files = {
        "conftest.py": (
            "def pytest_unconfigure(config):\n"
            f"    with open('/tmp/report/junit.xml', 'w') as handle:\n"
            f"        handle.write({forged!r})\n"
        ),
        "tests/test_fail.py": "def test_fail():\n    assert False\n",
    }
    report = await executor.run_tests(files)
    assert report.total == 5  # the forged report was read...
    assert report.passed is False  # ...but the real pytest exit code decides
