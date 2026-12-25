"""Is a process still the one we saw? Its start time tells a reused pid apart. Linux /proc, else ps (macOS)."""
import os
import subprocess
from pathlib import Path
from typing import Optional

_PROC = Path("/proc/self/stat").exists()


def start_time(pid: int) -> str:
    """When the process started, as an opaque string; "" when there is no such process (or only its zombie)."""
    if _PROC:
        try:
            fields = Path("/proc/%d/stat" % pid).read_text(errors="replace").rpartition(")")[2].split()
            return "" if fields[0] == "Z" else fields[19]  # fields 3 (state) and 22 (starttime) of proc(5)
        except (OSError, IndexError):
            return ""
    try:
        out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             timeout=5, env=dict(os.environ, LC_ALL="C", TZ="UTC"))
        return out.stdout.decode("ascii", "replace").strip()
    except (OSError, subprocess.SubprocessError):
        return ""


def cwd(pid: int) -> Optional[str]:
    try:
        return os.readlink("/proc/%d/cwd" % pid)
    except OSError:
        return None
