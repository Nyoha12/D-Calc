"""Read-only local equilibrium diagnostic, via python -m tools.state_local."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import sys

_ENTRY = Path(__file__).resolve()
_ENTRY_SHA256 = hashlib.sha256(_ENTRY.read_bytes()).hexdigest()


def _budget():
    if __name__ != "__main__" or "numpy" in sys.modules:
        raise RuntimeError("Fresh CLI process required; use pipeline.state_local.analyze in memory")
    if os.name != "posix":
        raise RuntimeError("Bounded CLI requires POSIX")
    if signal.getitimer(signal.ITIMER_REAL) != (0., 0.) or signal.getsignal(signal.SIGALRM) != signal.SIG_DFL:
        raise RuntimeError("Refusing to replace an existing timer or alarm handler")
    import resource
    for limit, cap in ((resource.RLIMIT_AS, 768 * 1024**2), (resource.RLIMIT_CPU, 175),
                       (resource.RLIMIT_FSIZE, 8 * 1024**2)):
        current = resource.getrlimit(limit)
        resource.setrlimit(limit, tuple(cap if x == resource.RLIM_INFINITY else min(cap, x) for x in current))
    signal.alarm(175)
    keys = ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMEXPR_NUM_THREADS", "OMP_NUM_THREADS")
    for key in keys:
        os.environ[key] = "1"
    return {key: os.environ[key] for key in keys}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Stabilité locale au repos d’un saved_state vérifié",
                                     allow_abbrev=False)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", help="Plan REGISTER-TARGET JSON ou YAML")
    mode.add_argument("--read-result", help="Dossier REGISTER-TARGET complet, sources encore disponibles")
    parser.add_argument("--json", action="store_true", help="Rapport JSON sur la sortie standard")
    args = parser.parse_args(argv)
    status = "instrumental_failure"
    code = 3
    try:
        blas = _budget()
        from didgeridoo_optimizer.pipeline import state_local as pipeline
        from didgeridoo_optimizer.pipeline.register_target import ROOT, _state_worker_ready
        from didgeridoo_optimizer.reporting import state_local as report

        if _ENTRY != ROOT / "tools/state_local.py" or _ENTRY_SHA256 != pipeline._ENTRY_SHA256:
            raise RuntimeError("CLI source mismatch")
        _state_worker_ready(blas)
        try:
            doc = pipeline.analyze(plan=args.plan, read_result=args.read_result)
        except pipeline.UnsupportedRequest:
            status, code = "unsupported", 2
            raise
        except (ValueError, KeyError, TypeError, OSError, IndexError):
            status, code = "invalid_input", 2
            raise
        print(report.encode(doc) if args.json else report.render(doc))
        return 0
    except Exception as exc:
        reason = f"{type(exc).__name__}: {exc}"[:1000]
        if args.json:
            print(json.dumps(dict(ok=False, status=status, reason=reason), ensure_ascii=False))
        else:
            print(f"{status} : {reason}", file=sys.stderr)
        return code


if __name__ == "__main__":
    raise SystemExit(main())
