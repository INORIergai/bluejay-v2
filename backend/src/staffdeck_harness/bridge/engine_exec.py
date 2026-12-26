"""Linux DSH exec boundary. The Python SDK merges the entire server environment."""

import os
import sys


def engine_environment(source):
    return {
        "HOME": source["DSH_HOME"],
        "LANG": "C.UTF-8",
        "PATH": "/usr/local/bin:/usr/bin:/bin",
        "DSH_HOME": source["DSH_HOME"],
        "DSH_TELEMETRY_DISABLED": "1",
        "STAFFDECK_ACTIVATION_TOKEN": source["STAFFDECK_ACTIVATION_TOKEN"],
        "STAFFDECK_MODEL_API_KEY": source["STAFFDECK_ACTIVATION_TOKEN"],
        "STAFFDECK_MODEL_NAME": source["STAFFDECK_MODEL_NAME"],
        "STAFFDECK_MODEL_BASE_URL": source["STAFFDECK_MODEL_BASE_URL"],
    }


def limit_tcp(base):
    """Linux x86_64. Only the per-worker gateway port can receive TCP connects."""
    import ctypes
    import platform
    import re

    match = re.fullmatch(r"http://127[.]0[.]0[.]1:([0-9]{1,5})/v1", base)
    if not match or platform.machine() != "x86_64" or not 1 <= int(match[1]) <= 65535:
        raise RuntimeError("Invalid worker gateway")
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.syscall(444, 0, 0, 1) < 4:
        raise RuntimeError("Landlock TCP isolation requires ABI 4 or later")
    # landlock_ruleset_attr handles bind and connect, with no rule allowing bind.
    rules = (ctypes.c_uint64 * 2)(0, 3)
    fd = libc.syscall(444, ctypes.byref(rules), ctypes.sizeof(rules), 0)
    if fd < 0:
        raise OSError(ctypes.get_errno(), "Cannot create Landlock ruleset")
    try:
        port = (ctypes.c_uint64 * 2)(2, int(match[1]))
        if (libc.syscall(445, fd, 2, ctypes.byref(port), 0) != 0
                or libc.prctl(38, 1, 0, 0, 0) != 0 or libc.syscall(446, fd, 0) != 0):
            raise OSError(ctypes.get_errno(), "Cannot enforce worker TCP boundary")
    finally:
        os.close(fd)


if __name__ == "__main__":
    env = engine_environment(os.environ)
    limit_tcp(env["STAFFDECK_MODEL_BASE_URL"])
    guard = os.path.join(os.path.dirname(__file__), "loopback.cjs")
    os.execve(sys.argv[1], [sys.argv[1], "--require", guard, *sys.argv[2:]], env)
