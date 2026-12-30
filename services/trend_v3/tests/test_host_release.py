"""Exercise the Mini release CLI against isolated host and Git state."""

import fcntl
import hashlib
import importlib.util
import json
import os
import plistlib
import shutil
import sqlite3
import subprocess
import sys
from contextlib import ExitStack
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

HOST = Path(__file__).resolve().parents[1] / "host"
SPACE = "sp123abc"
PRIVATE_SHA = "f" * 40
TAIPEI = ZoneInfo("Asia/Taipei")


def git(repo, *argv):
    return subprocess.check_output(["git", "-C", str(repo), *argv], text=True).strip()


def commit(repo, message):
    git(repo, "add", ".")
    git(repo, "commit", "-qm", message)
    return git(repo, "rev-parse", "HEAD")


def snapshot(env, sha):
    git(env.repo, "worktree", "add", "--detach", str(env.releases / sha), sha)


def invoke_release(env, *argv, timeout=None):
    binaries = env.home.parent / "bin"
    assert env.path == str(binaries)
    assert (binaries / "launchctl").is_file()
    return subprocess.run(
        [sys.executable, str(HOST / "release.py"), "--home", str(env.home),
         "--repo", str(env.repo), *argv],
        env=os.environ | {"HOME": str(env.home), "PATH": env.path},
        text=True, capture_output=True, check=False, timeout=timeout,
    )


def run(env, *argv):
    result = invoke_release(env, *argv)
    assert result.stdout, result.stderr
    return result.returncode, json.loads(result.stdout)


def write_json(path, value):
    path.write_text(json.dumps(value))


@pytest.fixture
def mini(tmp_path, monkeypatch, request):
    home = tmp_path.resolve() / "home"
    config = home / ".config/trend-animals"
    releases = config / "skill-releases"
    state = config / "daily-state"
    releases.mkdir(parents=True)
    state.mkdir()
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.name", "Release Test")
    git(repo, "config", "user.email", "test@example.invalid")
    git(repo, "config", "commit.gpgsign", "false")
    service = repo / "services/trend_v3"
    package = service / "src/trend_v3"
    package.mkdir(parents=True)
    (service / "pyproject.toml").write_text(
        '[project]\nrequires-python = ">=3.12"\ndependencies = []\n'
    )
    (package / "__init__.py").write_text("VERSION = 1\n")
    if not getattr(request, "param", False):
        (service / "host").mkdir()
        (service / "host/daily_owner.py").write_text("# collection owner\n")
        (package / "interactive_web.py").write_text("# static reader\n")
    sha = commit(repo, "active release")
    today = datetime.now(TAIPEI).date()
    env = SimpleNamespace(
        today=today.isoformat(), history=(today - timedelta(days=12)).isoformat(),
        home=home, config=config, releases=releases, state=state, repo=repo,
        service=service, sha=sha,
        pin=config / "daily_release.py", sop=config / "daily-report-sop.md",
    )
    snapshot(env, sha)
    env.pin.write_text(
        "from pathlib import Path\n"
        f"PIN = {sha!r}\nSERVICE_ROOT = Path("
        f"{str(releases / sha / 'services/trend_v3')!r})\nSPACE_ID = {SPACE!r}\n"
    )
    env.sop.write_text(f"Use skill-releases/{sha}/services/trend_v3\n")
    env.plist = home / "Library/LaunchAgents/com.ray.trend507-daily.plist"
    env.plist.parent.mkdir(parents=True)
    env.plist.write_bytes(plistlib.dumps({
        "Label": "com.ray.trend507-daily",
        "ProgramArguments": [sys.executable, str(config / "run-daily.py")],
        "EnvironmentVariables": {"TZ": "Asia/Taipei"},
        "StartCalendarInterval": [{"Minute": 0}],
    }))
    install_fake_launchd(env)
    monkeypatch.setenv("PATH", env.path)
    return env


def test_status_reports_active_pin_sop_digests_and_inflight_blockers(mini):
    install_fake_launchd(mini)
    launcher = mini.config / "run-daily.py"
    launcher.write_bytes(b"#!/usr/bin/env python3\n")
    launcher.chmod(0o700)
    entries = {
        "deliveries": {"entries": [{"status": "pending"}]},
        "paper-handoff": {"status": "pending"},
        "host-status": {"status": "denied"},
    }
    for name, value in entries.items():
        write_json(mini.state / f"{mini.today}.{name}.json", value)
    for name in ("host-status", "paper-handoff"):
        write_json(mini.state / f"{mini.history}.{name}.json", {"status": "pending"})
    write_json(mini.state / f"{mini.history}.companion.json", {"status": "running"})
    write_json(mini.state / f"{mini.history}.replace-intent.json", {"phase": "opening"})
    write_json(mini.state / "undated.upload.json", {"manual_delivery": "pending"})

    code, report = run(mini, "status")

    assert code == 0, report
    assert report["pin"] == mini.sha
    assert report["snapshot"]["head"] == mini.sha
    assert report["snapshot"]["clean"]
    assert report["sop_ok"] is True
    assert report["host_files"]["run-daily.py"] == {
        "present": True, "mode": "0700", "size": len(launcher.read_bytes()),
        "sha256": hashlib.sha256(launcher.read_bytes()).hexdigest(),
    }
    assert report["host_files"]["daily_sync.py"] == {"present": False}
    assert mini.launch_calls() == ["print"]
    assert report["launchd"] == {"available": True, "loaded": False}
    assert {item["file"] for item in report["blockers"]} == {
        f"{mini.today}.deliveries.json", f"{mini.today}.paper-handoff.json",
        f"{mini.history}.companion.json", f"{mini.history}.replace-intent.json",
        "undated.upload.json",
    }


def test_verify_passes_clean_release_and_checks_python_import(mini):
    code, result = run(mini, "verify")

    assert code == 0, result
    expected = mini.releases / mini.sha / "services/trend_v3/src/trend_v3/__init__.py"
    assert [entry["module"] for entry in result["interpreters"]] == [str(expected)]

    expected.write_text("VERSION = 'uncommitted'\n")
    code, result = run(mini, "verify")
    assert code == 1
    assert "clean detached snapshot" in result["error"]


def test_verify_checks_sop_bindings_against_one_release_sha(mini):
    original = (
        f"skill-releases/{mini.sha}/services/trend_v3\n"
        f"open_trader@{mini.sha}\n指定的完整提交为 `{mini.sha}`\n"
        f"git -C /repo show {mini.sha}\n"
        f'report_sha="{mini.sha}"\n'
        'generate.py publish-report --release "$report_sha"\n'
    )
    mini.sop.write_text(original)
    code, result = run(mini, "verify", "--sha", mini.sha)
    assert code == 0, result

    for bad, error in (
        (original + "retired " + "a" * 40, "unexpected SHA"),
        (original.replace(f'report_sha="{mini.sha}"', f'report_sha="{PRIVATE_SHA}"'),
         "report_sha"),
        (original.replace('"$report_sha"', PRIVATE_SHA), "publish-report"),
        (original.replace("open_trader@" + mini.sha, "open_trader@" + PRIVATE_SHA),
         "open_trader@"),
        (original.replace("git -C /repo show " + mini.sha,
                          "git -C /repo show " + PRIVATE_SHA), "git -C"),
        (original.replace(f"指定的完整提交为 `{mini.sha}`",
                          f"指定的完整提交为 `{PRIVATE_SHA}`"), "specified commit"),
    ):
        mini.sop.write_text(bad)
        code, result = run(mini, "verify", "--sha", mini.sha)
        assert code == 1, result
        assert error in result["error"]


def next_release(mini):
    (mini.service / "src/trend_v3/__init__.py").write_text("VERSION = 2\n")
    return commit(mini.repo, "target release")


def tree_contents(root):
    return {
        path.relative_to(root): (
            path.stat().st_mode, path.read_bytes() if path.is_file() else None
        )
        for path in root.rglob("*")
    }


def skill_release(mini, *names):
    skills = mini.service / ".agents/skills"
    if skills.exists():
        shutil.rmtree(skills)
    for name in names:
        path = skills / name
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(f"# {name}\n")
    return commit(mini.repo, f"skills: {', '.join(names)}")


@pytest.fixture
def skill_roots(mini):
    return {
        "codex": mini.home / ".codex/skills",
        "agy": mini.home / ".gemini/config/skills",
    }


def expected_skill(mini, sha, name):
    return mini.releases / sha / "services/trend_v3/.agents/skills" / name


def assert_skill_links(mini, skill_roots, sha, *names):
    for root in skill_roots.values():
        for name in names:
            assert os.readlink(root / name) == str(expected_skill(mini, sha, name))
            assert (root / name / "SKILL.md").is_file()


def static_skill(root):
    alpha = root / "alpha"
    scripts = alpha / "scripts"
    scripts.mkdir(parents=True)
    alpha.chmod(0o750)
    scripts.chmod(0o710)
    (alpha / "SKILL.md").write_bytes(b"# original static skill\n")
    (alpha / "SKILL.md").chmod(0o640)
    (scripts / "read.sh").write_bytes(b"#!/bin/sh\n")
    (scripts / "read.sh").chmod(0o751)
    return alpha


def bind_skill_release(mini, sha):
    snapshot(mini, sha)
    for path in (mini.pin, mini.sop):
        path.write_text(path.read_text().replace(mini.sha, sha))


def test_switch_synchronizes_both_interactive_skill_roots(mini, skill_roots):
    v1 = skill_release(mini, "alpha", "beta")
    v2 = skill_release(mini, "beta", "gamma")
    codex, agy = skill_roots.values()
    static_skill(codex)
    custom = codex / "custom-user-skill"
    custom.mkdir()
    (custom / "SKILL.md").write_bytes(b"personal skill")
    before = tree_contents(mini.home), tree_contents(mini.repo)

    code, plan = run(mini, "switch", v1)

    assert code == 0, plan
    assert plan["skills"]["codex"]["alpha"]["action"] == "replace_directory"
    assert plan["skills"]["agy"]["beta"]["action"] == "create"
    assert (tree_contents(mini.home), tree_contents(mini.repo)) == before
    assert not agy.exists()
    code, applied = run(mini, "switch", v1, "--apply")
    assert code == 0, applied
    assert applied["skills"] == plan["skills"]
    assert_skill_links(mini, skill_roots, v1, "alpha", "beta")

    code, applied = run(mini, "switch", v2, "--apply")

    assert code == 0, applied
    for key, root in skill_roots.items():
        entries = applied["skills"][key]
        assert entries["alpha"]["action"] == "remove"
        assert entries["beta"]["action"] == "update"
        assert entries["gamma"]["action"] == "create"
        assert not os.path.lexists(root / "alpha")
    assert_skill_links(mini, skill_roots, v2, "beta", "gamma")
    assert not custom.is_symlink()
    assert (custom / "SKILL.md").read_bytes() == b"personal skill"
    for subcommand in ("verify", "status"):
        code, result = run(mini, subcommand)
        assert code == 0, result
        assert result["skills_ok"] is True
        assert result["managed_skills"] == ["beta", "gamma"]


def test_rollback_restores_static_and_synced_interactive_skills(mini, skill_roots):
    v0 = skill_release(mini, "alpha")
    bind_skill_release(mini, v0)
    v1 = skill_release(mini, "alpha", "beta")
    v2 = skill_release(mini, "beta", "gamma")
    codex, agy = skill_roots.values()
    alpha = static_skill(codex)
    original = alpha.stat().st_mode, tree_contents(alpha)
    code, migrated = run(mini, "switch", v1, "--apply")
    assert code == 0, migrated
    migration = Path(migrated["backup_dir"])
    manifest = json.loads((migration / "backup-manifest.json").read_text())
    spec = manifest["prior_managed_skills"]["codex"]["alpha"]
    assert spec["mode"] == "0750"
    assert spec["dirs"] == {"scripts": "0710"}
    assert spec["files"]["SKILL.md"] == {
        "mode": "0640",
        "size": len(b"# original static skill\n"),
        "sha256": hashlib.sha256(b"# original static skill\n").hexdigest(),
    }
    assert (migration / spec["backup"] / "SKILL.md").read_bytes() == (
        b"# original static skill\n"
    )
    assert manifest["prior_skills_synced"] is False
    code, switched = run(mini, "switch", v2, "--apply")
    assert code == 0, switched
    code, result = run(mini, "rollback", switched["backup_dir"], "--apply")
    assert code == 0, result
    assert result["verification"]["skills_ok"] is True
    assert_skill_links(mini, skill_roots, v1, "alpha", "beta")
    assert all(not os.path.lexists(root / "gamma") for root in skill_roots.values())

    before = tree_contents(mini.home)
    code, plan = run(mini, "rollback", str(migration))
    assert code == 0, plan
    assert plan["restore_skills"] == ["codex/alpha"]
    assert plan["remove_skills"] == ["agy/alpha", "agy/beta", "codex/beta"]
    assert tree_contents(mini.home) == before
    code, result = run(mini, "rollback", str(migration), "--apply")
    assert code == 0, result
    assert result["verification"]["skills_ok"] is None
    assert result["verification"]["skills_checked"] is False
    assert not alpha.is_symlink()
    assert (alpha.stat().st_mode, tree_contents(alpha)) == original
    assert not os.path.lexists(codex / "beta")
    assert not list(agy.iterdir())


@pytest.mark.parametrize("tamper", ["digest", "path"])
def test_rollback_rejects_tampered_interactive_skill_backup(mini, skill_roots, tamper):
    sha = skill_release(mini, "alpha")
    static_skill(skill_roots["codex"])
    code, switched = run(mini, "switch", sha, "--apply")
    assert code == 0, switched
    backup = Path(switched["backup_dir"])
    path = backup / "backup-manifest.json"
    manifest = json.loads(path.read_text())
    spec = manifest["prior_managed_skills"]["codex"]["alpha"]
    if tamper == "digest":
        (backup / spec["backup"] / "SKILL.md").write_bytes(b"tampered")
    else:
        spec["backup"] = "../outside"
        write_json(path, manifest)
    before = tree_contents(mini.home)

    code, result = run(mini, "rollback", str(backup), "--apply")

    assert code == 1, result
    expected_error = "SHA-256" if tamper == "digest" else "backup path"
    assert expected_error in result["error"]
    assert tree_contents(mini.home) == before
    assert_skill_links(mini, skill_roots, sha, "alpha")


@pytest.mark.parametrize("drift", ["directory", "wrong-sha", "missing", "stale"])
def test_verify_and_status_detect_interactive_skill_drift(mini, skill_roots, drift):
    sha = skill_release(mini, "alpha")
    bind_skill_release(mini, sha)
    for root in skill_roots.values():
        root.mkdir(parents=True)
        (root / "alpha").symlink_to(expected_skill(mini, sha, "alpha"))
    codex = skill_roots["codex"]
    alpha = codex / "alpha"
    if drift == "stale":
        (codex / "retired").symlink_to(expected_skill(mini, mini.sha, "retired"))
    else:
        alpha.unlink()
        if drift == "directory":
            static_skill(codex)
        elif drift == "wrong-sha":
            alpha.symlink_to(expected_skill(mini, mini.sha, "alpha"))

    code, result = run(mini, "verify")
    assert code == 1, result
    code, result = run(mini, "status")
    assert code == 0, result
    assert result["skills_ok"] is False
    assert ("retired" if drift == "stale" else "alpha") in result["skills_error"]


@pytest.mark.parametrize("guard", ["symlink-root", "internal-symlink", "file-slot"])
def test_switch_rejects_unsafe_interactive_skill_paths(mini, skill_roots, guard):
    sha = skill_release(mini, "alpha")
    codex = skill_roots["codex"]
    if guard == "symlink-root":
        codex.parent.mkdir()
        outside = mini.home / "other-skills"
        outside.mkdir()
        codex.symlink_to(outside)
    elif guard == "internal-symlink":
        alpha = static_skill(codex)
        (alpha / "unsafe").symlink_to(alpha / "SKILL.md")
    else:
        codex.mkdir(parents=True)
        (codex / "alpha").write_bytes(b"unmanaged file")
    before = tree_contents(mini.home)

    code, result = run(mini, "switch", sha)

    assert code == 1, result
    assert tree_contents(mini.home) == before
    assert not skill_roots["agy"].exists()


def test_prune_protects_snapshots_referenced_by_both_skill_roots(mini, skill_roots):
    pointers = {}
    for key, root in skill_roots.items():
        sha = skill_release(mini, key)
        snapshot(mini, sha)
        root.mkdir(parents=True)
        (root / key).symlink_to(expected_skill(mini, sha, key))
        pointers[key] = sha

    code, result = run(mini, "prune", "--keep", "1")

    assert code == 0, result
    for key, sha in pointers.items():
        assert sha in result["kept_shas"]
        reasons = result["protected_reasons"][sha]
        assert f"managed skill symlink ({key}/{key})" in reasons


def test_rollback_accepts_legacy_manifest_without_skill_fields(mini):
    sha = next_release(mini)
    code, switched = run(mini, "switch", sha, "--apply")
    assert code == 0, switched
    backup = Path(switched["backup_dir"])
    path = backup / "backup-manifest.json"
    manifest = json.loads(path.read_text())
    manifest.pop("prior_managed_skills", None)
    manifest.pop("prior_skills_synced", None)
    write_json(path, manifest)

    code, result = run(mini, "rollback", str(backup), "--apply")

    assert code == 0, result
    assert result["verification"]["pin"] == mini.sha
    assert result["verification"]["skills_checked"] is False


@pytest.fixture
def synced_skill_upgrade(mini, skill_roots):
    install_fake_launchd(mini)
    mini.launch_log.touch()
    mini.loaded.write_bytes(mini.plist.read_bytes())
    prior = skill_release(mini, "alpha", "beta")
    code, switched = run(mini, "switch", prior, "--apply")
    assert code == 0, switched
    assert_skill_links(mini, skill_roots, prior, "alpha", "beta")
    pin, sop = mini.pin.read_bytes(), mini.sop.read_bytes()
    target = skill_release(mini, "beta", "gamma")
    code, switched = run(mini, "switch", target, "--apply")
    assert code == 0, switched
    backup = Path(switched["backup_dir"])
    manifest_path = backup / "backup-manifest.json"
    assert json.loads(manifest_path.read_text())["prior_skills_synced"] is True
    return SimpleNamespace(
        prior=prior, target=target, backup=backup, manifest_path=manifest_path,
        pin=pin, sop=sop,
    )


def rollback_state(mini, skill_roots):
    return (
        mini.pin.read_bytes(), mini.sop.read_bytes(),
        {root: {path.name: os.readlink(path) for path in root.iterdir()}
         for root in skill_roots.values()},
        mini.loaded.read_bytes(), mini.launch_calls(),
    )


@pytest.mark.parametrize("apply", [False, True], ids=["dry-run", "apply"])
@pytest.mark.parametrize("tamper", [
    "missing-prior-skill", "wrong-prior-kind", "wrong-prior-target",
    "target-only-release-link", "extra-backup-link", "unmanaged-stale-link",
])
def test_synced_rollback_preflights_prior_skill_state(
    mini, skill_roots, synced_skill_upgrade, tamper, apply,
):
    upgrade = synced_skill_upgrade
    manifest = json.loads(upgrade.manifest_path.read_text())
    agy = manifest["prior_managed_skills"]["agy"]
    if tamper == "missing-prior-skill":
        del agy["alpha"]
    elif tamper == "wrong-prior-kind":
        agy["alpha"] = {"kind": "absent"}
    elif tamper == "wrong-prior-target":
        agy["alpha"]["target"] = str(expected_skill(mini, mini.sha, "alpha"))
    elif tamper == "target-only-release-link":
        agy["gamma"] = {
            "kind": "symlink",
            "target": str(expected_skill(mini, upgrade.target, "gamma")),
        }
    elif tamper == "extra-backup-link":
        agy["retired"] = {
            "kind": "symlink",
            "target": str(expected_skill(mini, mini.sha, "retired")),
        }
    else:
        (skill_roots["agy"] / "stray").symlink_to(
            expected_skill(mini, upgrade.prior, "beta")
        )
    write_json(upgrade.manifest_path, manifest)
    before = rollback_state(mini, skill_roots)
    flags = ["--apply"] if apply else []

    code, result = run(
        mini, "rollback", str(upgrade.backup), "--reload-launchd", *flags,
    )

    assert code == 1, result
    assert rollback_state(mini, skill_roots) == before


@pytest.mark.parametrize("apply", [False, True], ids=["dry-run", "apply"])
@pytest.mark.parametrize("outgoing", ["clean", "dirty", "missing"])
def test_synced_rollback_uses_outgoing_commit_for_skill_coverage(
    mini, skill_roots, synced_skill_upgrade, outgoing, apply,
):
    upgrade = synced_skill_upgrade
    target = mini.releases / upgrade.target
    if outgoing == "dirty":
        (target / "operator-notes").write_text("untracked\n")
    elif outgoing == "missing":
        shutil.rmtree(target)
    before = rollback_state(mini, skill_roots)
    flags = ["--apply"] if apply else []

    # The retained prior worktree can supply the commit without --repo access.
    code, result = run(
        mini, "--repo", str(mini.home / "unavailable-repo"),
        "rollback", str(upgrade.backup), "--reload-launchd", *flags,
    )

    assert code == 0, result
    assert result["prior_pin"] == upgrade.prior
    assert result["restore_skills"] == [
        "agy/alpha", "agy/beta", "codex/alpha", "codex/beta",
    ]
    assert result["remove_skills"] == ["agy/gamma", "codex/gamma"]
    if apply:
        assert mini.pin.read_bytes() == upgrade.pin
        assert mini.sop.read_bytes() == upgrade.sop
        assert result["verification"]["skills_ok"] is True
        assert_skill_links(mini, skill_roots, upgrade.prior, "alpha", "beta")
        assert all(not os.path.lexists(root / "gamma") for root in skill_roots.values())
        assert mini.launch_calls() == ["bootout", "bootstrap", "print"]
    else:
        assert rollback_state(mini, skill_roots) == before


@pytest.mark.parametrize("apply", [False, True], ids=["dry-run", "apply"])
def test_synced_rollback_rejects_dirty_prior_snapshot(
    mini, skill_roots, synced_skill_upgrade, apply,
):
    upgrade = synced_skill_upgrade
    (mini.releases / upgrade.prior / "operator-notes").write_text("untracked\n")
    before = rollback_state(mini, skill_roots)
    flags = ["--apply"] if apply else []

    code, result = run(
        mini, "rollback", str(upgrade.backup), "--reload-launchd", *flags,
    )

    assert code == 1, result
    assert f"expected a clean detached snapshot for {upgrade.prior}" in result["error"]
    assert rollback_state(mini, skill_roots) == before


@pytest.fixture
def release_cli(monkeypatch):
    monkeypatch.syspath_prepend(str(HOST))
    spec = importlib.util.spec_from_file_location(
        "release_under_test", HOST / "release.py",
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def static_migration(mini, skill_roots):
    prior = skill_release(mini, "alpha")
    bind_skill_release(mini, prior)
    target = skill_release(mini, "alpha", "beta")
    alpha = static_skill(skill_roots["codex"])
    original = alpha.stat().st_mode, tree_contents(alpha)
    code, switched = run(mini, "switch", target, "--apply")
    assert code == 0, switched
    return SimpleNamespace(
        prior=prior, target=target, alpha=alpha, original=original,
        backup=Path(switched["backup_dir"]),
    )


@pytest.mark.parametrize("interruption", ["partial-switch", "partial-rollback"])
def test_rollback_accepts_unchanged_static_skill_after_interruption(
    mini, skill_roots, static_migration, interruption,
):
    migration = static_migration
    migration.alpha.unlink()
    alpha = static_skill(skill_roots["codex"])
    inode = alpha.stat().st_ino
    if interruption == "partial-switch":
        shutil.copy2(migration.backup / mini.pin.name, mini.pin)
        assert migration.target in mini.sop.read_text()
    else:
        shutil.copy2(migration.backup / mini.sop.name, mini.sop)
        assert migration.target in mini.pin.read_text()
    for root in skill_roots.values():
        for path in root.iterdir():
            if path.is_symlink():
                path.unlink()

    code, result = run(mini, "rollback", str(migration.backup), "--apply")

    assert code == 0, result
    assert result["verification"]["pin"] == migration.prior
    assert mini.sop.read_bytes() == (migration.backup / mini.sop.name).read_bytes()
    assert not alpha.is_symlink()
    assert (alpha.stat().st_mode, tree_contents(alpha)) == migration.original
    assert alpha.stat().st_ino == inode
    assert not os.path.lexists(skill_roots["codex"] / "beta")
    assert not list(skill_roots["agy"].iterdir())


def test_rollback_still_rejects_divergent_static_skill(
    mini, skill_roots, static_migration,
):
    migration = static_migration
    migration.alpha.unlink()
    alpha = static_skill(skill_roots["codex"])
    (alpha / "SKILL.md").write_bytes(b"new personal edits\n")
    before = tree_contents(mini.home)

    code, result = run(mini, "rollback", str(migration.backup), "--apply")

    assert code == 1, result
    assert "SHA-256" in result["error"]
    assert tree_contents(mini.home) == before


@pytest.mark.parametrize(
    "tamper",
    ["missing-root", "missing-skill", "missing-flag", "missing-map", "string-flag",
     "foreign-entry", "wrong-target-name"],
)
def test_rollback_rejects_incomplete_or_foreign_managed_skills(
    mini, skill_roots, static_migration, tamper,
):
    migration = static_migration
    path = migration.backup / "backup-manifest.json"
    manifest = json.loads(path.read_text())
    saved = manifest["prior_managed_skills"]
    if tamper == "missing-root":
        del saved["agy"]
    elif tamper == "missing-skill":
        del saved["codex"]["beta"]
    elif tamper == "missing-flag":
        del manifest["prior_skills_synced"]
    elif tamper == "missing-map":
        del manifest["prior_managed_skills"]
    elif tamper == "string-flag":
        manifest["prior_skills_synced"] = ""
    elif tamper == "foreign-entry":
        saved["codex"]["personal"] = {"kind": "absent"}
    else:
        saved["codex"]["personal"] = {
            "kind": "symlink",
            "target": str(expected_skill(mini, migration.prior, "alpha")),
        }
    personal = skill_roots["codex"] / "personal"
    personal.symlink_to(mini.sop)
    write_json(path, manifest)
    before = tree_contents(mini.home)

    code, result = run(mini, "rollback", str(migration.backup), "--apply")

    assert code == 1, result
    assert tree_contents(mini.home) == before
    assert os.readlink(personal) == str(mini.sop)
    assert_skill_links(mini, skill_roots, migration.target, "alpha", "beta")


def test_skill_link_staging_survives_abandoned_stage(
    mini, skill_roots, release_cli, monkeypatch,
):
    sha = skill_release(mini, "alpha")
    code, switched = run(mini, "switch", sha, "--apply")
    assert code == 0, switched
    root = skill_roots["codex"]
    dst = root / "alpha"
    target = os.readlink(dst)
    actual_replace = os.replace
    staged = []

    def record_stage(pending, destination):
        staged.append((Path(pending), Path(pending).parent.stat().st_mode & 0o777))
        return actual_replace(pending, destination)

    monkeypatch.setattr(release_cli.os, "replace", record_stage)
    release_cli.replace_skill_link(dst, target)
    (pending, mode), = staged
    assert pending.parent.parent == root
    assert pending.parent.name.startswith(".release-stage-")
    assert mode == 0o700
    assert not pending.parent.exists()
    pending.parent.mkdir(mode=0o700)
    pending.symlink_to(target)

    for argv in (("switch", sha), ("verify",)):
        code, result = run(mini, *argv)
        assert code == 0, result
    assert pending.is_symlink()


def test_displaced_static_skill_keeps_late_edit(
    mini, skill_roots, release_cli, monkeypatch,
):
    root = skill_roots["codex"]
    alpha = static_skill(root)
    spec = release_cli.inspect_skill_directory(alpha)
    real_rename = os.rename
    changed = b"late edit after backup\n"
    displaced = []

    def rename_then_edit(src, dst):
        real_rename(src, dst)
        displaced.append(Path(dst))
        (Path(dst) / "SKILL.md").write_bytes(changed)

    monkeypatch.setattr(release_cli.os, "rename", rename_then_edit)
    expected = expected_skill(mini, mini.sha, "alpha")

    with pytest.raises(release_cli.ReleaseError, match="preserved at") as error:
        release_cli.replace_skill_link(alpha, str(expected), directory_spec=spec)

    original, = displaced
    assert str(original) in str(error.value)
    assert original.name.startswith(".release-replaced-alpha-")
    assert (original / "SKILL.md").read_bytes() == changed
    assert original.stat().st_mode & 0o777 == 0o750
    assert (original / "scripts").stat().st_mode & 0o777 == 0o710
    assert os.readlink(alpha) == str(expected)


def test_switch_rejects_case_only_skill_collision(
    mini, skill_roots, release_cli, monkeypatch, capsys,
):
    target = skill_release(mini, "alpha")
    root = skill_roots["codex"]
    personal, managed = root / "Alpha", root / "alpha"
    personal.mkdir(parents=True)
    before = tree_contents(mini.home)
    if not managed.exists():
        # Simulate the case-folded lookup while iteration keeps the actual spelling.
        real_lstat, real_iterdir = Path.lstat, Path.iterdir

        def case_lstat(path):
            return real_lstat(personal if path == managed else path)

        def case_iterdir(path):
            return real_iterdir(personal if path == managed else path)

        monkeypatch.setattr(Path, "lstat", case_lstat)
        monkeypatch.setattr(Path, "iterdir", case_iterdir)

    code = release_cli.main([
        "--home", str(mini.home), "--repo", str(mini.repo), "switch", target,
    ])

    result = json.loads(capsys.readouterr().out)
    assert code == 1, result
    assert "case-only skill name collision" in result["error"]
    assert tree_contents(mini.home) == before


@pytest.mark.parametrize("missing", ["snapshot", "service"])
def test_status_rejects_missing_skill_snapshot_directory(mini, missing):
    directory = mini.releases / mini.sha
    if missing == "service":
        directory /= "services/trend_v3"
    shutil.rmtree(directory)
    install_fake_launchd(mini)

    code, result = run(mini, "status")

    assert code == 0, result
    assert result["skills_ok"] is False
    assert result["skills_error"]


def test_dry_run_rejects_tracked_symlink_skill_parent(mini, skill_roots):
    sha = skill_release(mini, "alpha")
    code, switched = run(mini, "switch", sha, "--apply")
    assert code == 0, switched
    parent = mini.service / ".agents"
    shutil.rmtree(parent)
    parent.symlink_to("src")
    target = commit(mini.repo, "symlinked skill parent")
    before = tree_contents(mini.home)

    code, result = run(mini, "switch", target)

    assert code == 1, result
    assert ".agents" in result["error"]
    assert tree_contents(mini.home) == before
    assert_skill_links(mini, skill_roots, sha, "alpha")


def test_switch_dry_run_makes_zero_writes(mini):
    target = next_release(mini)
    before = tree_contents(mini.home)

    code, plan = run(mini, "switch", target)

    assert code == 0, plan
    assert plan["dry_run"] is True
    assert plan["checkout"] == [
        "git", "-C", str(mini.repo), "worktree", "add", "--detach",
        str(mini.releases / target), target,
    ]
    assert set(plan["files"]) == {"daily_release.py", "daily-report-sop.md"}
    assert plan["runtime"]["import_probe"] == "checkout pending"
    assert tree_contents(mini.home) == before


def test_switch_apply_updates_pin_sop_and_writes_verified_backup(mini):
    target = next_release(mini)
    entry_dir = "services/trend_v3/report_entry"
    mini.sop.write_text(
        mini.sop.read_text() + f"skill-releases/{mini.sha}/{entry_dir}\n"
    )
    originals = {path.name: path.read_bytes() for path in (mini.pin, mini.sop)}
    mini.pin.chmod(0o600)
    mini.sop.chmod(0o600)

    code, result = run(mini, "switch", target, "--apply")

    assert code == 0, result
    path = mini.releases / target
    assert git(path, "rev-parse", "HEAD") == target
    assert git(path, "rev-parse", "--abbrev-ref", "HEAD") == "HEAD"
    assert git(path, "status", "--porcelain") == ""
    assert f"PIN = '{target}'" in mini.pin.read_text()
    assert mini.sha not in mini.sop.read_text()
    assert target in mini.sop.read_text()
    assert f"skill-releases/{target}/{entry_dir}" in mini.sop.read_text()

    backup = Path(result["backup_dir"])
    assert backup.parent == mini.config / "release-backups"
    assert backup.name.startswith(f"pre-{target[:12]}-")
    assert backup.stat().st_mode & 0o777 == 0o700
    manifest = json.loads((backup / "backup-manifest.json").read_text())
    assert (manifest["prior_pin"], manifest["target_pin"]) == (mini.sha, target)
    assert not manifest["launchd_reloaded"]
    for filename, data in originals.items():
        assert manifest["prior_changed_files"][filename]["present"] is True
        assert manifest["prior_changed_files"][filename]["sha256"] == (
            hashlib.sha256(data).hexdigest()
        )
        assert (backup / filename).read_bytes() == data
        assert (mini.config / filename).stat().st_mode & 0o777 == 0o600
    assert result["verification"]["pin"] == target


def install_fake_launchd(mini):
    if hasattr(mini, "launch_log"):
        return
    binaries = mini.home.parent / "bin"
    binaries.mkdir()
    for name, executable in (
        ("git", shutil.which("git")),
        ("python3", sys.executable),
        ("sh", shutil.which("sh")),
    ):
        assert executable is not None
        (binaries / name).symlink_to(executable)
    mini.path = str(binaries)
    mini.launch_log = mini.home.parent / "launch.log"
    mini.loaded = mini.home.parent / "loaded.plist"
    mini.launch_calls = lambda: mini.launch_log.read_text().splitlines()
    launchctl = binaries / "launchctl"
    launchctl.write_text(f"#!{sys.executable}\n" + r'''
import plistlib
import sys
from pathlib import Path

verb, target, *args = sys.argv[1:]
root = Path(__file__).resolve().parents[1]
with (root / "launch.log").open("a") as log:
    print(verb, file=log)
with (root / "launch-targets.log").open("a") as log:
    pin = root / "home/.config/trend-animals/daily_release.py"
    binding = pin.read_text().splitlines()[1] if pin.is_file() else "PIN missing"
    print(verb, target, binding, file=log)
sync = target.endswith("/com.ray.trend507-sync") or (
    verb == "bootstrap" and Path(args[0]).stem == "com.ray.trend507-sync"
)
loaded = root / ("loaded-sync.plist" if sync else "loaded.plist")
if verb == "bootout":
    loaded.unlink(missing_ok=True)
elif verb == "bootstrap":
    failure = root / ("fail-sync-bootstrap-once" if sync else "fail-bootstrap-once")
    if failure.exists():
        failure.unlink()
        print("simulated bootstrap failure", file=sys.stderr)
        sys.exit(1)
    loaded.write_bytes(Path(args[0]).read_bytes())
elif verb == "print":
    if not loaded.exists():
        print("Could not find service", file=sys.stderr)
        sys.exit(113)
    job = plistlib.loads(loaded.read_bytes())
    if (root / "mismatched-readback").exists():
        job.pop("StartInterval", None)
    print(f"{target} = {{")
    print("  arguments = {")
    print(*job["ProgramArguments"], sep="\n")
    print("  }\n  environment = {")
    print(f'    TZ => {job["EnvironmentVariables"]["TZ"]}')
    print("  }")
    for entry in job["StartCalendarInterval"]:
        print("  stream = com.apple.launchd.calendarinterval\n  descriptor = {")
        for key, value in entry.items():
            print(f'    "{key}" => {value}')
        print("  }")
    if "StartInterval" in job:
        print(f'  run interval = {job["StartInterval"]} seconds')
    loaded_trigger = root / "loaded-trigger-output"
    if loaded_trigger.exists():
        print(loaded_trigger.read_text().rstrip())
    print("}")
else:
    sys.exit(99)
''')
    plutil = binaries / "plutil"
    plutil.write_text(
        f"#!{sys.executable}\nimport plistlib, sys\nfrom pathlib import Path\n"
        'assert sys.argv[1] == "-lint"\n'
        "plistlib.loads(Path(sys.argv[-1]).read_bytes())\n"
    )
    launchctl.chmod(0o700)
    plutil.chmod(0o700)


@pytest.mark.parametrize("mini", [True], indirect=True)
def test_rollback_fails_when_isolated_launchctl_is_not_executable(mini):
    binaries = mini.home.parent / "bin"
    # Never exercise the missing executable with a host search path.
    assert mini.path == str(binaries)
    version = host_upgrade(mini)
    code, switched = run(mini, "switch", version, "--sync-host", "--apply")
    assert code == 0, switched
    backup = Path(switched["backup_dir"])
    before = mini.pin.read_bytes()
    calls = mini.launch_calls() if mini.launch_log.exists() else []
    (binaries / "launchctl").chmod(0o600)

    code, failure = run(mini, "rollback", str(backup), "--apply")

    assert code == 1
    assert "launchctl" in failure["error"]
    assert (mini.launch_calls() if mini.launch_log.exists() else []) == calls
    assert mini.pin.read_bytes() == before


def host_upgrade(mini, *, lifecycle=False, publisher=False):
    install_fake_launchd(mini)
    launcher = mini.config / "run-daily.py"
    launcher.write_text(f"#!{sys.executable}\nSPACE_ID = {SPACE!r}\n")
    launcher.chmod(0o700)
    argv = [str(launcher)]
    plist = plistlib.loads(mini.plist.read_bytes())
    plist["ProgramArguments"] = argv
    plist["StartCalendarInterval"] = [{"Minute": 0}, {"Hour": 8, "Minute": 30}]
    plist["StartInterval"] = 120
    mini.plist.write_bytes(plistlib.dumps(plist))
    mini.plist.chmod(0o600)
    mini.loaded.write_bytes(mini.plist.read_bytes())
    target_host = mini.service / "host"
    target_host.mkdir(exist_ok=True)
    prepare = (HOST / "prepare.py").read_text()
    if lifecycle:
        fixture = (
            "def destination(home, report):\n"
            "    cloud = home/'Library/Mobile Documents/"
            "com~apple~CloudDocs/trend_v3'/report.name\n"
            "    return cloud\n"
        ).encode()
        (mini.config / "daily_lifecycle.py").write_bytes(fixture)
        digest = hashlib.sha256(fixture).hexdigest()
        baseline = "3bbb8a9123e1698d50930c095defa34233bb5356826aaf772c1b9559333b798f"
        assert prepare.count(baseline) == 1
        prepare = prepare.replace(baseline, digest)
    (target_host / "prepare.py").write_text(prepare)
    for name in (
        "daily_sync.py", "daily_host.py", "daily_paper.py", "daily_owner.py",
        "daily_wechat_probe.py",
    ):
        (target_host / name).write_text(f"# target {name}\n")
    if publisher:
        (target_host / "daily_publisher.py").write_text("# target daily_publisher.py\n")
    (target_host / "run-daily.py").write_text(
        f"#!{sys.executable}\nfrom daily_release import SPACE_ID\n"
    )
    return next_release(mini)


def write_snapshot_entry(mini, contents=b"# synthetic report entry\n"):
    entry = mini.service / "report_entry/generate.py"
    entry.parent.mkdir(exist_ok=True)
    entry.write_bytes(contents)


def test_switch_installs_approved_sop_file_and_backs_up_original(
    mini, monkeypatch, release_cli, capsys,
):
    write_snapshot_entry(mini)
    target = host_upgrade(mini, publisher=True)
    snapshot(mini, target)
    (mini.config / "daily_publisher.py").write_bytes(b"# installed publisher\n")
    mini.pin.write_text(mini.pin.read_text() + f"PRIVATE_ENTRY_PIN = {PRIVATE_SHA!r}\n")
    mini.sop.write_text(
        mini.sop.read_text()
        + f"reader version {PRIVATE_SHA}\n"
        + f"private-entry-releases/{PRIVATE_SHA}/generate.py\n"
        + "Read PRIVATE_ENTRY_PIN from daily_release.py.\n"
    )
    originals = {path.name: path.read_bytes() for path in (mini.sop, mini.pin)}
    body = mini.home.parent / "approved-sop.md"
    body.write_bytes(
        (
            f"Use skill-releases/{target}/services/trend_v3.\r\n"
            f"open_trader@{target}\r"
            f"git -C . show {target}\n"
            f'report_sha="{target}"\r\n'
            'generate.py publish-report \\\r\n  --release "$report_sha"\r\n'
        ).encode()
    )
    monkeypatch.setattr(release_cli, "require_no_boot_writer", lambda *_a, **_kw: None)
    argv = ["--home", str(mini.home), "--repo", str(mini.repo), "switch", target,
            "--sop-file", str(body)]
    before = tree_contents(mini.home)
    code = release_cli.main(argv)
    preview = json.loads(capsys.readouterr().out)
    assert code == 0, preview
    assert preview["dry_run"] is True
    assert "daily-report-sop.md" in preview["files"]
    assert tree_contents(mini.home) == before

    code = release_cli.main([*argv, "--apply"])
    applied = json.loads(capsys.readouterr().out)
    assert code == 0, applied
    assert applied["verification"]["pin"] == target
    assert applied["files"] == preview["files"]
    assert mini.sop.read_bytes() == body.read_bytes()
    assert "PRIVATE_ENTRY_PIN" not in mini.pin.read_text()
    backup = Path(applied["backup_dir"])
    manifest = json.loads((backup / "backup-manifest.json").read_bytes())
    for name, data in originals.items():
        assert (backup / name).read_bytes() == data
        assert manifest["prior_changed_files"][name]["sha256"] == (
            hashlib.sha256(data).hexdigest()
        )


@pytest.mark.parametrize("force", [False, True], ids=["ordinary", "force"])
@pytest.mark.parametrize("apply", [False, True], ids=["preview", "apply"])
@pytest.mark.parametrize(
    "problem", ["wrong_snapshot", "prior_sha_in_prose", "crlf_release"],
)
def test_switch_rejects_invalid_sop_file_without_writes(
    mini, force, apply, problem, release_cli, monkeypatch, capsys,
):
    target = next_release(mini)
    binding = f"Use skill-releases/{target}/services/trend_v3."
    body = mini.home.parent / "wrong-sop.md"
    if problem == "wrong_snapshot":
        body.write_bytes(mini.sop.read_bytes())
        expected = "SOP skill-releases bindings do not match"
    elif problem == "prior_sha_in_prose":
        body.write_bytes(f"{binding}\n旧版本为{mini.sha}的快照。\n".encode())
        expected = "SOP still contains the prior SHA"
    else:
        body.write_bytes(
            (
                f"{binding}\r\n"
                f'report_sha="{target}"\r\n'
                'generate.py publish-report \\\r\n  --release "$wrong_var"\r\n'
            ).encode()
        )
        expected = "SOP publish-report --release mismatch"
    before = tree_contents(mini.home)
    monkeypatch.setattr(release_cli, "require_no_boot_writer", lambda *_a, **_kw: None)
    args = ["--home", str(mini.home), "--repo", str(mini.repo), "switch", target,
            "--sop-file", str(body)]
    if apply:
        args.append("--apply")
    if force:
        args.append("--force")

    code = release_cli.main(args)
    result = json.loads(capsys.readouterr().out)

    assert code == 1, result
    assert expected in result["error"]
    assert tree_contents(mini.home) == before
    assert not (mini.config / ".release.lock").exists()
    assert not (mini.releases / target).exists()


def test_switch_rejects_private_entry_pin_option(mini):
    target = next_release(mini)
    before = tree_contents(mini.home)

    code, report = run(
        mini, "switch", target, "--private-entry-pin", PRIVATE_SHA, "--apply",
    )

    assert code == 1, report
    assert "unrecognized arguments: --private-entry-pin" in report["error"]
    assert tree_contents(mini.home) == before


@pytest.mark.parametrize(
    "problem", ["current_sha", "other_sha", "bare_path", "missing"],
)
def test_verify_rejects_private_entry_refs_and_missing_report_entry(mini, problem):
    if problem == "missing":
        private = mini.config / "private-entry-releases" / PRIVATE_SHA / "generate.py"
        private.parent.mkdir(parents=True)
        private.write_bytes(b"# prior private entry\n")
        target = host_upgrade(mini, publisher=True)
        bind_skill_release(mini, target)
        mini.pin.write_text(
            mini.pin.read_text() + f"PRIVATE_ENTRY_PIN = {PRIVATE_SHA!r}\n",
        )
        for source in (mini.service / "host").glob("*.py"):
            (mini.config / source.name).write_bytes(source.read_bytes())
        expected = "report_entry/generate.py"
    else:
        suffix = {"current_sha": f"{mini.sha}/generate.py",
                  "other_sha": f"{PRIVATE_SHA}/generate.py", "bare_path": ""}[problem]
        mini.sop.write_text(mini.sop.read_text() + f"private-entry-releases/{suffix}\n")
        expected = "private-entry-releases"
    before = tree_contents(mini.home)

    code, result = run(mini, "verify")

    assert code == 1, result
    assert expected in result["error"]
    assert tree_contents(mini.home) == before


def test_post_move_switch_and_rollback_follow_one_sha(
    mini, release_cli, monkeypatch, capsys,
):
    first_bytes = b"# synthetic entry for version X\n"
    second_bytes = b"# synthetic entry for version Y\n"
    assert first_bytes != second_bytes
    write_snapshot_entry(mini, first_bytes)
    first = host_upgrade(mini, publisher=True)
    monkeypatch.setattr(release_cli, "require_no_boot_writer", lambda *_a, **_kw: None)
    argv = ["--home", str(mini.home), "--repo", str(mini.repo)]

    def invoke(*args):
        code = release_cli.main([*argv, *args])
        result = json.loads(capsys.readouterr().out)
        assert code == 0, result
        return result

    def check_entry(sha, contents):
        verified = invoke("verify", "--sha", sha)
        assert verified["pin"] == sha
        assert verified["sop_ok"] is True
        service = Path(verified["service_root"])
        assert service == mini.releases / sha / "services/trend_v3"
        assert (service / "report_entry/generate.py").read_bytes() == contents
        assert "PRIVATE_ENTRY_PIN" not in mini.pin.read_text()

    invoke("switch", first, "--apply")
    check_entry(first, first_bytes)
    first_sop = mini.sop.read_bytes()
    write_snapshot_entry(mini, second_bytes)
    second = commit(mini.repo, "second report entry release")
    applied = invoke("switch", second, "--apply")
    check_entry(second, second_bytes)
    assert mini.sop.read_bytes() == first_sop.replace(first.encode(), second.encode())
    invoke("rollback", applied["backup_dir"], "--apply")
    check_entry(first, first_bytes)
    assert mini.sop.read_bytes() == first_sop


@pytest.mark.parametrize("loaded", [False, True])
def test_publisher_switch_and_rollback_restore_sync_state(
    mini, release_cli, monkeypatch, capsys, loaded,
):
    write_snapshot_entry(mini)
    target = host_upgrade(mini, publisher=True)
    sync_plist = mini.plist.with_name("com.ray.trend507-sync.plist")
    sync_plist.write_bytes(mini.plist.read_bytes())
    loaded_sync = mini.home.parent / "loaded-sync.plist"
    if loaded:
        loaded_sync.write_bytes(sync_plist.read_bytes())
    pin_before = mini.pin.read_bytes()
    sop_before = mini.sop.read_bytes()
    phases = []
    pending = (
        mini.home / ".local/share/trend-animals/reports/_evidence"
        / mini.today / "publication-pending.json"
    )
    pending.parent.mkdir(parents=True)
    pending.write_bytes(b"unresolved")

    def check_writers(home, *, other_writers):
        assert home == mini.home and other_writers
        assert not loaded_sync.exists()
        phases.append(mini.pin.read_bytes())

    monkeypatch.setattr(release_cli, "require_no_boot_writer", check_writers)

    def invoke(*args):
        code = release_cli.main(
            ["--home", str(mini.home), "--repo", str(mini.repo), *args],
        )
        return code, json.loads(capsys.readouterr().out)

    switch = ("switch", target, "--apply")
    code, blocked = invoke(*switch)
    assert code == 1 and "publication-pending.json" in blocked["error"], blocked
    assert pending.read_bytes() == b"unresolved"
    assert not (mini.config / "release-backups").exists()
    assert mini.pin.read_bytes() == pin_before
    assert loaded_sync.exists() == loaded
    pending.unlink()

    failure = mini.home.parent / "fail-sync-bootstrap-once"
    if loaded:
        failure.touch()
        code, failed = invoke(*switch)
        assert code == 1 and "simulated bootstrap failure" in failed["error"], failed
        assert mini.pin.read_bytes() == pin_before
        assert mini.sop.read_bytes() == sop_before
        assert loaded_sync.exists()
        assert not (mini.config / "daily_publisher.py").exists()

    code, switched = invoke(*switch)
    assert code == 0, switched
    assert "private_entry_pin" not in switched["verification"]
    assert "PRIVATE_ENTRY_PIN" not in mini.pin.read_text()
    service = mini.releases / target / "services/trend_v3"
    assert (service / "report_entry/generate.py").is_file()
    assert switched["sync_loaded"] is loaded
    assert (mini.config / "daily_publisher.py").is_file()
    assert loaded_sync.exists() == loaded
    pin_after = mini.pin.read_bytes()
    rollback = ("rollback", switched["backup_dir"], "--apply")
    pending.write_bytes(b"unresolved")
    code, blocked = invoke(*rollback)
    assert code == 1 and "publication-pending.json" in blocked["error"], blocked
    assert pending.read_bytes() == b"unresolved"
    assert mini.pin.read_bytes() == pin_after
    assert loaded_sync.exists() == loaded
    pending.unlink()
    if loaded:
        failure.touch()
        code, failed = invoke(*rollback)
        assert code == 1 and "simulated bootstrap failure" in failed["error"], failed
        assert mini.pin.read_bytes() == pin_after
        assert (mini.config / "daily_publisher.py").is_file()
        assert loaded_sync.exists()
        assert release_cli.latest_backup(mini.home) == Path(switched["backup_dir"])
    code, rolled = invoke("rollback", "--apply")
    assert code == 0, rolled
    assert mini.pin.read_bytes() == pin_before
    assert mini.sop.read_bytes() == sop_before
    assert not (mini.config / "daily_publisher.py").exists()
    assert loaded_sync.exists() == loaded
    assert phases == [pin_before, pin_before] + [pin_before] * loaded + [
        pin_after, pin_after,
    ] + [pin_after] * loaded


@pytest.mark.parametrize("loaded", [False, True])
def test_interrupted_publisher_switch_and_rollback_recover_sync(
    mini, release_cli, monkeypatch, capsys, loaded,
):
    write_snapshot_entry(mini)
    target = host_upgrade(mini, publisher=True)
    sync_plist = mini.plist.with_name("com.ray.trend507-sync.plist")
    sync_plist.write_bytes(mini.plist.read_bytes())
    loaded_sync = mini.home.parent / "loaded-sync.plist"
    if loaded:
        loaded_sync.write_bytes(sync_plist.read_bytes())
    monkeypatch.setattr(release_cli, "require_no_boot_writer", lambda *_, **__: None)
    argv = ["--home", str(mini.home), "--repo", str(mini.repo)]
    backup_release = release_cli.backup_release

    def interrupt_after_backup(*args, **kwargs):
        backup, manifest = backup_release(*args, **kwargs)
        assert not loaded_sync.exists()
        assert manifest["prior_sync_loaded"] is loaded
        raise KeyboardInterrupt

    with monkeypatch.context() as interrupted:
        interrupted.setattr(release_cli, "backup_release", interrupt_after_backup)
        with pytest.raises(KeyboardInterrupt):
            release_cli.main([
                *argv, "switch", target, "--apply",
            ])
    rollback = [*argv, "rollback", "--apply"]
    with monkeypatch.context() as interrupted:
        def stop_before_sync_restart(*args, **kwargs):
            raise KeyboardInterrupt

        interrupted.setattr(release_cli, "verify", stop_before_sync_restart)
        with pytest.raises(KeyboardInterrupt):
            release_cli.main(rollback)
    assert not loaded_sync.exists()
    assert release_cli.main(rollback) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["sync_loaded"] is loaded
    assert loaded_sync.exists() is loaded


@pytest.mark.parametrize(("force", "outcome"), [
    (False, "sent"),
    (True, "failed"),
    (True, "timeout"),
    (False, "sync-failed"),
])
def test_publisher_switch_reopens_only_after_verification_and_sync_restart(
    mini, release_cli, monkeypatch, capsys, force, outcome,
):
    write_snapshot_entry(mini)
    initial = host_upgrade(mini, publisher=True)
    sync_plist = mini.plist.with_name("com.ray.trend507-sync.plist")
    sync_plist.write_bytes(mini.plist.read_bytes())
    loaded_sync = mini.home.parent / "loaded-sync.plist"
    loaded_sync.write_bytes(sync_plist.read_bytes())
    monkeypatch.setattr(release_cli, "require_no_boot_writer", lambda *_, **__: None)
    argv = ["--home", str(mini.home), "--repo", str(mini.repo)]
    flags = ["--apply"]
    first = [*argv, "switch", initial, *flags]

    assert release_cli.main([*first, "--reopen-tab"]) == 1
    rejected = json.loads(capsys.readouterr().out)
    assert "idle window before 16:00" in rejected["error"]
    assert not (mini.config / "daily_publisher.py").exists()
    assert loaded_sync.is_file()
    assert release_cli.main(first) == 0
    capsys.readouterr()

    publisher = mini.config / "daily_publisher.py"
    snapshot_sources = mini.service / "host"
    old_files = {
        name: (mini.config / name).read_bytes() for name in release_cli.HOST_SOURCES
    }
    (snapshot_sources / "daily_publisher.py").write_text("# updated publisher\n")
    (snapshot_sources / "run-daily.py").write_text(
        f"#!{sys.executable}\nfrom daily_release import SPACE_ID\n# updated launcher\n"
    )
    target = commit(mini.repo, "second Publisher release")
    verified = []
    reopen_attempts = []
    verify, command = release_cli.verify, release_cli.command

    def track_verify(*args, **kwargs):
        receipt = verify(*args, **kwargs)
        verified.append(receipt["pin"])
        return receipt

    def run_command(*args, **kwargs):
        if args[1:2] != (str(mini.config / "run-daily.py"),):
            return command(*args, **kwargs)
        reopen_attempts.append(args)
        assert verified == [target]
        assert loaded_sync.read_bytes() == sync_plist.read_bytes()
        assert f"PIN = {target!r}" in mini.pin.read_text()
        assert publisher.read_text() == "# updated publisher\n"
        assert ("--force" in args) is force
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(
                args, kwargs["timeout"], output=b"partial launcher output",
                stderr=b"launcher diagnostic",
            )
        complete = outcome == "sent"
        return subprocess.CompletedProcess(
            args, 0 if complete else 7,
            stdout=json.dumps({
                "complete": complete, "old_tab_closed": complete,
                "hourly_delivery": outcome, "message": "launcher result",
            }),
            stderr="" if complete else "launcher diagnostic",
        )

    monkeypatch.setattr(release_cli, "verify", track_verify)
    monkeypatch.setattr(release_cli, "command", run_command)
    if outcome == "sync-failed":
        (mini.home.parent / "fail-sync-bootstrap-once").touch()
    switch = [*argv, "switch", target, *flags, "--reopen-tab"]
    if force:
        switch.append("--force")
    assert release_cli.main(switch) == int(outcome != "sent")
    result = json.loads(capsys.readouterr().out)
    assert Path(result["backup_dir"]).is_dir()
    assert loaded_sync.read_bytes() == sync_plist.read_bytes()
    if outcome == "sync-failed":
        assert not reopen_attempts
        assert not result.get("switched")
        assert "simulated bootstrap failure" in result["error"]
        assert f"PIN = {initial!r}" in mini.pin.read_text()
        assert {
            name: (mini.config / name).read_bytes() for name in old_files
        } == old_files
        return
    assert len(reopen_attempts) == 1
    assert result["switched"] is True
    assert result["verification"]["pin"] == target
    assert f"PIN = {target!r}" in mini.pin.read_text()
    assert all(
        (mini.config / name).read_bytes() == (snapshot_sources / name).read_bytes()
        for name in old_files
    )
    reopen = result["reopen_tab"]
    if outcome == "timeout":
        assert reopen["stdout"] == "partial launcher output"
        assert reopen["stderr"] == "launcher diagnostic"
        assert reopen["hourly_delivery"] == "unknown"
    elif outcome == "failed":
        assert reopen["stderr"] == "launcher diagnostic"
        assert "launcher result" in reopen["stdout"]


@pytest.mark.parametrize("mini", [True], indirect=True)
@pytest.mark.parametrize(
    ("trigger", "old_bytes"),
    [
        ("--sync-host", b"# installed legacy script\n"),
        ("--with-lifecycle", None),
        ("--with-schedule", b"# restored from a historical backup\n"),
    ],
)
def test_switch_retires_daily_handoff_installs_daily_owner_and_rollback_stops_all_legacy_services(  # noqa: E501
    mini, trigger, old_bytes,
):
    target = host_upgrade(mini, lifecycle=trigger == "--with-lifecycle")
    retired = mini.config / "daily_handoff.py"
    owner = mini.config / "daily_owner.py"
    if old_bytes is not None:
        retired.write_bytes(old_bytes)
        retired.chmod(0o640)
    notice = mini.state / f"{mini.today}.paper-handoff.json"
    journal = mini.state / f"{mini.today}.paper-handoff-sends.json"
    sent = {"status": "requested", "request_outcome": "sent"}
    unknown = sent | {"request_outcome": "unknown"}
    write_json(notice, sent)
    write_json(journal, {"v01:execution": unknown})

    # The persisted send journal is authoritative even when its notice is stale.
    code, blocked = run(mini, "switch", target, trigger)
    assert code == 1, blocked
    assert "paper-handoff-sends" in json.dumps(blocked)
    assert json.loads(journal.read_bytes()) == {"v01:execution": unknown}
    write_json(journal, {"v01:execution": sent})
    evidence = {path: path.read_bytes() for path in (notice, journal)}

    code, candidate = run(mini, "switch", target, trigger)
    assert code == 0, candidate
    assert candidate["retired_files"] == [retired.name]
    assert owner.name in candidate["files"]
    assert retired.exists() == (old_bytes is not None)

    code, applied = run(mini, "switch", target, trigger, "--apply")
    assert code == 0, applied
    assert not retired.exists()
    assert owner.read_bytes() == b"# target daily_owner.py\n"
    backup = Path(applied["backup_dir"])
    manifest = json.loads((backup / "backup-manifest.json").read_bytes())
    assert retired.name not in manifest["unchanged_baseline"]
    prior = manifest["prior_changed_files"][retired.name]
    assert prior["present"] == (old_bytes is not None)
    if old_bytes is not None:
        assert (backup / retired.name).read_bytes() == old_bytes
        assert prior["mode"] == "0640"
        assert prior["sha256"] == hashlib.sha256(old_bytes).hexdigest()

    code, rolled_back = run(mini, "rollback", "--reload-launchd", "--apply")
    assert code == 0, rolled_back
    labels = ["com.ray.trend-v3-interactive", "com.ray.trend507-sync",
              "com.ray.trend507-daily"]
    assert rolled_back["legacy_services_stopped"] == labels
    assert rolled_back["launchd_bootstrapped"] is False
    calls = (mini.home.parent / "launch-targets.log").read_text().splitlines()
    assert calls == [
        f"bootout gui/{os.getuid()}/{label} PIN = {target!r}" for label in labels
    ]
    assert not owner.exists()
    if old_bytes is not None:
        assert retired.read_bytes() == old_bytes
        assert retired.stat().st_mode & 0o777 == 0o640
    else:
        assert not retired.exists()
    assert {path: path.read_bytes() for path in evidence} == evidence


def test_switch_apply_sync_host_lifecycle_schedule_and_launchd_reload(mini):
    target = host_upgrade(mini, lifecycle=True)
    probe_state = mini.state / "wechat-probe-state.json"
    write_json(probe_state, {"schema": 1, "reverify": {"outcome": "dispatched"}})
    saved_probe = probe_state.read_bytes()

    code, result = run(
        mini, "switch", target, "--sync-host", "--with-lifecycle",
        "--with-schedule", "--reload-launchd", "--apply",
    )

    assert code == 0, result
    assert probe_state.read_bytes() == saved_probe
    for name in ("run-daily.py", "daily_sync.py", "daily_host.py", "daily_paper.py",
                 "daily_owner.py", "daily_wechat_probe.py"):
        source = mini.releases / target / "services/trend_v3/host" / name
        assert (mini.config / name).read_bytes() == source.read_bytes()
    expected_lifecycle = (
        "def destination(home, report):\n"
        "    cloud = __import__('daily_sync').receipt_destination("
        "home, receipt['day'], receipt['launch'], host_receipt)\n"
        "    return cloud\n"
    )
    assert (mini.config / "daily_lifecycle.py").read_text() == expected_lifecycle
    plist = plistlib.loads(mini.plist.read_bytes())
    assert plist["StartCalendarInterval"] == [{"Minute": 0}]
    assert "StartInterval" not in plist
    assert mini.launch_calls() == ["bootout", "bootstrap", "print"]
    manifest = Path(result["backup_dir"]) / "backup-manifest.json"
    backup = json.loads(manifest.read_text())
    assert set(backup["prior_changed_files"]) == {
        "run-daily.py", "daily_sync.py", "daily_host.py", "daily_paper.py",
        "daily_handoff.py", "daily_owner.py", "daily_wechat_probe.py",
        "daily_lifecycle.py",
        "daily_release.py", "daily-report-sop.md", mini.plist.name,
    }
    assert backup["launchd_reloaded"] is True
    assert result["verification"]["launchd"]["loaded"] is True
    assert run(mini, "verify", "--check-launchd")[0] == 0


def test_switch_blocks_on_inflight_work_and_mutation_lock(mini):
    target = next_release(mini)
    before = (mini.pin.read_bytes(), mini.sop.read_bytes())
    for kind in ("host-status", "paper-handoff"):
        write_json(mini.state / f"{mini.history}.{kind}.json", {"status": "pending"})
    intent = mini.state / f"{mini.today}.replace-intent.json"
    write_json(intent, {"phase": "replacement"})
    code, result = run(mini, "switch", target, "--apply")
    assert code == 1, result
    assert result["blockers"] == [{"file": intent.name, "kind": "replace-intent"}]
    assert not (mini.releases / target).exists()
    assert not (mini.config / "release-backups").exists()
    assert (mini.pin.read_bytes(), mini.sop.read_bytes()) == before
    intent.unlink()

    broken = mini.state / f"{mini.today}.deliveries.json"
    broken.write_text("{")
    code, result = run(mini, "switch", target, "--apply")
    assert code == 1, result
    assert result["blockers"] == [{"file": broken.name, "kind": "unknown"}]
    broken.unlink()

    for kind, invalid in (
        ("deliveries", {"entries": [{"status": None}]}),
        ("deliveries", {"entries": [{"status": "reserved"}, {"status": "unexpected"}]}),
        ("host-status", {"status": 4}),
        ("paper-handoff", {"status": None}),
        ("companion", {"status": []}),
    ):
        path = mini.state / f"{mini.today}.{kind}.json"
        write_json(path, invalid)
        code, result = run(mini, "switch", target, "--apply")
        assert code == 1, result
        assert result["blockers"] == [{"file": path.name, "kind": "unknown"}]
        assert (mini.pin.read_bytes(), mini.sop.read_bytes()) == before
        path.unlink()

    with (mini.config / ".release.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        code, result = run(mini, "switch", target, "--apply")
    assert code == 1, result
    assert "lock" in result["error"]
    assert not (mini.releases / target).exists()
    assert not (mini.config / "release-backups").exists()
    assert (mini.pin.read_bytes(), mini.sop.read_bytes()) == before
    code, result = run(mini, "switch", target)
    assert code == 0, result
    assert result["dry_run"] is True


def test_rollback_dry_run_and_apply_restores_manifest_and_unlinks_absent(mini):
    target = host_upgrade(mini)
    handoff = mini.config / "daily_handoff.py"
    probe = mini.config / "daily_wechat_probe.py"
    receipt = mini.state / "2026-12-06.host-status.json"
    write_json(receipt, {"status": "denied"})
    existing = [mini.pin, mini.sop, mini.config / "run-daily.py", mini.plist]
    for path in (mini.pin, mini.sop):
        path.chmod(0o600)
    before = {path: (path.read_bytes(), path.stat().st_mode) for path in existing}
    history = tree_contents(mini.state)
    assert not handoff.exists() and not probe.exists()
    code, applied = run(
        mini, "switch", target, "--sync-host", "--with-schedule",
        "--reload-launchd", "--apply",
    )
    assert code == 0, applied
    backup = Path(applied["backup_dir"])
    manifest = json.loads((backup / "backup-manifest.json").read_text())
    assert manifest["prior_changed_files"][handoff.name] == {"present": False}
    assert manifest["prior_changed_files"][probe.name] == {"present": False}
    switched = tree_contents(mini.home)

    code, plan = run(mini, "rollback")
    assert code == 0, plan
    assert plan["dry_run"] is True
    assert plan["backup_dir"] == str(backup)
    assert handoff.name in plan["remove"] and probe.name in plan["remove"]
    assert mini.plist.name in plan["restore"]
    assert plan["reload_launchd"] is True
    assert tree_contents(mini.home) == switched
    assert mini.launch_calls() == ["bootout", "bootstrap", "print"]

    code, result = run(mini, "rollback", "--apply")
    assert code == 0, result
    assert result["verification"]["pin"] == mini.sha
    assert result["verification"]["launchd"]["loaded"] is True
    restored_files = {
        path: (path.read_bytes(), path.stat().st_mode) for path in existing
    }
    assert restored_files == before
    assert not handoff.exists() and not probe.exists()
    assert mini.loaded.read_bytes() == before[mini.plist][0]
    assert tree_contents(mini.state) == history
    assert mini.launch_calls() == ["bootout", "bootstrap", "print"] * 2
    assert run(mini, "verify")[0] == 0
    assert run(mini, "verify", "--check-launchd")[0] == 1

    (mini.home.parent / "mismatched-readback").touch()
    code, result = run(mini, "rollback", str(backup), "--apply")
    assert code == 1, result
    assert "loaded daily launchd job differs" in result["error"]

    (backup / mini.pin.name).write_bytes(b"tampered")
    restored = tree_contents(mini.home)
    code, result = run(mini, "rollback", str(backup))
    assert code == 1, result
    assert "SHA-256" in result["error"]
    assert tree_contents(mini.home) == restored


def retained_snapshots(mini, count):
    pins = []
    for number in range(count - 1):
        (mini.service / "iteration").write_text(str(number))
        sha = commit(mini.repo, f"historical release {number}")
        snapshot(mini, sha)
        pins.append(sha)
    pins.append(mini.sha)
    for number, sha in enumerate(pins):
        os.utime(mini.releases / sha, (1_700_000_000 + number,) * 2)
    return pins


def ledger_path(mini, relative):
    path = mini.home / ".local/share/trend-animals" / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def test_prune_read_only_protects_active_recent_and_kelly_opening_shas(mini):
    pins = retained_snapshots(mini, 6)
    eligible, opening, discipline, recent1, recent2, active = pins
    os.utime(mini.releases / active, (1_600_000_000,) * 2)
    old_launch = mini.state / f"{mini.history}.launch.json"
    write_json(old_launch, {"launch": "legacy", "argv": ["--cd", "/old"]})
    (mini.state / f"{mini.history}.deliveries.json").write_text("{")
    write_json(mini.state / f"{mini.history}.paper-handoff.json", {"release": eligible})

    active_launch = mini.state / f"{mini.today}.launch.json"
    write_json(active_launch, {
        "launch": "current", "argv": ["--cd", str(mini.releases / recent1)],
    })
    write_json(mini.state / f"{mini.today}.deliveries.json", {
        "entries": [{"release": recent2}],
    })
    old_archive = mini.state / f"{mini.history}.launch.replaced-prior.json"
    write_json(old_archive, {
        "launch": "companion", "argv": ["--cd", str(mini.releases / opening)],
    })
    write_json(mini.state / f"{mini.history}.companion.json", {
        "launch": "companion", "status": "waiting",
    })
    evidence = ledger_path(
        mini, "reports/_evidence/2026-12-05/v01/report-verification.json"
    )
    write_json(evidence, {"source": {"commit": opening}})
    paper = ledger_path(mini, "reports/_evidence/.paper-entry/state.sqlite3")
    with sqlite3.connect(paper) as db:
        db.execute("CREATE TABLE positions (identity TEXT PRIMARY KEY, body TEXT)")
        identity = "1732c1f7ba97fee792a0d8c17561cb5d59e9083b33fb093987b44438b11be8f8"
        db.execute("INSERT INTO positions VALUES (?, ?)", (identity, json.dumps({
            "quantity": "1", "flat_attempts": {},
        })))
        db.execute("CREATE TABLE plans (id TEXT, report_day TEXT, body TEXT)")
        db.execute(
            "CREATE TABLE attempts (token TEXT, item TEXT, state TEXT, filled INTEGER, "
            "plan TEXT)"
        )
        opening_plan = {
            "report_version": "v01",
            "lines": [{"item": "opening", "account_identity": "account-1",
                       "code": "00001", "market": "HK", "product": "stock",
                       "currency": "HKD", "multiplier": "1"}],
        }
        db.execute("INSERT INTO plans VALUES ('plan', '2026-12-05', ?)",
                   (json.dumps(opening_plan),))
        db.execute(
            "INSERT INTO attempts VALUES ('fill', 'opening', 'filled', 1, 'plan')"
        )
    kelly = ledger_path(mini, "kelly-paper/paper-kelly.sqlite")
    with sqlite3.connect(kelly) as db:
        db.execute("CREATE TABLE rounds (report_ref TEXT, closed_at TEXT)")
        db.execute("INSERT INTO rounds VALUES (?, '2026-12-06')",
                   (f"2026-12-05/v01/{'a' * 64}",))
        db.execute("CREATE TABLE held_exit_rounds (discipline_release TEXT)")
        db.execute("INSERT INTO held_exit_rounds VALUES (?)", (discipline,))
    before = tree_contents(mini.home)

    code, result = run(mini, "prune", "--keep", "3")

    assert code == 0, result
    assert result["eligible_shas"] == [eligible]
    assert set(result["kept_shas"]) == {opening, discipline, recent1, recent2, active}
    reasons = result["protected_reasons"]
    assert "active pin" in reasons[active]
    assert "recent snapshot" in reasons[recent1]
    assert "recent snapshot" in reasons[recent2]
    assert "recent snapshot" not in reasons[discipline]
    assert "daily launch" in reasons[recent1]
    assert "daily delivery" in reasons[recent2]
    assert "active companion" in reasons[opening]
    assert "open paper position" in reasons[opening]
    assert "Kelly round opening report" in reasons[opening]
    assert "Kelly held-exit discipline" in reasons[discipline]
    assert result["unknown_references"] == []
    assert result["suggested_commands"] == [
        f"git -C {mini.repo} worktree remove {mini.releases / eligible}"
    ]
    assert tree_contents(mini.home) == before

    previous = active_launch.read_text()
    for unreadable in ('{"launch": "current", "argv": ["--cd", "/old"]}', "{"):
        active_launch.write_text(unreadable)
        code, result = run(mini, "prune", "--keep", "3")
        assert code == 1, result
        assert result["eligible_shas"] == result["suggested_commands"] == []
        assert any(active_launch.name in item for item in result["unknown_references"])
    active_launch.write_text(previous)

    old_archive.unlink()
    write_json(mini.state / f"{mini.today}.launch.replaced-other.json", {
        "launch": "companion", "argv": ["--cd", str(mini.releases / opening)],
    })
    code, result = run(mini, "prune", "--keep", "3")
    assert code == 1, result
    assert result["eligible_shas"] == result["suggested_commands"] == []
    assert any("active companion" in item for item in result["unknown_references"])



def test_prune_resolves_proportional_position_origin(release_cli):
    with sqlite3.connect(":memory:") as db:
        db.executescript("""
            CREATE TABLE plans (id TEXT, report_day TEXT, body TEXT);
            CREATE TABLE attempts (token TEXT, item TEXT, state TEXT,
                                   filled INTEGER, plan TEXT);
            CREATE TABLE positions (identity TEXT, body TEXT);
            CREATE TABLE attempt_basis (token TEXT PRIMARY KEY, account_scope TEXT,
                                        approved_fraction TEXT, multiplier TEXT);
        """)
        for index, (code, proportional, closed) in enumerate((
            ("US.ABC", False, False), ("US.XYZ", True, True), ("US.QQQ", True, False),
        ), start=1):
            date, token = f"2026-12-0{index}", f"fill-{index}"
            line = {"item": token, "code": code, "market": "US",
                    "product": "stock", "currency": "USD"}
            if proportional:
                line["approved_fraction"] = "0.02"
                db.execute("INSERT INTO attempt_basis VALUES (?, ?, '0.02', '1')",
                           (token, json.dumps({"paper-us": {"identity": "account-1"}})))
            else:
                line.update(account_identity="account-1", multiplier="1")
            plan = {"report_version": "v01", "lines": [line]}
            db.execute("INSERT INTO plans VALUES (?, ?, ?)",
                       (token, date, json.dumps(plan)))
            db.execute("INSERT INTO attempts VALUES (?, ?, 'filled', 10, ?)",
                       (token, token, token))
            identity = hashlib.sha256(json.dumps([
                "account-1", code, "US", "stock", "USD", "1",
            ], separators=(",", ":")).encode()).hexdigest()
            db.execute("INSERT INTO positions VALUES (?, ?)",
                       (identity, json.dumps({"quantity": 0 if closed else 10})))
        tables = {"plans", "attempts", "positions", "attempt_basis"}
        assert sorted(release_cli.paper_report_refs(db, tables)) == [
            ("2026-12-01", "v01", "open paper position"),
            ("2026-12-03", "v01", "open paper position"),
        ]
        db.execute("DELETE FROM attempt_basis WHERE token = 'fill-3'")
        with pytest.raises(release_cli.ReleaseError, match="execution basis"):
            list(release_cli.paper_report_refs(db, tables))


def test_prune_fails_closed_on_unreadable_ledger_or_unknown_ref(mini):
    retained_snapshots(mini, 5)
    kelly = ledger_path(mini, "kelly-paper/paper-kelly.sqlite")
    kelly.write_bytes(b"corrupt SQLite header")
    before = tree_contents(mini.home)

    code, result = run(mini, "prune", "--keep", "2")
    assert code == 1, result
    assert result["eligible_shas"] == result["suggested_commands"] == []
    assert any("paper-kelly.sqlite" in item for item in result["unknown_references"])
    assert tree_contents(mini.home) == before

    kelly.unlink()
    with sqlite3.connect(kelly) as db:
        db.execute("CREATE TABLE rounds (report_ref TEXT)")
        db.execute("INSERT INTO rounds VALUES (?)", (f"2026-12-05/v01/{'a' * 64}",))
    before = tree_contents(mini.home)
    code, result = run(mini, "prune", "--keep", "2")
    assert code == 1, result
    assert result["eligible_shas"] == result["suggested_commands"] == []
    assert any("2026-12-05/v01" in item for item in result["unknown_references"])
    assert tree_contents(mini.home) == before


def test_rollback_rejects_mixed_release_and_allows_partial_switch_retry(mini):
    target = next_release(mini)
    helper = mini.config / "daily_sync.py"
    helper.write_bytes(b"# original helper\n")
    prior_pin = mini.pin.read_bytes()
    original_sop = mini.sop.read_bytes()
    code, switched = run(mini, "switch", target, "--apply")
    assert code == 0, switched
    backup = switched["backup_dir"]
    target_pin = mini.pin.read_bytes()

    helper.write_bytes(b"# newer helper\n")
    before = tree_contents(mini.home)
    code, result = run(mini, "rollback", backup, "--apply")
    assert code == 1, result
    assert helper.name in result["error"]
    assert tree_contents(mini.home) == before
    helper.write_bytes(b"# original helper\n")

    mini.pin.write_bytes(target_pin.replace(target.encode(), PRIVATE_SHA.encode()))
    before = tree_contents(mini.home)
    code, result = run(mini, "rollback", backup, "--apply")
    assert code == 1, result
    assert "PIN" in result["error"]
    assert tree_contents(mini.home) == before

    mini.pin.unlink()
    before = tree_contents(mini.home)
    code, result = run(mini, "rollback", backup, "--apply")
    assert code == 1, result
    assert "daily_release.py" in result["error"]
    assert tree_contents(mini.home) == before

    mini.pin.write_bytes(prior_pin)
    assert target.encode() in mini.sop.read_bytes()
    code, result = run(mini, "rollback", backup, "--apply")
    assert code == 0, result
    assert mini.pin.read_bytes() == prior_pin
    assert mini.sop.read_bytes() == original_sop


def test_prune_protects_opening_evidence_of_flat_position_with_exit_attempt(mini):
    unrelated, opening, discipline, closing, _ = retained_snapshots(mini, 5)
    opening_info = ledger_path(
        mini, f"reports/_evidence/{mini.history}/v01/report-verification.json"
    )
    write_json(opening_info, {"source": {"commit": opening}})
    closing_info = ledger_path(
        mini, f"reports/_evidence/{mini.today}/v01/report-verification.json"
    )
    write_json(closing_info, {"source": {"commit": closing}})
    close_line = {
        "item": "exit", "action": "exit-long",
        "origin": {
            "report": f"{mini.history}/v01/{'a' * 64}",
            "discipline": {"release": discipline},
        },
    }
    paper = ledger_path(mini, "reports/_evidence/.paper-entry/state.sqlite3")
    with sqlite3.connect(paper) as db:
        db.executescript("""
            CREATE TABLE positions (identity TEXT, body TEXT);
            CREATE TABLE plans (id TEXT, report_day TEXT, body TEXT);
            CREATE TABLE current_plan (report_day TEXT, id TEXT);
            CREATE TABLE attempts (token TEXT, item TEXT, state TEXT, filled INTEGER,
                                   plan TEXT);
            INSERT INTO positions VALUES ('flat', '{"quantity": "0"}');
            INSERT INTO attempts VALUES ('attempt', 'exit', 'unknown', 0, 'close');
        """)
        db.executemany("INSERT INTO plans VALUES (?, ?, ?)", [
            ("open", mini.history, json.dumps({
                "report_version": "v01", "lines": [{"item": "entry"}],
            })),
            ("close", mini.today, json.dumps({
                "report_version": "v01", "lines": [close_line],
            })),
        ])

    before = tree_contents(mini.home)
    code, result = run(mini, "prune", "--keep", "1")
    assert code == 0, result
    assert result["eligible_shas"] == [unrelated]
    assert "pending paper close opening report" in result["protected_reasons"][opening]
    assert "pending paper close discipline" in result["protected_reasons"][discipline]
    assert tree_contents(mini.home) == before

    with sqlite3.connect(paper) as db:
        db.execute("UPDATE attempts SET state='filled', filled=1")
    code, result = run(mini, "prune", "--keep", "1")
    assert code == 0, result
    assert {opening, discipline}.isdisjoint(result["eligible_shas"])

    with sqlite3.connect(paper) as db:
        db.execute("DELETE FROM attempts")
        db.execute("INSERT INTO current_plan VALUES (?, 'close')", (mini.today,))
    code, result = run(mini, "prune", "--keep", "1")
    assert code == 0, result
    assert {opening, discipline}.isdisjoint(result["eligible_shas"])

    opening_info.unlink()
    code, result = run(mini, "prune", "--keep", "1")
    assert code == 1, result
    assert result["eligible_shas"] == result["suggested_commands"] == []
    assert "opening source.commit" in result["unknown_references"][0]

    write_json(opening_info, {"source": {"commit": opening}})
    close_line.pop("origin")
    with sqlite3.connect(paper) as db:
        db.execute("UPDATE plans SET body=? WHERE id='close'", (json.dumps({
            "report_version": "v01", "lines": [close_line],
        }),))
    code, result = run(mini, "prune", "--keep", "1")
    assert code == 1, result
    assert result["eligible_shas"] == result["suggested_commands"] == []
    assert "origin" in result["unknown_references"][0]

    with sqlite3.connect(paper) as db:
        db.execute("DELETE FROM current_plan")
        db.execute(
            "INSERT INTO attempts VALUES ('lost', 'missing', 'unknown', 0, 'close')"
        )
    code, result = run(mini, "prune", "--keep", "1")
    assert code == 1, result
    assert result["eligible_shas"] == result["suggested_commands"] == []
    assert "plan line" in result["unknown_references"][0]


@pytest.mark.parametrize("marker", ["initialized", "receipt"])
def test_prune_fails_closed_when_initialized_manual_ledger_is_missing(mini, marker):
    retained_snapshots(mini, 3)
    manual = ledger_path(mini, "manual-paper/trades.sqlite3")
    if marker == "initialized":
        manual.with_name(".initialized").touch()
    else:
        display = mini.state / "manual-display"
        display.mkdir()
        write_json(display / f"latest-{mini.today}.json", {})
    before = tree_contents(mini.home)

    code, result = run(mini, "prune", "--keep", "1")

    assert code == 1, result
    assert result["eligible_shas"] == result["suggested_commands"] == []
    assert any(
        "trades.sqlite3" in item and "previously initialized" in item
        for item in result["unknown_references"]
    )
    assert tree_contents(mini.home) == before


def test_competing_launchd_trigger_rejects_verify_and_switch_reload(mini):
    install_fake_launchd(mini)
    target = next_release(mini)
    plist = plistlib.loads(mini.plist.read_bytes())
    plist["RunAtLoad"] = True
    mini.plist.write_bytes(plistlib.dumps(plist))
    mini.loaded.write_bytes(mini.plist.read_bytes())
    (mini.config / ".release.lock").touch()
    before = tree_contents(mini.home)

    code, result = run(mini, "verify", "--check-launchd")
    assert code == 1, result
    assert "competing trigger" in result["error"]

    for mode in ([], ["--apply"]):
        code, result = run(mini, "switch", target, "--reload-launchd", *mode)
        assert code == 1, result
        assert "competing trigger" in result["error"]
        assert tree_contents(mini.home) == before
    assert not mini.launch_log.exists()


def test_status_and_switch_detect_live_host_locks_read_only(mini):
    install_fake_launchd(mini)
    target = next_release(mini)
    names = ["hourly.lock", f"{mini.today}.sync.lock", f"{mini.today}.host.lock"]
    with ExitStack() as stack:
        for name in (*names, f"{mini.history}.sync.lock"):
            stream = stack.enter_context((mini.state / name).open("wb"))
            fcntl.flock(stream, fcntl.LOCK_EX)
        before = tree_contents(mini.home)
        expected = [{"file": name, "kind": "lock"} for name in sorted(names)]

        code, result = run(mini, "status")
        assert code == 0, result
        assert result["blockers"] == expected
        code, result = run(mini, "switch", target, "--apply")
        assert code == 1, result
        assert result["blockers"] == expected
        assert tree_contents(mini.home) == before

    code, result = run(mini, "status")
    assert code == 0, result
    assert result["blockers"] == []
    assert tree_contents(mini.home) == before


def test_default_rollback_reloads_after_failed_switch_bootstrap(mini):
    install_fake_launchd(mini)
    target = next_release(mini)
    prior_pin = mini.pin.read_bytes()
    original_plist = mini.plist.read_bytes()
    mini.loaded.write_bytes(original_plist)
    (mini.home.parent / "fail-bootstrap-once").touch()

    code, switched = run(mini, "switch", target, "--reload-launchd", "--apply")
    assert code == 1, switched
    assert "bootstrap" in switched["error"]
    assert not mini.loaded.exists()
    assert mini.launch_calls() == ["bootout", "bootstrap"]

    code, result = run(mini, "rollback", "--apply")

    assert code == 0, result
    assert result["reload_launchd"] is True
    assert result["verification"]["launchd"]["loaded"] is True
    assert mini.loaded.read_bytes() == original_plist
    assert mini.pin.read_bytes() == prior_pin
    assert mini.launch_calls() == [
        "bootout", "bootstrap", "bootout", "bootstrap", "print",
    ]
    manifest = Path(switched["backup_dir"]) / "backup-manifest.json"
    data = json.loads(manifest.read_text())
    assert mini.plist.name not in data["prior_changed_files"]
    assert data["launchd_reloaded"] is True


def test_switch_rejects_private_reader_sharing_the_prior_release_sha(mini):
    target = next_release(mini)
    original = mini.sop.read_text()
    private = (
        f"private-entry-releases/{mini.sha}/reader.py\n"
        f"分组阅读器版本为 `{mini.sha}`\n"
    )
    mini.sop.write_text(original + private)
    before = tree_contents(mini.home)

    code, result = run(mini, "switch", target)

    assert code == 1, result
    assert "private-entry-releases" in result["error"]
    assert tree_contents(mini.home) == before
    mini.sop.write_text(original)

    code, result = run(mini, "switch", target, "--apply")

    assert code == 0, result
    expected = f"Use skill-releases/{target}/services/trend_v3\n"
    assert mini.sop.read_text() == expected
    code, result = run(mini, "verify", "--sha", target, "--prior-sha", mini.sha)
    assert code == 0, result

    mini.sop.write_text(mini.sop.read_text() + f"Stale release {mini.sha}\n")
    code, result = run(mini, "verify", "--prior-sha", mini.sha)
    assert code == 1, result
    assert "prior SHA" in result["error"]


@pytest.mark.parametrize("loaded_trigger", (
    "  properties = KeepAlive | RunAtLoad",
    "    keepalive = 1",
    "    stream = com.apple.launchd.pathwatch",
    "  sockets = {\n    Listener = 1\n  }",
    "  endpoints = {\n    Listener = 1\n  }",
), ids=("properties", "keepalive", "extra-stream", "sockets", "endpoints"))
def test_strict_verify_rejects_loaded_competing_triggers(mini, loaded_trigger):
    install_fake_launchd(mini)
    plist_bytes = mini.plist.read_bytes()
    mini.loaded.write_bytes(plist_bytes)
    (mini.home.parent / "loaded-trigger-output").write_text(loaded_trigger)

    code, result = run(mini, "verify", "--check-launchd")

    assert code == 1, result
    assert "loaded daily launchd job has a competing trigger" in result["error"]
    assert mini.plist.read_bytes() == plist_bytes
    assert mini.launch_calls() == ["print"]


def test_switch_ignores_superseded_pending_deliveries(mini):
    target = next_release(mini)
    ledger = mini.state / f"{mini.today}.deliveries.json"
    write_json(ledger, {"entries": [
        {"revision": "v01", "status": "uploaded"},
        {"revision": "v02", "status": "pending"},
        {"revision": "v03", "status": "pending"},
        {"revision": "v04", "status": "uploaded"},
    ]})

    status_code, status = run(mini, "status")
    switch_code, result = run(mini, "switch", target, "--apply")

    assert status_code == 0, status
    assert (status["blockers"], switch_code) == ([], 0), result
    assert run(mini, "status")[1]["pin"] == target


@pytest.mark.parametrize(("entries", "staging", "kind"), (
    pytest.param([
        {"revision": "v01", "status": "uploaded"},
        {"revision": "v02", "status": "pending"},
    ], None, "deliveries", id="latest-pending"),
    pytest.param([
        {"revision": "v02", "status": "uploaded"},
        {"revision": "v02", "status": "pending"},
    ], None, "deliveries", id="same-revision-pending"),
    pytest.param([
        {"revision": "v02", "status": "pending"},
        {"revision": "v03", "status": "uploaded"},
        {"revision": "v04", "status": "pending"},
    ], None, "deliveries", id="newer-pending-after-upload"),
    pytest.param([
        {"status": "pending"},
        {"revision": "v02", "status": "uploaded"},
    ], None, "deliveries", id="missing-revision"),
    pytest.param([
        {"revision": "v00", "status": "pending"},
        {"revision": "v02", "status": "uploaded"},
    ], None, "deliveries", id="zero-revision"),
    pytest.param([
        {"revision": "bad", "status": "pending"},
        {"revision": "v02", "status": "uploaded"},
    ], None, "deliveries", id="malformed-revision"),
    pytest.param([
        {"revision": "v02", "status": "reserved"},
        {"revision": "v04", "status": "uploaded"},
    ], None, "deliveries", id="older-reserved"),
    pytest.param([
        {"revision": "v02", "status": "pending"},
        {"revision": "v04", "status": "uploaded"},
    ], {"basename": "2026-12-09-v4.html"}, "deliveries", id="active-staging"),
    pytest.param([
        {"revision": "v01", "status": "unexpected"},
        {"revision": "v04", "status": "uploaded"},
    ], None, "unknown", id="unknown-status"),
))
def test_release_blocks_inflight_or_unknown_deliveries(mini, entries, staging, kind):
    install_fake_launchd(mini)
    target = next_release(mini)
    ledger = mini.state / f"{mini.today}.deliveries.json"
    value = {"entries": entries}
    if staging is not None:
        value["staging"] = staging
    write_json(ledger, value)
    expected = [{"file": ledger.name, "kind": kind}]
    prior_pin = mini.pin.read_bytes()

    code, status = run(mini, "status")
    assert code == 0, status
    assert status["blockers"] == expected

    code, result = run(mini, "switch", target, "--apply")
    assert code == 1, result
    assert result["blockers"] == expected
    assert mini.pin.read_bytes() == prior_pin
    assert not (mini.releases / target).exists()


@pytest.mark.parametrize("uploaded", (
    pytest.param({"status": "uploaded"}, id="missing-revision"),
    pytest.param({"status": "uploaded", "revision": "bad"}, id="malformed-revision"),
))
def test_invalid_uploaded_revision_blocks_release_with_pending_deliveries(
    mini, uploaded,
):
    install_fake_launchd(mini)
    target = next_release(mini)
    ledger = mini.state / f"{mini.today}.deliveries.json"
    write_json(ledger, {"entries": [
        {"revision": "v02", "status": "pending"},
        {"revision": "v04", "status": "uploaded"},
        uploaded,
    ]})
    expected = [{"file": ledger.name, "kind": "deliveries"}]
    prior_pin = mini.pin.read_bytes()

    status_code, status = run(mini, "status")
    switch_code, result = run(mini, "switch", target, "--apply")

    assert status_code == 0, status
    assert (status["blockers"], switch_code) == (expected, 1), result
    assert result["blockers"] == expected
    assert mini.pin.read_bytes() == prior_pin
    assert not (mini.releases / target).exists()


def test_force_switch_backs_up_blockers_and_supports_rollback(mini):
    install_fake_launchd(mini)
    target = next_release(mini)
    paths = {
        mini.state / f"{mini.today}.paper-handoff.json": {"status": "pending"},
        mini.state / f"{mini.today}.deliveries.json": {
            "entries": [{"status": "pending"}],
        },
        mini.state / f"{mini.today}.companion.json": {"status": "running"},
    }
    for path, value in paths.items():
        write_json(path, value)
    code, status = run(mini, "status")
    assert code == 0, status
    blockers = status["blockers"]
    assert {item["file"] for item in blockers} == {path.name for path in paths}
    for flags in ((), ("--apply",)):
        code, blocked = run(mini, "switch", target, *flags)
        assert code == 1 and blocked["blockers"] == blockers

    code, plan = run(mini, "switch", target, "--force")
    assert code == 0 and plan["dry_run"], plan
    assert plan["overridden_blockers"] == blockers
    assert not (mini.config / "release-backups").exists()
    assert mini.sha in mini.pin.read_text()

    code, applied = run(mini, "switch", target, "--force", "--apply")
    assert code == 0, applied
    assert applied["verification"]["pin"] == target
    assert applied["overridden_blockers"] == blockers
    backup = Path(applied["backup_dir"])
    for path in paths:
        assert (backup / "daily-state" / path.name).read_bytes() == path.read_bytes()
        path.unlink()  # The work settled independently before rollback.
    code, restored = run(mini, "rollback", str(backup), "--apply")
    assert code == 0 and restored["verification"]["pin"] == mini.sha, restored

    write_json(next(iter(paths)), {"status": "suppressed"})
    code, status = run(mini, "status")
    assert code == 0 and status["blockers"] == [], status


@pytest.mark.parametrize(("hour", "exit_code"), [(15, 0), (16, 7)])
def test_force_switch_reopens_after_verified_release(
    mini, release_cli, monkeypatch, capsys, hour, exit_code,
):
    target = next_release(mini)
    marker = mini.config / "post-switch-verified"
    launcher = mini.config / "run-daily.py"
    launcher.write_text(
        "import json, sys\n"
        "from pathlib import Path\n"
        "from daily_release import PIN\n"
        f"assert PIN == {target!r}\n"
        f"assert Path({str(marker)!r}).read_text() == PIN\n"
        f"complete = {exit_code == 0!r}\n"
        "print(json.dumps(dict(argv=sys.argv[1:], complete=complete, "
        "old_tab_closed=complete, hourly_delivery='sent' if complete else 'unknown', "
        "message='launcher result')))\n"
        f"sys.exit({exit_code})\n"
    )
    at = datetime(2026, 12, 15, hour, 0, tzinfo=TAIPEI)
    expected_day = "2026-12-15" if hour == 15 else "2026-12-16"

    class FrozenDatetime(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz) if tz is not None else at.replace(tzinfo=None)

    verify = release_cli.verify

    def verify_switch(*args, **kwargs):
        verification = verify(*args, **kwargs)
        marker.write_text(verification["pin"])
        return verification

    monkeypatch.setattr(release_cli, "datetime", FrozenDatetime)
    monkeypatch.setattr(release_cli, "verify", verify_switch)
    argv = ["--home", str(mini.home), "--repo", str(mini.repo),
            "switch", target, "--force", "--reopen-tab"]
    expected_args = ["--replace-tab", "--result-json", "--force", "--day", expected_day]

    assert release_cli.main(argv) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["reopen_tab"] == {
        "day": expected_day, "force": True,
        "command": [sys.executable, str(launcher), *expected_args],
    }
    assert not marker.exists()

    assert release_cli.main([*argv, "--apply"]) == bool(exit_code)
    applied = json.loads(capsys.readouterr().out)
    assert applied["verification"]["pin"] == target
    assert Path(applied["backup_dir"]).exists()
    assert applied["reopen_tab"]["returncode"] == exit_code
    assert applied["reopen_tab"]["completion"]["argv"] == expected_args
    expected_delivery = "unknown" if exit_code else "sent"
    assert applied["reopen_tab"]["hourly_delivery"] == expected_delivery
    if exit_code:
        assert "reopening" in applied["error"]


def test_reopen_recomputes_taipei_report_day_after_verify(
    mini, release_cli, monkeypatch, capsys,
):
    target = next_release(mini)
    (mini.config / "run-daily.py").write_text(
        "import json, sys\nprint(json.dumps(dict(argv=sys.argv[1:], complete=True, "
        "old_tab_closed=True, hourly_delivery='sent', "
        "message='replacement active')))\n",
    )
    at = datetime(2026, 12, 15, 15, 59, 50, tzinfo=TAIPEI)
    verify = release_cli.verify

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return at.astimezone(tz) if tz else at.replace(tzinfo=None)

    def verify_across_cutover(*args, **kwargs):
        nonlocal at
        result = verify(*args, **kwargs)
        at += timedelta(seconds=15)
        return result

    monkeypatch.setattr(release_cli, "datetime", Clock)
    monkeypatch.setattr(release_cli, "verify", verify_across_cutover)
    assert release_cli.main([
        "--home", str(mini.home), "--repo", str(mini.repo), "switch", target,
        "--force", "--reopen-tab", "--apply",
    ]) == 0
    report = json.loads(capsys.readouterr().out)
    actual = report["reopen_tab"]
    assert actual["day"] == "2026-12-16"
    assert actual["completion"]["argv"] == [
        "--replace-tab", "--result-json", "--force", "--day", "2026-12-16",
    ]


def test_force_switch_captures_blockers_and_bytes_at_mutation_boundary(
    mini, release_cli, monkeypatch, capsys,
):
    target = next_release(mini)
    originally_pending = mini.state / f"{mini.today}.deliveries.json"
    new_handoff = mini.state / f"{mini.today}.paper-handoff.json"
    replaced = mini.state / f"{mini.today}.companion.json"
    write_json(originally_pending, {"entries": [{"status": "pending"}]})
    write_json(replaced, {"status": "running", "generation": 1})
    check_runtime = release_cli.check_runtime
    boundary_bytes = b'{"status":"running","generation":2}\n'
    handoff_bytes = b'{"status":"pending","generation":2}\n'
    advanced = False

    def advance_during_preparation(*args, **kwargs):
        nonlocal advanced
        result = check_runtime(*args, **kwargs)
        if not advanced:
            advanced = True
            write_json(originally_pending, {"entries": [{"status": "uploaded"}]})
            temporary = replaced.with_suffix(".tmp")
            temporary.write_bytes(boundary_bytes)
            temporary.replace(replaced)
            new_handoff.write_bytes(handoff_bytes)
        return result

    monkeypatch.setattr(release_cli, "check_runtime", advance_during_preparation)
    assert release_cli.main([
        "--home", str(mini.home), "--repo", str(mini.repo), "switch", target,
        "--force", "--apply",
    ]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["overridden_blockers"] == [
        {"file": replaced.name, "kind": "companion"},
        {"file": new_handoff.name, "kind": "paper-handoff"},
    ]
    copied = Path(result["backup_dir"]) / "daily-state"
    assert {item.name: item.read_bytes() for item in copied.iterdir()} == {
        replaced.name: boundary_bytes, new_handoff.name: handoff_bytes,
    }


@pytest.mark.parametrize("apply", [False, True])
def test_force_switch_rejects_fifo_without_blocking_or_mutation(mini, apply):
    target = next_release(mini)
    before = mini.pin.read_bytes(), mini.sop.read_bytes()
    fifo = mini.state / f"{mini.today}.paper-handoff.json"
    os.mkfifo(fifo, 0o600)

    def invoke(*args):
        return invoke_release(mini, *args, timeout=4)

    argv = ["switch", target, "--force"]
    if apply:
        argv.append("--apply")
    result = invoke(*argv)
    assert result.returncode == 1, result.stdout
    assert fifo.name in json.loads(result.stdout)["error"]
    assert not (mini.releases / target).exists()
    assert not (mini.config / "release-backups").exists()
    assert (mini.pin.read_bytes(), mini.sop.read_bytes()) == before

    status = invoke("status")
    assert status.returncode == 0, status.stdout
    assert {"file": fifo.name, "kind": "unknown"} in json.loads(
        status.stdout,
    )["blockers"]
