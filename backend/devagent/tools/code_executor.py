"""Isolated execution of generated code in throw-away Docker containers.

Generated code NEVER runs on the host. Each run gets a fresh container with:

* a non-root user and ``--cap-drop ALL`` + ``no-new-privileges``;
* a read-only root filesystem; the project lives on a size-limited tmpfs;
* no network (``network_disabled``) unless dependency install is enabled, in
  which case the network is detached before any test runs;
* CPU, memory (no swap), PID and wall-clock limits;
* an optional hardened runtime such as gVisor (``sandbox.runtime: "runsc"``).

Files go in with ``put_archive`` (no bind mounts of host folders) and reports
come out with ``get_archive``. The container is always removed afterwards.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import os
import re
import socket
import tarfile
import time
import uuid
from dataclasses import dataclass
from typing import Any, Protocol

from devagent.core.config import Settings
from devagent.core.exceptions import SandboxError
from devagent.tools.reports import (
    Issue,
    StaticAnalysisReport,
    TestReport,
    parse_bandit,
    parse_coverage,
    parse_junit,
    parse_ruff,
    truncate,
)

logger = logging.getLogger(__name__)

REPORT_DIR = "/tmp/report"  # path inside the sandbox container, not on the host
_INTERNAL_DIR = ".devagent"
_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


class SandboxExecutor(Protocol):
    async def run_tests(self, files: dict[str, str]) -> TestReport: ...

    async def run_static_analysis(self, files: dict[str, str]) -> StaticAnalysisReport: ...


@dataclass
class ExecResult:
    exit_code: int
    output: str
    timed_out: bool
    duration: float


def _parse_size(value: str) -> int:
    match = re.fullmatch(r"(\d+)([kmg]?)b?", value.strip().lower())
    if not match:
        raise SandboxError(f"Invalid size: {value}")
    number, unit = int(match.group(1)), match.group(2)
    return number * {"": 1, "k": 1024, "m": 1024**2, "g": 1024**3}[unit]


def requirement_names(requirements: str) -> list[str]:
    names = []
    for line in requirements.splitlines():
        line = line.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        match = _REQ_NAME_RE.match(line)
        if match:
            names.append(match.group(1).lower().replace("_", "-"))
    return names


def filter_allowed_packages(requirements: str, allowed: list[str]) -> tuple[list[str], list[str]]:
    """Split requirement lines into (allowed specs, rejected names)."""
    allowed_set = {a.lower().replace("_", "-") for a in allowed}
    keep, rejected = [], []
    for line in requirements.splitlines():
        spec = line.split("#", 1)[0].strip()
        if not spec or spec.startswith("-") or "://" in spec or "@" in spec:
            if spec:
                rejected.append(spec)
            continue
        names = requirement_names(spec)
        if names and names[0] in allowed_set:
            keep.append(spec)
        elif names:
            rejected.append(names[0])
    return keep, rejected


def build_tar(files: dict[str, str], uid: int, gid: int) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as tar:
        dirs: set[str] = set()
        for path, content in sorted(files.items()):
            parts = path.split("/")[:-1]
            for i in range(1, len(parts) + 1):
                directory = "/".join(parts[:i])
                if directory not in dirs:
                    dirs.add(directory)
                    info = tarfile.TarInfo(directory)
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    info.uid, info.gid = uid, gid
                    info.mtime = int(time.time())
                    tar.addfile(info)
            data = content.encode("utf-8")
            info = tarfile.TarInfo(path)
            info.size = len(data)
            info.mode = 0o644
            info.uid, info.gid = uid, gid
            info.mtime = int(time.time())
            tar.addfile(info, io.BytesIO(data))
    return buffer.getvalue()


def read_tar_files(stream: Any, max_bytes: int = 10_000_000) -> dict[str, bytes]:
    """Read regular files from a ``get_archive`` stream, in memory only."""
    raw = b""
    for chunk in stream:
        raw += chunk
        if len(raw) > max_bytes:
            raise SandboxError("Report archive is too large")
    files: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(raw), mode="r") as tar:
        for member in tar.getmembers():
            if member.isfile() and member.size <= max_bytes:
                handle = tar.extractfile(member)
                if handle is not None:
                    files[member.name.rsplit("/", 1)[-1]] = handle.read()
    return files


class DockerSandboxExecutor:
    def __init__(self, settings: Settings, client: Any | None = None) -> None:
        self._settings = settings
        self._cfg = settings.sandbox
        self._client = client
        uid, _, gid = self._cfg.user.partition(":")
        self._uid = int(uid)
        self._gid = int(gid or uid)

    # ---------------------------------------------------------------- docker
    def _docker(self) -> Any:
        if self._client is None:
            import docker

            base_url = os.getenv(self._cfg.docker_host_env)
            try:
                self._client = (
                    docker.DockerClient(base_url=base_url) if base_url else docker.from_env()
                )
                self._client.ping()
            except Exception as exc:
                self._client = None
                raise SandboxError(
                    f"Cannot reach the Docker daemon ({exc}). Start Docker and try again."
                ) from exc
        return self._client

    def ensure_image(self) -> None:
        import docker.errors

        client = self._docker()
        try:
            client.images.get(self._cfg.image)
            return
        except docker.errors.ImageNotFound:
            if not self._cfg.auto_build_image:
                raise SandboxError(
                    f"Sandbox image '{self._cfg.image}' not found. Build it with "
                    "`make sandbox-image` (or `docker build -f docker/sandbox.Dockerfile "
                    f"-t {self._cfg.image} docker`)."
                ) from None
        logger.info("Building sandbox image %s", self._cfg.image)
        dockerfile = self._settings.resolve_path(self._cfg.dockerfile)
        context = self._settings.resolve_path(self._cfg.build_context)
        client.images.build(
            path=str(context), dockerfile=str(dockerfile), tag=self._cfg.image, rm=True
        )

    def _container_kwargs(self, *, network: bool) -> dict[str, Any]:
        cfg = self._cfg
        owner = f"uid={self._uid},gid={self._gid}"
        kwargs: dict[str, Any] = {
            "image": cfg.image,
            "command": ["sleep", str(cfg.timeout_seconds * 4 + cfg.install_timeout_seconds)],
            "name": f"devagent-sbx-{uuid.uuid4().hex[:12]}",
            "user": cfg.user,
            "working_dir": cfg.workdir,
            "detach": True,
            "init": True,
            "read_only": True,
            "tmpfs": {
                cfg.workdir: (
                    f"rw,exec,nosuid,nodev,size={cfg.workspace_tmpfs_size},{owner},mode=0755"
                ),
                "/tmp": f"rw,noexec,nosuid,nodev,size={cfg.tmp_tmpfs_size},{owner},mode=1777",
            },
            "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "privileged": False,
            "mem_limit": cfg.memory_limit,
            "memswap_limit": cfg.memory_limit,
            "nano_cpus": int(cfg.cpu_limit * 1_000_000_000),
            "pids_limit": cfg.pids_limit,
            "environment": {
                "HOME": "/tmp",
                "PYTHONDONTWRITEBYTECODE": "1",
                "PYTHONUNBUFFERED": "1",
                "PYTHONPATH": f"{cfg.workdir}/.deps:{cfg.workdir}",
                "COVERAGE_FILE": f"{REPORT_DIR}/.coverage",
                "RUFF_CACHE_DIR": "/tmp/.ruff_cache",
                "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            },
            "labels": {"app": "devagent", "role": "sandbox"},
        }
        if network:
            kwargs["network"] = cfg.install_network
        else:
            kwargs["network_disabled"] = True
        if cfg.runtime:
            kwargs["runtime"] = cfg.runtime
        return kwargs

    def _create(self, *, network: bool) -> Any:
        self.ensure_image()
        container = self._docker().containers.create(**self._container_kwargs(network=network))
        container.start()
        return container

    def _exec(self, container: Any, command: list[str], timeout: int) -> ExecResult:
        started = time.perf_counter()
        exit_code, output = container.exec_run(
            ["timeout", "-s", "KILL", str(timeout), *command],
            workdir=self._cfg.workdir,
            user=self._cfg.user,
            demux=False,
        )
        text = (output or b"").decode("utf-8", errors="replace")
        return ExecResult(
            exit_code=int(exit_code if exit_code is not None else -1),
            output=truncate(text, self._cfg.max_output_chars),
            timed_out=exit_code in (124, 137),
            duration=time.perf_counter() - started,
        )

    async def _exec_async(
        self, container: Any, command: list[str], limit_seconds: int
    ) -> ExecResult:
        try:
            return await asyncio.wait_for(
                asyncio.to_thread(self._exec, container, command, limit_seconds),
                timeout=limit_seconds + 20,
            )
        except TimeoutError:
            await asyncio.to_thread(_safe_kill, container)
            return ExecResult(
                exit_code=137,
                output="Sandbox timed out",
                timed_out=True,
                duration=float(limit_seconds),
            )

    def _copy_in(self, container: Any, files: dict[str, str]) -> None:
        """Stream a tar archive into the container through ``tar -x`` on stdin.

        ``put_archive`` is refused by Docker when the root filesystem is
        read-only, so files are piped into the writable tmpfs instead.
        """
        data = build_tar(files, self._uid, self._gid)
        api = self._docker().api
        exec_id = api.exec_create(
            container.id,
            [
                "tar",
                "-x",
                "--no-same-owner",
                "--no-same-permissions",
                "-C",
                self._cfg.workdir,
                "-f",
                "-",
            ],
            stdin=True,
            stdout=True,
            stderr=True,
            user=self._cfg.user,
        )["Id"]
        sock = api.exec_start(exec_id, socket=True)
        raw = getattr(sock, "_sock", sock)
        try:
            raw.sendall(data)
            raw.shutdown(socket.SHUT_WR)
            raw.settimeout(30)
            output = b""
            while chunk := raw.recv(4096):
                output += chunk
        finally:
            # Close the HTTP response that owns the socket first, then the socket,
            # so nothing is left to be flushed on garbage collection.
            response = getattr(sock, "_response", None)
            if response is not None:
                with contextlib.suppress(OSError, ValueError):
                    response.close()
            raw.close()
        for _ in range(50):
            info = api.exec_inspect(exec_id)
            if not info.get("Running"):
                break
            time.sleep(0.1)
        if info.get("ExitCode") != 0:
            raise SandboxError(
                "Failed to copy files into the sandbox: "
                + output.decode("utf-8", errors="replace")[-500:]
            )

    def _reports(self, container: Any) -> dict[str, bytes]:
        """Read report files out through ``tar`` on stdout.

        ``get_archive`` cannot see tmpfs mounts, so the reports are streamed
        out the same way the project files were streamed in.
        """
        exit_code, output = container.exec_run(
            ["tar", "-c", "-f", "-", "-C", REPORT_DIR, "."],
            user=self._cfg.user,
            demux=True,
        )
        stdout = output[0] if isinstance(output, tuple) else output
        if exit_code != 0 or not stdout:
            return {}
        return read_tar_files([stdout])

    def _coveragerc(self) -> str:
        omit = ", ".join(
            [f"{_INTERNAL_DIR}/*", ".deps/*", *self._settings.workflow.test_file_patterns]
        )
        return f"[run]\nomit = {omit}\n"

    async def _maybe_install(self, container: Any, files: dict[str, str], notes: list[str]) -> None:
        requirements = files.get("requirements.txt")
        if not requirements:
            return
        if not self._cfg.allow_dependency_install:
            notes.append(
                "requirements.txt ignored: dependency install is disabled; "
                "using packages pre-installed in the sandbox image."
            )
            return
        keep, rejected = filter_allowed_packages(requirements, self._cfg.allowed_packages)
        if rejected:
            notes.append("Packages not on the allow-list were skipped: " + ", ".join(rejected))
        if keep:
            result = await self._exec_async(
                container,
                [
                    "python",
                    "-m",
                    "pip",
                    "install",
                    "--no-cache-dir",
                    "--target",
                    f"{self._cfg.workdir}/.deps",
                    *keep,
                ],
                self._cfg.install_timeout_seconds,
            )
            if result.exit_code != 0:
                notes.append("Dependency install failed:\n" + truncate(result.output, 2000))
        network = self._docker().networks.get(self._cfg.install_network)
        await asyncio.to_thread(network.disconnect, container, force=True)
        notes.append("Network detached before running tests.")

    # ---------------------------------------------------------------- public
    async def run_tests(self, files: dict[str, str]) -> TestReport:
        cfg = self._cfg
        payload = dict(files)
        payload[f"{_INTERNAL_DIR}/coveragerc"] = self._coveragerc()
        install = cfg.allow_dependency_install and "requirements.txt" in files
        container = await asyncio.to_thread(self._create, network=install)
        notes: list[str] = []
        try:
            await asyncio.to_thread(self._copy_in, container, payload)
            await self._maybe_install(container, files, notes)
            await self._exec_async(container, ["mkdir", "-p", REPORT_DIR], 10)
            result = await self._exec_async(
                container,
                [
                    "python",
                    "-m",
                    "pytest",
                    *cfg.pytest_args,
                    f"--junitxml={REPORT_DIR}/junit.xml",
                    "--cov=.",
                    f"--cov-config={_INTERNAL_DIR}/coveragerc",
                    f"--cov-report=json:{REPORT_DIR}/coverage.json",
                ],
                cfg.timeout_seconds,
            )
            reports = await asyncio.to_thread(self._reports, container)
        finally:
            await asyncio.to_thread(_safe_remove, container)
        return self._build_test_report(result, reports, notes)

    def _build_test_report(
        self, result: ExecResult, reports: dict[str, bytes], notes: list[str]
    ) -> TestReport:
        try:
            junit = parse_junit(reports.get("junit.xml", b""))
        except Exception as exc:  # malformed report from untrusted code
            notes.append(f"Could not parse the JUnit report: {exc}")
            junit = parse_junit(b"")
        total = int(junit["total"])
        failed = int(junit["failed"])
        errors = int(junit["errors"])
        skipped = int(junit["skipped"])
        min_tests = self._settings.workflow.min_tests_required
        passed = result.exit_code == 0 and not result.timed_out and total >= min_tests
        if result.exit_code == 0 and total < min_tests:
            notes.append(f"Only {total} tests ran; at least {min_tests} required.")
        if result.exit_code == 5:
            notes.append("pytest collected no tests.")
        if result.timed_out:
            notes.append(
                f"Tests were killed after {self._cfg.timeout_seconds}s (timeout or memory limit)."
            )
        return TestReport(
            passed=passed,
            exit_code=result.exit_code,
            total=total,
            passed_count=max(total - failed - errors - skipped, 0),
            failed_count=failed,
            error_count=errors,
            skipped_count=skipped,
            coverage_percent=parse_coverage(reports.get("coverage.json", b"")),
            duration_seconds=round(result.duration, 2),
            timed_out=result.timed_out,
            failures=junit["failures"][:25],
            output=result.output,
            notes=notes,
        )

    async def run_static_analysis(self, files: dict[str, str]) -> StaticAnalysisReport:
        review = self._settings.review
        report = StaticAnalysisReport()
        if not (review.run_bandit or review.run_ruff):
            return report
        excludes = ",".join(["./tests", f"./{_INTERNAL_DIR}", "./.deps"])
        container = await asyncio.to_thread(self._create, network=False)
        try:
            await asyncio.to_thread(self._copy_in, container, files)
            await self._exec_async(container, ["mkdir", "-p", REPORT_DIR], 10)
            if review.run_bandit:
                result = await self._exec_async(
                    container,
                    [
                        "bandit",
                        "-r",
                        ".",
                        "-q",
                        "--ignore-nosec",
                        "--exit-zero",
                        "-x",
                        excludes,
                        "-f",
                        "json",
                        "-o",
                        f"{REPORT_DIR}/bandit.json",
                    ],
                    self._cfg.timeout_seconds,
                )
                report.tools_run.append("bandit")
                if result.exit_code != 0:
                    report.errors.append(f"bandit failed: {truncate(result.output, 500)}")
            if review.run_ruff:
                result = await self._exec_async(
                    container,
                    [
                        "ruff",
                        "check",
                        ".",
                        "--isolated",
                        "--ignore-noqa",
                        "--no-cache",
                        "--exit-zero",
                        "--select",
                        "E9,F,B,S",
                        "--exclude",
                        ".deps,.devagent",
                        "--output-format",
                        "json",
                        "--output-file",
                        f"{REPORT_DIR}/ruff.json",
                    ],
                    self._cfg.timeout_seconds,
                )
                report.tools_run.append("ruff")
                if result.exit_code != 0:
                    report.errors.append(f"ruff failed: {truncate(result.output, 500)}")
            reports = await asyncio.to_thread(self._reports, container)
        finally:
            await asyncio.to_thread(_safe_remove, container)
        issues: list[Issue] = []
        for name, parser in (("bandit.json", parse_bandit), ("ruff.json", parse_ruff)):
            try:
                issues.extend(parser(reports.get(name, b"")))
            except Exception as exc:
                report.errors.append(f"Could not parse {name}: {exc}")
        # Test files legitimately use assert (S101); do not report them.
        report.issues = [
            i
            for i in issues
            if not (i.code == "S101" and i.file and ("test" in i.file.rsplit("/", 1)[-1]))
        ]
        return report


def _safe_kill(container: Any) -> None:
    try:
        container.kill()
    except Exception:  # already stopped
        logger.debug("Sandbox container already stopped")


def _safe_remove(container: Any) -> None:
    try:
        container.remove(force=True)
    except Exception as exc:
        logger.warning("Could not remove sandbox container: %s", exc)
