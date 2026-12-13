# Development environments and archived source

## Workstation setup and comparison

Trend V3 is an independent package rooted at `services/trend_v3`. Its
[package manifest](../../services/trend_v3/pyproject.toml) defines the Python
requirement, build backend and development-tool pins. The
[CI workflow](../../.github/workflows/ci.yml) installs `.[dev]` from that
directory in a fresh environment. Local focused checks can use an existing
compatible environment and explicitly select the current worktree's source.

On each workstation, start in `services/trend_v3` and use the intended Python
3.12 environment to check its version, source and installed tools. For example:

```sh
PYTHONPATH=src python -c 'import sys, trend_v3; print(sys.executable, sys.version, trend_v3.__file__, sep="\n")'
python -m pip show pytest ruff
```

Substitute the actual environment's interpreter if it is outside `PATH`. Check
both machines before claiming parity. Compare the source SHA, Python version,
installed tool versions and import path. For the Mini's scheduled runtime,
verify the actual launchd and SOP interpreters and their dependencies against
the selected snapshot. The paper-entry skill describes the installed Futu SDK
required by the interactive daemon's interpreter. Follow the [Mini release
rules](../../services/trend_v3/AGENTS.md#deployment-on-mini) and the
[private daemon instructions](../../services/trend_v3/.agents/skills/trend-v3-paper-entry/SKILL.md#私网互动日报).

## Restore the archived source

The annotated `legacy-2026-12` tag identifies the [legacy source
snapshot](https://github.com/raymizzou/open_trader/tree/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d).
For read-only inspection, the SHA link identifies the exact tree. If a checkout
is needed, use a fresh isolated directory. These commands recover source only:

```sh
set -eu
expected=0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d
tag=legacy-2026-12
mkdir -p "$HOME/worktrees/open_trader"
dest=$(mktemp -d "$HOME/worktrees/open_trader/legacy-restore.XXXXXXXX")
git init -q "$dest"
git -C "$dest" fetch --no-tags git@github.com:raymizzou/open_trader.git "refs/tags/$tag:refs/tags/$tag"
test "$(git -C "$dest" rev-parse "refs/tags/$tag")" = c06b490eb8a14cef9eaa86dc00b114c1ce2e3dab
test "$(git -C "$dest" rev-parse "refs/tags/$tag^{commit}")" = "$expected"
git -C "$dest" switch --detach "$expected"
test "$(git -C "$dest" rev-parse 'HEAD^{tree}')" = 320b2e0abec9404eba1650ba51bde60f542a4019
test -z "$(git -C "$dest" status --porcelain)"
git -C "$dest" fsck --full --strict
printf 'Recovered %s at %s\n' "$expected" "$dest"
```

On Mini, the private archive includes a bundle and a checksum manifest. To
restore offline, verify the bundle against that manifest and use its absolute
path as the fetch source. Stop on any checksum, tag, commit, tree or integrity
mismatch and preserve the checkout for diagnosis. The tag name alone does
not establish identity.

Use the [archived dependency
guide](https://github.com/raymizzou/open_trader/blob/0a2fd4a6dddcbe5ce3083b7f2b87f92c612c988d/docs/operations/dependency-reproducibility.md)
for the old Python 3.12.14 and uv 0.12.19 environment, its lock, browser setup
and Docker test image. Keep the archive and isolated checkout private.
Git-tracked historical data does not establish current account, order or
authorization state. The archive excludes external runtime databases,
credentials and configuration. Any restoration of those requires a separate
scope and independent verification. See the [legacy release index](../../ops/release-deployment.md).
