#!/usr/bin/env python3
"""Launch the interactive report server from the host's pinned snapshot."""

import ast
import re
import sys
from pathlib import Path


def release_identity(home):
    config = home / ".config/trend-animals"
    release = ast.parse((config / "daily_release.py").read_text(encoding="utf-8"))
    values = {}
    for line in release.body:
        if not isinstance(line, ast.Assign):
            continue
        for target in line.targets:
            if not isinstance(target, ast.Name) or target.id not in {
                "PIN",
                "SERVICE_ROOT",
            }:
                continue
            node = line.value
            if (
                target.id == "SERVICE_ROOT"
                and isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "Path"
                and len(node.args) == 1
                and not node.keywords
            ):
                node = node.args[0]
            values[target.id] = ast.literal_eval(node)
    pin, service = values["PIN"], values["SERVICE_ROOT"]
    if not isinstance(pin, str) or not re.fullmatch(r"[0-9a-f]{40}", pin):
        raise ValueError("invalid release pin")
    expected = config / "skill-releases" / pin / "services/trend_v3"
    if Path(service) != expected or expected.resolve(strict=True) != expected:
        raise ValueError("release path does not match pin")
    return pin, expected


def main():
    try:
        pin, service = release_identity(Path.home().resolve(strict=True))
    except (KeyError, OSError, SyntaxError, TypeError, ValueError):
        print("互动日报发布路径或版本待核", file=sys.stderr)
        return 2
    sys.path.insert(0, str(service / "src"))
    from trend_v3.interactive_web import main as interactive_main

    return interactive_main(launch_pin=pin)


if __name__ == "__main__":
    raise SystemExit(main())
