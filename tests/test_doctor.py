"""averif doctor names the missing tool and the fix."""

from __future__ import annotations

from pathlib import Path

from averif.cli import main
from averif.doctor import collect_checks, doctor_exit, format_doctor


def _missing(_name: str):
    raise ImportError(_name)


def test_missing_ngspice_fails_and_prints_the_fix(tmp_path: Path):
    checks = collect_checks(which=lambda _name: None, environ={}, cwd=tmp_path, importer=_missing)
    text = format_doctor(checks)
    assert doctor_exit(checks) == 1
    assert "ngspice: FAIL" in text
    assert "ngspice 42" in text
    assert "spectre: WARN" in text
    assert "Install Spectre" in text
    assert "rnl: WARN" in text
    assert "matplotlib: FAIL" in text
    assert "pip install matplotlib" in text
    assert "osdi: WARN" in text
    assert "iic-osic-tools" in text
    assert "setup_env" not in text


def test_present_tools_are_ok(tmp_path: Path):
    osdi = tmp_path / "osdi"
    osdi.mkdir()
    (osdi / "psp103.osdi").write_bytes(b"x")
    (osdi / "psp103_nqs.osdi").write_bytes(b"x")

    def which(name: str) -> str | None:
        return f"/usr/bin/{name}"

    checks = collect_checks(
        which=which,
        environ={"AVERIF_OSDI_DIR": str(osdi)},
        cwd=tmp_path,
        probe_ngspice=lambda _binary: (47, True),
    )
    by_name = {item.name: item for item in checks}
    assert by_name["ngspice"].status == "OK"
    assert "47" in by_name["ngspice"].detail
    assert by_name["spectre"].status == "OK"
    assert by_name["rnl"].status == "OK"
    assert by_name["osdi"].status == "OK"
    assert "setup_env" not in format_doctor(checks)


def test_old_ngspice_and_missing_osdi_warn(tmp_path: Path):
    def which(name: str) -> str | None:
        return "/usr/bin/ngspice" if name == "ngspice" else None

    old = collect_checks(which=which, environ={}, cwd=tmp_path, probe_ngspice=lambda _binary: (38, True))
    plain = collect_checks(which=which, environ={}, cwd=tmp_path, probe_ngspice=lambda _binary: (47, False))
    assert old[0].status == "WARN" and "42 or newer" in old[0].fix
    assert plain[0].status == "WARN" and "pre_osdi" in plain[0].fix
    assert doctor_exit(old) == 0


def test_osdi_probe_reads_the_specific_error(monkeypatch, tmp_path: Path):
    import subprocess

    from averif import doctor

    def fake_run(argv, **_kwargs):
        log = Path(argv[argv.index("-o") + 1])
        log.write_text(fake_run.log, encoding="utf-8")
        return subprocess.CompletedProcess(argv, 0, "", "")

    monkeypatch.setattr(doctor.subprocess, "run", fake_run)
    fake_run.log = "osdi: too few args.\nAVERIF_PROBE_DONE\n"
    assert doctor._ngspice_has_osdi("ngspice") is True
    fake_run.log = "pre_osdi: no such command available in ngspice\nAVERIF_PROBE_DONE\n"
    assert doctor._ngspice_has_osdi("ngspice") is False
    fake_run.log = "segmentation fault\n"
    assert doctor._ngspice_has_osdi("ngspice") is False


def test_cli_doctor_runs():
    code = main(["doctor"])
    assert code in (0, 1)
