"""What an evaluation ran on, for the report: hardware, operating system and versions.

Every probe is optional. One that fails, or finds nothing, gives None instead of stopping the run.
"""

import ctypes
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any, TypeVar

import httpx

from app.config import REPO_ROOT

if sys.platform == "win32":
    import winreg

logger = logging.getLogger(__name__)

# Relative to the repository; what is in it does not change what a run measures.
RESULTS_PATH = "evaluation/results"
_COMMAND_SECONDS = 5.0
_HTTP_SECONDS = 2.0
_GIB = 1024**3
T = TypeVar("T")


def describe_environment(ollama_base_url: str) -> dict[str, Any]:
    return {
        "cpu": _safely(_cpu_name),
        "cpu_count": os.cpu_count(),
        "ram_gb": _safely(_ram_gb),
        "gpu": _safely(_gpu_name),
        "os": _safely(platform.platform),
        "python": platform.python_version(),
        "ollama": _safely(lambda: _ollama_version(ollama_base_url)),
    }


def git_commit(repository: Path = REPO_ROOT) -> str | None:
    """The commit, with ``-dirty`` when the working tree has changes; None without git.

    Results are committed, so earlier result files do not make the next run dirty.
    """

    def probe() -> str | None:
        commit = _run("git", "-C", str(repository), "rev-parse", "HEAD")
        if not commit:
            return None
        changes = _run(
            "git",
            "-C",
            str(repository),
            "status",
            "--porcelain",
            # Lists files, not folders, so that the exclusion below can apply to them.
            "--untracked-files=all",
            "--",
            ".",
            f":(exclude){RESULTS_PATH}",
        )
        return f"{commit}-dirty" if changes else commit

    return _safely(probe)


def _safely(probe: Callable[[], T | None]) -> T | None:
    try:
        return probe()
    except Exception as error:  # A missing detail must never stop an evaluation.
        logger.info("environment_probe_failed", extra={"error_type": type(error).__name__})
        return None


def _run(program: str, *arguments: str) -> str | None:
    """Standard output, stripped, or None when the program is missing or fails."""
    path = shutil.which(program)
    if path is None:
        return None
    result = subprocess.run(  # noqa: S603 - a fixed program found on PATH, with fixed arguments
        [path, *arguments],
        capture_output=True,
        text=True,
        timeout=_COMMAND_SECONDS,
        check=False,
    )
    output = result.stdout.strip()
    return output if result.returncode == 0 else None


def _cpu_name() -> str | None:
    if sys.platform == "win32":
        key = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as opened:
            name, _ = winreg.QueryValueEx(opened, "ProcessorNameString")
        return str(name).strip() or None
    elif sys.platform == "darwin":
        return _run("sysctl", "-n", "machdep.cpu.brand_string")
    else:
        cpuinfo = Path("/proc/cpuinfo")
        if cpuinfo.is_file():
            found = re.search(r"^model name\s*:\s*(.+)$", cpuinfo.read_text(), re.MULTILINE)
            if found:
                return found.group(1).strip()
        return platform.processor() or None


def _ram_gb() -> float | None:
    if sys.platform == "win32":

        class MemoryStatus(ctypes.Structure):
            _fields_ = [
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatus()
        status.dwLength = ctypes.sizeof(MemoryStatus)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return None
        total = int(status.ullTotalPhys)
    else:
        total = os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    return round(total / _GIB, 1)


def _gpu_name() -> str | None:
    """The first NVIDIA GPU with its memory, as ``nvidia-smi`` reports it."""
    output = _run("nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader")
    if not output:
        return None
    return output.splitlines()[0].strip() or None


def _ollama_version(base_url: str) -> str | None:
    # Ignoring the environment keeps this local call away from any configured proxy.
    with httpx.Client(base_url=base_url, timeout=_HTTP_SECONDS, trust_env=False) as client:
        response = client.get("/api/version")
        response.raise_for_status()
        version = response.json().get("version")
    return str(version) if version else None
