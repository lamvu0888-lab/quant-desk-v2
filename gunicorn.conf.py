"""Default Gunicorn config, loaded from the service root. No import-time work."""
import os
import time

_master = None
_deadline = 0.0


def on_starting(server):
    global _master, _deadline
    if _master is not None:
        raise RuntimeError("ALREADY_STARTED")
    _master = os.getpid()
    _deadline = time.monotonic() + 600
    print("R553_MASTER", _master, flush=True)


def post_worker_init(worker):
    import hosted
    if (not _master or _master != os.getppid() or worker.pid != os.getpid()
            or worker.wsgi is not hosted.app or worker.cfg.workers != 1
            or worker.cfg.threads < 2):
        print("R553_INACTIVE OWNER", flush=True)
        return
    hosted.bind_worker(_master, worker.pid, _deadline)


def worker_exit(server, worker):
    import sys
    module = sys.modules.get("hosted")
    if module is not None and worker.pid == os.getpid():
        module.shutdown()
