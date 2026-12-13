"""Every subcommand explains itself in --help."""

import pytest

from averif.cli import main

# One-liners shown by `averif --help`.
SUMMARIES = {
    "list": "Print designs, checks, measures, analyses, testbenches, or labels",
    "guide": "Print the bundled reference guide and live averif.lib catalog (for humans and LLMs)",
    "skill": "Install or locate the packaged averif Agent Skill (SKILL.md)",
    "plan": "Expand checks into a plan without simulating",
    "run": "Simulate, measure, and write scorecard.md",
    "sim": "Render one analysis, run it, and print the waves or operating point",
    "sweep": "Sweep design parameters and write a sensitivity table",
    "check": "Recompute measures from cached waveforms",
    "status": "Show live progress.txt for an invocation (default: latest)",
    "show": "Print scorecard.md for an invocation (default: latest)",
    "why": "Show failing conditions, a short reason, and the sim log for one check",
    "report": "Regenerate scorecard.md and assets/ for an invocation",
    "keep": "Pin an invocation under a named label and postfix its directory (defaults to latest)",
    "compare": "Compare two or more scorecards and write compare.md under the last",
    "publish": "Copy scorecard.md and assets/ into reports/",
    "cache": "Manage the local waveform cache",
}

# A sentence from `averif <command> --help` that states what the command does.
DETAILS = {
    "list": "Print one table for the project in the current directory",
    "guide": "Print the bundled averif reference",
    "skill": "Subcommands: install, path.",
    "plan": "Does not run a simulator.",
    "run": "A written scorecard retargets the latest label.",
    "sim": "Does not plan checks or write a scorecard",
    "sweep": "write the sensitivity table in scorecard.md.",
    "check": "Does not start new simulations.",
    "status": "Show live progress.txt for an invocation (default: latest)",
    "show": "Print the rendered scorecard.md of an invocation (default: latest)",
    "why": "Show failing conditions, a short reason, and the sim log for one check",
    "report": "Does not simulate.",
    "keep": "Pin an invocation under a named label and postfix its directory (defaults to latest)",
    "compare": "The first invocation is the baseline.",
    "publish": "into a directory you can commit.",
    "cache": "Subcommands: gc.",
}


def _flat(text: str) -> str:
    """Collapse argparse's terminal wrapping so assertions see the sentence."""
    return " ".join(text.split())


def test_root_help_names_every_command(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["--help"])
    assert caught.value.code == 0
    text = _flat(capsys.readouterr().out)
    for name, summary in SUMMARIES.items():
        assert name in text
        assert summary in text


@pytest.mark.parametrize("name", sorted(DETAILS))
def test_subcommand_help_states_what_it_does(name: str, capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main([name, "--help"])
    assert caught.value.code == 0
    text = _flat(capsys.readouterr().out)
    assert f"usage: averif {name}" in text
    assert DETAILS[name] in text


def test_plan_check_and_report_document_their_arguments(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit):
        main(["plan", "--help"])
    plan = _flat(capsys.readouterr().out)
    assert "Run only this corner" in plan
    assert "Parameter override k=v" in plan

    with pytest.raises(SystemExit):
        main(["check", "--help"])
    check = _flat(capsys.readouterr().out)
    assert "--from INVOCATION" in check
    assert "Invocation path, directory name, or label to remeasure" in check

    with pytest.raises(SystemExit):
        main(["list", "--help"])
    assert "What to list" in _flat(capsys.readouterr().out)

    with pytest.raises(SystemExit):
        main(["report", "--help"])
    assert "Invocation path, directory name, or label" in _flat(capsys.readouterr().out)


def test_subcommand_error_prints_subcommand_usage(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        main(["sim", "-a", "ac", "--not-a-real-flag"])
    assert caught.value.code == 3
    err = capsys.readouterr().err
    assert "usage: averif sim" in err
    assert "unrecognized arguments: --not-a-real-flag" in err
    assert "averif sim --help" in err


def test_design_flag_and_aliases_work_across_commands(tmp_path, monkeypatch, capsys) -> None:
    import shutil
    from pathlib import Path

    examples = Path(__file__).resolve().parents[1] / "examples"
    (tmp_path / "pdk").symlink_to(examples / "pdk")
    proj = tmp_path / "ihp_ota_basic"
    shutil.copytree(examples / "ihp_ota_basic", proj, ignore=shutil.ignore_patterns("store", "reports", "__pycache__"))
    monkeypatch.chdir(proj)

    # --design / -d works on plan, run, sim (alongside positional design), plus --simulator & -a.
    assert main(["plan", "--design", "ota_5t", "--only", "S1"]) == 0
    assert main(["run", "-d", "ota_5t", "--only", "S1", "--simulator", "fake"]) in (0, 1)
    assert main(["sim", "--design", "ota_5t", "-a", "ac", "--simulator", "fake"]) == 0
    # Positional + matching --design is allowed; conflicting values fail cleanly.
    assert main(["plan", "ota_5t", "--design", "ota_5t", "--only", "S1"]) == 0
    capsys.readouterr()
    assert main(["plan", "ota_5t", "--design", "ota_5t_wide"]) == 3
    assert "design specified twice" in capsys.readouterr().err

    # check, report, publish all default to latest when invocation is omitted.
    assert main(["check"]) in (0, 1)
    assert main(["check", "latest"]) in (0, 1)
    assert main(["check", "--from", "latest"]) in (0, 1)
    assert main(["report"]) == 0
    assert main(["publish"]) == 0
    capsys.readouterr()
    assert main(["check", "latest", "--from", "other"]) == 3
    assert "invocation specified twice" in capsys.readouterr().err


def test_guide_list_lib_and_skill_install_work_outside_project(tmp_path, monkeypatch, capsys) -> None:
    # Run from an empty temp directory (simulating a fresh PyPI install outside any averif repo).
    monkeypatch.chdir(tmp_path)

    assert main(["list", "lib"]) == 0
    lib_out = capsys.readouterr().out
    assert "dc_gain" in lib_out
    assert "tian_phase_margin" in lib_out
    assert "min_saturation_margin" in lib_out

    for topic, expected in [
        ("overview", "Session Retrospective"),
        ("cli", "averif sim"),
        ("project", "stb_tian.cir"),
        ("api", "SyntheticContext"),
        ("lib", "lib.min_saturation_margin"),
        ("all", "Protect circuit & PDK IP"),
    ]:
        assert main(["guide", topic]) == 0
        out = capsys.readouterr().out
        assert expected in out

    assert main(["skill", "path"]) == 0
    skill_path = capsys.readouterr().out.strip()
    assert (tmp_path / skill_path / "SKILL.md").is_file()

    # No implicit Cursor default: omitting both --target and --dest fails cleanly.
    capsys.readouterr()
    assert main(["skill", "install"]) == 3
    err = capsys.readouterr().err
    assert "--target" in err and "--dest" in err

    # Explicit --target agents installs into .agents/skills/averif with generated cli.md & api.md.
    assert main(["skill", "install", "--target", "agents"]) == 0
    installed = tmp_path / ".agents" / "skills" / "averif"
    assert (installed / "SKILL.md").is_file()
    assert (installed / "references" / "cli.md").is_file()
    assert (installed / "references" / "api.md").is_file()
    capsys.readouterr()
    assert main(["skill", "install", "--target", "agents"]) == 3
    assert "--force" in capsys.readouterr().err
    assert main(["skill", "install", "--target", "agents", "--force"]) == 0

    # Other explicit targets and --dest work too.
    assert main(["skill", "install", "--target", "claude"]) == 0
    assert (tmp_path / ".claude" / "skills" / "averif" / "SKILL.md").is_file()
    assert main(["skill", "install", "--target", "cursor"]) == 0
    assert (tmp_path / ".cursor" / "skills" / "averif" / "SKILL.md").is_file()
    custom = tmp_path / "custom_skill"
    assert main(["skill", "install", "--dest", str(custom)]) == 0
    assert (custom / "SKILL.md").is_file()
