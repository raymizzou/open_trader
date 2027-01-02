import importlib.util
import json
import os
import plistlib
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

DAY = "2025-01-02"
PIN = "a" * 40
SPACE = "sp00000000"


def test_run_daily_imports_original_owner_from_daily_owner():
    import ast

    host = Path(__file__).resolve().parents[1] / "host"
    launcher = ast.parse((host / "run-daily.py").read_bytes())
    modules = [
        node.module for node in ast.walk(launcher)
        if isinstance(node, ast.ImportFrom)
        and any(name.name == "original_owner" for name in node.names)
    ]
    assert modules == ["daily_owner"] * 8
    assert not (host / "daily_handoff.py").exists()


def oversized_launcher_bytes(host):
    launcher = (host / "run-daily.py").read_bytes()
    if len(launcher) <= 100_000:
        launcher += b"\n#" + b"x" * (100_000 - len(launcher)) + b"\n"
    return launcher


@pytest.mark.parametrize("launcher_form", ["literal", "imported"])
def test_host_prepare_loads_the_installed_space_and_packages_owner(
    tmp_path, monkeypatch, launcher_form,
):
    host = Path(__file__).resolve().parents[1] / "host"
    spec = importlib.util.spec_from_file_location(
        "prepare_candidate", host / "prepare.py"
    )
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    home = tmp_path.resolve() / "synthetic-home"
    config = home / ".config/trend-animals"
    release = config / "skill-releases" / PIN
    service = release / "services/trend_v3"
    service.mkdir(parents=True)
    shutil.copytree(host, service / "host")
    os.symlink(host.parent / "src", service / "src")
    existing = config / "run-daily.py"
    if launcher_form == "imported":
        existing.write_bytes(oversized_launcher_bytes(host))
        existing.chmod(0o700)
        assert existing.stat().st_size > 100_000
        (config / "daily_release.py").write_text(f"SPACE_ID = {SPACE!r}\n")
    else:
        existing.write_text(f"SPACE_ID = {SPACE!r}\n")
    initial = {p.name: p.read_bytes() for p in config.glob("*.py")}
    prior_job = home / "Library/LaunchAgents/com.ray.trend507-daily.plist"
    prior_job.parent.mkdir(parents=True)
    prior = {
        "Label": "com.ray.trend507-daily",
        "ProgramArguments": [str(existing)],
        "StartCalendarInterval": {"Hour": 8, "Minute": 30},
        "StandardErrorPath": str(home / "prior-daily.err"),
    }
    prior_job.write_bytes(plistlib.dumps(prior))
    original_plist = prior_job.read_bytes()
    output = tmp_path / "candidate"
    monkeypatch.setattr(Path, "home", classmethod(lambda _: home))
    monkeypatch.setattr(
        subprocess, "check_output",
        lambda command, **_: f"{PIN}\n" if "rev-parse" in command else "",
    )
    entry = service / "report_entry/generate.py"
    entry.parent.mkdir()
    missing_candidate = tmp_path / "missing-report-entry"
    with pytest.raises(ValueError, match="report_entry/generate.py is unavailable"):
        prepare.prepare(release, missing_candidate)
    assert not missing_candidate.exists()
    other = tmp_path / "outside-entry.py"
    other.write_text("# synthetic entry outside the release\n")
    entry.symlink_to(other)
    with pytest.raises(ValueError, match="path is not canonical"):
        prepare.prepare(release, missing_candidate)
    assert not missing_candidate.exists()
    entry.unlink()
    entry.write_text("# synthetic snapshot entry\n")
    assert prepare.prepare(release, output, with_schedule=True) == PIN
    assert {p.name for p in output.iterdir()} == {
        "daily_host.py", "daily_sync.py", "daily_paper.py", "daily_owner.py",
        "daily_release.py", "daily_wechat_probe.py", "daily_publisher.py",
        "run-daily.py", prior_job.name,
    }
    assert prior_job.read_bytes() == original_plist
    assert plistlib.loads((output / prior_job.name).read_bytes()) == prior | {
        "StartCalendarInterval": [{"Minute": 0}],
    }
    assert {p.name: p.read_bytes() for p in config.glob("*.py")} == initial
    assert f"SPACE_ID = {SPACE!r}" in (output / "daily_release.py").read_text()
    assert "PRIVATE_ENTRY_PIN" not in (output / "daily_release.py").read_text()
    prior_job.write_bytes(plistlib.dumps(prior | {"RunAtLoad": True}))
    with pytest.raises(ValueError, match="daily job identity or trigger"):
        prepare.prepare(
            release, tmp_path / "unsafe-candidate", with_schedule=True,
        )
    assert not (tmp_path / "unsafe-candidate").exists()

    # Only the prepared files and unchanged synthetic host dependencies are visible.
    install_home = tmp_path.resolve() / "candidate-home"
    install = install_home / ".config/trend-animals"
    shutil.copytree(output, install)
    (install / "daily_lifecycle.py").write_text(
        "atomic_json = record_launch = cleanup_old_tabs = None\n"
    )
    (install / "daily_support.py").write_text(
        "class SyncDenied(ValueError): pass\nretry_sync = sync_allowed = None\n"
    )
    environment = {"HOME": str(install_home), "PATH": os.defpath}
    for script in ("daily_host.py", "run-daily.py"):
        result = subprocess.run(
            [sys.executable, "-B", str(install / script), "--help"],
            capture_output=True, text=True, env=environment, timeout=10,
        )
        assert result.returncode == 0, result.stderr
    result = subprocess.run(
        [sys.executable, "-B", "-c", "import daily_owner, daily_wechat_probe"],
        cwd=install, capture_output=True, text=True, env=environment, timeout=10,
    )
    assert result.returncode == 0, result.stderr

    existing.chmod(0o720)
    writable_candidate = tmp_path / "writable-candidate"
    with pytest.raises(ValueError, match="not owner controlled"):
        prepare.prepare(release, writable_candidate)
    assert not writable_candidate.exists()
    existing.chmod(0o700)


def test_installed_space_and_config_guards_keep_ownership_symlink_and_other_size_limits(
    tmp_path, monkeypatch,
):
    host = Path(__file__).resolve().parents[1] / "host"
    spec = importlib.util.spec_from_file_location(
        "prepare_candidate", host / "prepare.py"
    )
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    home = tmp_path.resolve()
    config = home / ".config/trend-animals"
    config.mkdir(parents=True)
    launcher = config / "run-daily.py"
    source = oversized_launcher_bytes(host)
    launcher.write_bytes(source)
    launcher.chmod(0o700)
    assert launcher.stat().st_size > 100_000
    release = config / "daily_release.py"
    release_source = f"SPACE_ID = {SPACE!r}\n".encode()
    release.write_bytes(release_source)
    owner_error = "^existing host configuration is not owner controlled$"

    for mode in (0o720, 0o702):
        launcher.chmod(mode)
        with pytest.raises(ValueError, match=owner_error):
            prepare.installed_space(config)
        launcher.chmod(0o700)

    launcher.write_bytes(release_source + b"#" * 100_000)
    launcher.chmod(0o700)
    assert launcher.stat().st_size > 100_000
    assert prepare.installed_space(config) == SPACE
    uid = os.geteuid()
    with monkeypatch.context() as patch:
        patch.setattr(os, "geteuid", lambda: uid + 1)
        with pytest.raises(ValueError, match=owner_error):
            prepare.installed_space(config)
    launcher.write_bytes(source)

    original = config / "original-launcher.py"
    launcher.rename(original)
    launcher.symlink_to(original)
    with pytest.raises(ValueError, match="configuration path is not canonical"):
        prepare.installed_space(config)
    launcher.unlink()
    original.rename(launcher)

    launcher.rename(original)
    os.mkfifo(launcher, 0o700)
    with pytest.raises(ValueError, match=owner_error):
        prepare.installed_space(config)
    launcher.unlink()
    original.rename(launcher)

    launcher.write_bytes(source + b"\nSPACE_ID =\n")
    with pytest.raises(SyntaxError):
        prepare.installed_space(config)
    launcher.write_bytes(source)

    for invalid in (
        b"pass\n",
        b"SPACE_ID = 'invalid'\n",
        release_source * 2,
        release_source + b"from daily_release import SPACE_ID\n",
    ):
        launcher.write_bytes(invalid)
        with pytest.raises(ValueError, match="space authority is unavailable"):
            prepare.installed_space(config)
    launcher.write_bytes(source + b'\nraise RuntimeError("must not execute")\n')
    assert prepare.installed_space(config) == SPACE
    launcher.write_bytes(source)

    release.write_bytes(release_source + b"#" * 100_000)
    with pytest.raises(ValueError, match=owner_error):
        prepare.installed_space(config)
    release.write_bytes(release_source)

    lifecycle = config / "daily_lifecycle.py"
    lifecycle.write_bytes(b"#" * 100_001)
    with pytest.raises(ValueError, match=owner_error):
        prepare.lifecycle_candidate(config)
    lifecycle.unlink()

    job = home / "Library/LaunchAgents/com.ray.trend507-daily.plist"
    job.parent.mkdir(parents=True)
    prior = plistlib.dumps({
        "Label": "com.ray.trend507-daily",
        "ProgramArguments": [str(launcher)],
        "StartCalendarInterval": {"Minute": 0},
    })
    job.write_bytes(prior + b" " * 100_000)
    with pytest.raises(ValueError, match=owner_error):
        prepare.schedule_candidate(home)
    job.write_bytes(prior)


@pytest.mark.parametrize(("calendar", "extra", "valid"), [
    ({"Minute": 0}, {}, True),
    ([{"Minute": 0}], {}, True),
    ([{"Hour": 8, "Minute": 30}], {}, True),
    ([{"Minute": 0}, {"Hour": 8, "Minute": 30}], {}, True),
    ([{"Minute": 0}, {"Hour": 8, "Minute": 30}], {"StartInterval": 120}, True),
    ([{"Minute": 0}], {"StartInterval": 120}, False),
    ([{"Minute": 0}, {"Hour": 8, "Minute": 30}], {"StartInterval": 60}, False),
    ({"Hour": 8, "Minute": 30}, {"StartInterval": 120}, False),
    ([{"Minute": 0}], {"RunAtLoad": True}, False),
    ({"Minute": False}, {}, False),
    ({"Minute": 15}, {}, False),
])
def test_schedule_candidate_migrates_only_recognized_jobs(
    tmp_path, calendar, extra, valid,
):
    source = Path(__file__).resolve().parents[1] / "host/prepare.py"
    spec = importlib.util.spec_from_file_location("prepare_candidate", source)
    prepare = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(prepare)
    job = tmp_path / "Library/LaunchAgents/com.ray.trend507-daily.plist"
    job.parent.mkdir(parents=True)
    preserved = {
        "Label": "com.ray.trend507-daily",
        "ProgramArguments": [str(tmp_path / ".config/trend-animals/run-daily.py")],
        "StandardErrorPath": str(tmp_path / "prior-daily.err"),
    }
    original = plistlib.dumps(preserved | {"StartCalendarInterval": calendar} | extra)
    job.write_bytes(original)
    if valid:
        assert plistlib.loads(prepare.schedule_candidate(tmp_path)) == preserved | {
            "StartCalendarInterval": [{"Minute": 0}],
        }
    else:
        with pytest.raises(ValueError, match="daily job identity or trigger"):
            prepare.schedule_candidate(tmp_path)
    assert job.read_bytes() == original


@pytest.fixture
def launch_prompt(tmp_path, monkeypatch):
    service = Path(__file__).resolve().parents[1]
    host = service / "host"
    monkeypatch.syspath_prepend(str(host))
    # Stand in for trusted-host configuration, lifecycle and cloud access.
    monkeypatch.setitem(
        sys.modules,
        "daily_release",
        SimpleNamespace(PIN=PIN, SERVICE_ROOT=service, SPACE_ID=SPACE),
    )
    monkeypatch.setitem(
        sys.modules,
        "daily_lifecycle",
        SimpleNamespace(
            cleanup_old_tabs=lambda *_: None,
            record_launch=lambda *_: None,
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "daily_support",
        SimpleNamespace(sync_allowed=lambda *_: False),
    )
    monkeypatch.setitem(
        sys.modules,
        "daily_paper",
        SimpleNamespace(
            latest_report=lambda *_a, **_kw: pytest.fail("unexpected report lookup"),
        ),
    )
    monkeypatch.setitem(
        sys.modules,
        "daily_sync",
        SimpleNamespace(
            folder_identity=lambda *_: pytest.fail("unexpected cloud access"),
        ),
    )
    spec = importlib.util.spec_from_file_location(
        "daily_launcher", host / "run-daily.py"
    )
    launcher = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(launcher)

    codex = tmp_path / ".local/bin/codex"
    codex.parent.mkdir(parents=True)
    codex.touch(mode=0o700)
    sop = tmp_path / ".config/trend-animals/daily-report-sop.md"
    sop.parent.mkdir(parents=True)
    sop.write_text(f"skill-releases/{PIN}/\n")

    root = tmp_path / ".local/share/trend-animals"
    space = {
        "id": SPACE,
        "name": "trend_v3",
        "folder": str(root),
        "machine": None,
        "tabs": [],
    }
    launch_argv = []

    def herdr(argv, **kwargs):
        assert argv[0] == codex.with_name("herdr-app")
        if argv[1:] == ["ls"]:
            reply = {"spaces": [space]}
        else:
            assert argv[1:3] == ["do", "tab.new"] and len(argv) == 4
            request = json.loads(argv[3])
            launch_argv.append(request["argv"])
            space["tabs"].append(
                {
                    "name": request["name"],
                    "terminals": [{"pane": "pane", "terminal": "terminal"}],
                }
            )
            reply = {}
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(reply).encode())

    monkeypatch.setattr(subprocess, "run", herdr)

    class Clock(datetime):
        @classmethod
        def now(cls, _zone):
            return datetime.fromisoformat(f"{DAY}T09:27:45+08:00")

    monkeypatch.setattr(launcher, "datetime", Clock)
    cloud = tmp_path / "Library/Mobile Documents/com~apple~CloudDocs/trend_v3"
    cloud.mkdir(parents=True)

    def launch(*, smoke, existing_report=None):
        if existing_report is not None:
            path = root / "reports" / f"{DAY}.html"
            path.parent.mkdir(parents=True)
            path.write_bytes(existing_report)
        result = launcher.run(tmp_path, DAY, "daily-fixture", smoke)
        assert result.startswith("tab created;")
        [argv] = launch_argv
        assert argv[0] == str(codex)
        return argv[-1]

    return launch


@pytest.mark.parametrize("existing_report", [None, b"existing private HTML"])
def test_scheduled_prompt_uses_unified_hourly_entry(launch_prompt, existing_report):
    prompt = launch_prompt(smoke=False, existing_report=existing_report)

    prefix = (
        f"Initialize the scheduled daily session for {DAY} (Asia/Taipei). "
        "Original immutable host launch ID: "
    )
    assert prompt.startswith(prefix)
    launch = prompt.removeprefix(prefix).split(". ", 1)[0]
    assert len(launch) == 32 and f"--launch {launch}" in prompt
    assert "daily-report-sop.md" in prompt
    assert "trend-v3-daily-report/SKILL.md" in prompt
    assert "hourly_visual.py" in prompt and f"--slot {DAY}T09:00+08:00" in prompt
    assert "趋势动物Pro 的金融资产母榜" in prompt
    assert prompt.index("先读小时暂停状态") < prompt.index("金融资产母榜")
    assert "capture-frames" in prompt
    assert all(term not in prompt for term in (
        "prepare-capture", "stage-frames", "rebind-visual-evidence", "favorite-targets",
        "publish-report", "closeout", "held-exit-targets", "--builtin-calendars",
    ))
    for removed in ("08:30", "--formal", "paper_cli", "planning-only",
                    "T 日原 tab 新确认", "board-data API fallback"):
        assert removed not in prompt


def test_scheduled_prompt_mentions_probe_light_check_and_keeps_guards(launch_prompt):
    prompt = launch_prompt(smoke=False)
    status = "先在此命令后加 status；有暂停则停手"
    probe = "已有同启动完整母榜基线时可先交首屏给 probe"
    skip = "返回 unchanged 跳过其余母榜翻页"
    fallback = "仅无基线或返回 scan_required: true 时，滚完整榜交 board 和本轮画面 JSON"
    stop = "遇暂停或无效状态立即停手"
    assert (
        prompt.index(status) < prompt.index(probe) < prompt.index(skip)
        < prompt.index(fallback) < prompt.index(stop)
        < prompt.index("逐一提交 members")
    )
    for removed in ("08:30", "--formal", "paper_cli", "planning-only",
                    "T 日原 tab 新确认", "board-data API fallback"):
        assert removed not in prompt


def test_scheduled_prompt_runs_held_watch_independently_of_board(launch_prompt):
    prompt = launch_prompt(smoke=False)
    watch = prompt.split("逐一提交 members", 1)[1].split("`held-watch`", 1)
    assert len(watch) == 2
    for condition in ("母榜无变化", "没有候选", "BTC 未采完"):
        assert condition in watch[1]
    assert "官方详情页" in watch[1]


def test_scheduled_prompt_distinguishes_hk_result_and_reads_detail_code(launch_prompt):
    prompt = launch_prompt(smoke=False)
    assert "按 5 位代码搜索" in prompt
    assert "标着「港股」的唯一结果" in prompt
    assert "同名 A 股" in prompt
    assert "下滚到本品种行" in prompt and "NNNN.HK" in prompt
    assert "有温度和页脚的画面" in prompt


def test_smoke_prompt_preserves_offline_mode(launch_prompt):
    prompt = launch_prompt(smoke=True)

    assert "offline REHEARSAL" in prompt
    assert "invented UUP data" in prompt
    assert "Use no APIs, keys, external sources" in prompt
    assert "Use no remote resources" in prompt
    assert "WeChat" not in prompt
    assert "大类资产 → 金融资产" not in prompt
    assert "collection.py closeout" not in prompt


def test_scheduled_skill_documents_crypto_held_identity_and_availability():
    skill = Path(__file__).resolve().parents[1] / ".agents/skills/trend-v3-daily-report"
    text = skill.joinpath("SKILL.md").read_text()
    step = text.split("7. 主采集后", 1)[1].split("## 主机发布", 1)[0]
    assert "`platform_id`、`instrument_id` 都填页面实读的裸代码" in step
    assert "`code` 填 `CC.<裸代码>USDT`" in step
    assert "`SOL`、`SOL`、`CC.SOLUSDT`" in step
    assert (
        "定时采集核实加密、A 股和港股股票持仓，"
        "美股和反向 ETF 持仓取证仍暂停"
    ) in text
    assert "标着「港股」的唯一结果" in step
    assert "`source` 填有温度和页脚的画面" in step


def test_scheduled_skill_limits_linked_visual_workflow():
    skill = Path(__file__).resolve().parents[1] / ".agents/skills/trend-v3-daily-report"
    step = skill.joinpath("SKILL.md").read_text().split("### 登记本轮画面")[1]
    step = step.split("2. 当轮私有 JSON")[0]
    assert "定时 tab 只用其中的画面操作、等待和读屏记录规则" in step
    assert ("不执行其中的日历接入、持仓检查、"
            "`held-exit-targets`、`publish-report` 或出版步骤") in step
    assert "冲突时以本技能和主机指令为准" in step


def test_scheduled_prompt_includes_refresh_and_builtin_calendar_guidance(launch_prompt):
    prompt = launch_prompt(smoke=False)

    assert (
        prompt.index("先读小时暂停状态") < prompt.index("底栏「刷新」")
        < prompt.index("先交首屏给 probe")
    )
    assert "内置市场日历" not in prompt and "--builtin-calendars" not in prompt
