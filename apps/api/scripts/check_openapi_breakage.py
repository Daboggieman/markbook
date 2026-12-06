"""OpenAPI breaking-change check (the gate 06-testing-notes promised).

Usage: check_openapi_breakage.py BASE.json HEAD.json

Fails (exit 1) if any (path, method) operation present in BASE is missing in
HEAD, or if a response status code present in BASE disappears from an
operation. Additive change (new paths, methods, statuses, new schemas) is
fine; removals and status-code shrinkage are breaking.
"""

import json
import sys
from pathlib import Path

METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "trace"}


def load(path: str) -> dict:
    raw = json.loads(Path(path).read_text())
    return raw.get("paths", {})


def operations(doc: dict) -> dict[tuple[str, str], set[str]]:
    ops: dict[tuple[str, str], set[str]] = {}
    for path, item in doc.items():
        if not isinstance(item, dict):
            continue
        for method, op in item.items():
            if method.lower() not in METHODS or not isinstance(op, dict):
                continue
            statuses = set(op.get("responses", {}).keys())
            ops[(path, method.lower())] = statuses
    return ops


def main() -> int:
    if len(sys.argv) != 3:
        print("usage: check_openapi_breakage.py BASE.json HEAD.json", file=sys.stderr)
        return 2
    base, head = operations(load(sys.argv[1])), operations(load(sys.argv[2]))
    broken: list[str] = []
    for (path, method), statuses in base.items():
        if (path, method) not in head:
            broken.append(f"removed operation: {method.upper()} {path}")
            continue
        gone = statuses - head[(path, method)]
        if gone:
            broken.append(f"{method.upper()} {path}: removed response status {sorted(gone)}")
    if broken:
        print("BREAKING CHANGES:")
        print("\n".join(f"  - {b}" for b in broken))
        return 1
    print(f"no breaking changes ({len(base)} operations checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
