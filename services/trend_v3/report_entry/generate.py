"""Bootstrap the exact pinned service; inventory is built automatically, locally."""

import argparse
import sys
from importlib import import_module
from importlib.util import find_spec
from pathlib import Path


def require_module(name, expected):
    """Reject bindings supplied by a different checkout or a startup hook."""
    try:
        spec = find_spec(name)
    except ValueError:
        spec = None
    if (
        not expected.is_file()
        or expected.resolve() != expected
        or spec is None
        or not spec.origin
        or Path(spec.origin).absolute() != expected
    ):
        raise SystemExit(f"pinned module unavailable or shadowed: {name}")


def main():
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--service-dir", type=Path, required=True)
    args, remaining = parser.parse_known_args()
    service = args.service_dir.resolve()
    source = service / "src"
    skill = service / ".agents/skills/trend-v3-daily-report"
    adapter = Path(__file__).resolve().parent
    if not (source / "trend_v3/paper_evidence.py").is_file():
        raise SystemExit("pinned service source unavailable")

    # Both the ordinary producer and the historical reader use the same release's
    # event vocabulary and collection code. These modules import each other by name.
    sys.path[:0] = [str(adapter), str(source), str(skill)]
    require_module("trend_v3", source / "trend_v3/__init__.py")
    for name in ("collection", "paper_public", "render_report"):
        require_module(name, skill / f"{name}.py")
    for name in ("build_input", "entry_groups", "html_dom"):
        require_module(name, adapter / f"{name}.py")

    if remaining and remaining[0] in {"publish-report", "favorite-targets", "held-exit-targets"}:
        require_module("trend_v3.favorite_heat", source / "trend_v3/favorite_heat.py")
        require_module("publish_report", adapter / "publish_report.py")
        publisher = import_module("publish_report")
        if remaining[0] == "held-exit-targets":
            publisher.held_exit_targets(remaining[1:])
        else:
            publisher.main(remaining[1:], operation=remaining[0])
        return

    sys.argv = [sys.argv[0], *remaining]
    import_module("build_input").main()


if __name__ == "__main__":
    main()
