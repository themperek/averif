"""project.toml schema and loader."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from averif.errors import ConfigError

# Used when project.toml has no [corners] table. No model file is included.
NOMINAL_CORNER = "nominal"
DEFAULT_TIMEOUT_S = 600

_TOP_KEYS = frozenset({"project", "simulator", "corners", "store", "simulation", "units"})
_PROJECT_KEYS = frozenset({"name", "description"})
_SIMULATOR_KEYS = frozenset({"default", "setup", "max_jobs", "timeout", "slots_dir", "ngspice", "spectre", "vacask", "fake"})
_NGSPICE_KEYS = frozenset({"binary", "options", "num_threads"})
_SPECTRE_KEYS = frozenset({"binary", "options", "rawfmt", "verilog_a", "license_check", "license_check_timeout"})
_VACASK_KEYS = frozenset({"binary", "options", "num_threads", "blas_threads"})
_FAKE_KEYS = frozenset({"model"})
_CORNERS_KEYS = frozenset({"default", "files", "ngspice", "spectre", "vacask"})
_STORE_KEYS = frozenset({"path"})
_SIMULATION_KEYS = frozenset({"save"})


class ProjectConfig(BaseModel):
    """Resolved project configuration. Paths are absolute."""

    model_config = ConfigDict(extra="forbid")

    root: Path
    name: str
    simulator_default: str = "ngspice"
    simulator_setup: str = ""
    max_jobs: int = 1
    timeout_s: int = DEFAULT_TIMEOUT_S
    slots_dir: str = "~/.averif/slots"
    ngspice_binary: str = "ngspice"
    ngspice_options: dict[str, str] = Field(default_factory=dict)
    # None when [simulator.ngspice].num_threads is unset: ngspice's own
    # default applies and averif emits no thread setting.
    ngspice_num_threads: int | None = None
    spectre_binary: str = "spectre"
    spectre_license_check: Path | None = None
    spectre_license_check_timeout: int = 1800
    spectre_options: dict[str, str] = Field(default_factory=dict)
    spectre_rawfmt: str = "psfbin"
    spectre_verilog_a: list[Path] = Field(default_factory=list)
    vacask_binary: str = "vacask"
    vacask_options: dict[str, str] = Field(default_factory=dict)
    vacask_num_threads: int | None = None
    vacask_blas_threads: int | None = None
    corners_default: list[str] = Field(default_factory=lambda: [NOMINAL_CORNER])
    corner_files: dict[str, Path] = Field(default_factory=dict)
    ngspice_corner_files: dict[str, Path] = Field(default_factory=dict)
    vacask_corner_files: dict[str, Path] = Field(default_factory=dict)
    # Set only by [simulator.fake] model = "ota" | "comparator".
    fake_model: str | None = None
    # Nets or roles `simulate` keeps when the caller passes no save list.
    simulation_save: list[str] = Field(default_factory=list)
    units: dict[str, Any] = Field(default_factory=dict)
    store_path: Path

    def corner_file(self, corner: str, simulator: str) -> Path | None:
        """Return the corner deck, or None when this project has no corner files."""
        if simulator == "ngspice" and corner in self.ngspice_corner_files:
            return self.ngspice_corner_files[corner]
        if simulator == "vacask" and corner in self.vacask_corner_files:
            return self.vacask_corner_files[corner]
        if corner in self.corner_files:
            return self.corner_files[corner]
        if (
            corner == NOMINAL_CORNER
            and not self.corner_files
            and not self.ngspice_corner_files
            and not self.vacask_corner_files
        ):
            return None
        raise ConfigError(f"{self.root / 'project.toml'}: unknown corner {corner!r}")


def _as_path(root: Path, value: str) -> Path:
    path = Path(value).expanduser()
    if not path.is_absolute():
        path = (root / path).resolve()
    return path


def _check_keys(path: Path, section: str, mapping: dict[str, Any], allowed: frozenset[str]) -> None:
    extra = sorted(set(mapping) - allowed)
    if extra:
        prefix = f"[{section}]" if section else "top-level"
        raise ConfigError(f"{path}: unknown {prefix} key(s): {', '.join(extra)}")


def _table(path: Path, parent: dict[str, Any], key: str, label: str) -> dict[str, Any]:
    raw = parent.get(key)
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: [{label}] must be a table")
    return raw


def _positive_int(path: Path, value: Any, label: str) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"{path}: {label} must be an integer, got {value!r}") from exc
    if number < 1:
        raise ConfigError(f"{path}: {label} must be >= 1, got {number}")
    return number


def _options_map(path: Path, section: dict[str, Any], label: str) -> dict[str, str]:
    raw = section.get("options")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise ConfigError(f"{path}: [{label}].options must be a table")
    return {str(key): str(val) for key, val in raw.items()}


def load_project_config(root: Path) -> ProjectConfig:
    """Load and validate `project.toml` from a project directory."""
    path = root / "project.toml"
    if not path.is_file():
        raise ConfigError(f"missing {path}")
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc

    _check_keys(path, "", data, _TOP_KEYS)
    project = _table(path, data, "project", "project")
    _check_keys(path, "project", project, _PROJECT_KEYS)

    simulator = _table(path, data, "simulator", "simulator")
    _check_keys(path, "simulator", simulator, _SIMULATOR_KEYS)
    timeout_s = simulator.get("timeout", DEFAULT_TIMEOUT_S)
    if type(timeout_s) is not int or timeout_s < 0:
        raise ConfigError(f"{path}: simulator.timeout must be a non-negative integer, got {timeout_s!r}")
    ngspice = _table(path, simulator, "ngspice", "simulator.ngspice")
    _check_keys(path, "simulator.ngspice", ngspice, _NGSPICE_KEYS)
    spectre = _table(path, simulator, "spectre", "simulator.spectre")
    _check_keys(path, "simulator.spectre", spectre, _SPECTRE_KEYS)
    license_check = spectre.get("license_check")
    if license_check is not None and (not isinstance(license_check, str) or not license_check.strip()):
        raise ConfigError(f"{path}: simulator.spectre.license_check must be a non-empty script path")
    check_timeout = spectre.get("license_check_timeout", 1800)
    if type(check_timeout) is not int or check_timeout < 1:
        raise ConfigError(f"{path}: simulator.spectre.license_check_timeout must be a positive integer")
    vacask = _table(path, simulator, "vacask", "simulator.vacask")
    _check_keys(path, "simulator.vacask", vacask, _VACASK_KEYS)
    fake = _table(path, simulator, "fake", "simulator.fake")
    _check_keys(path, "simulator.fake", fake, _FAKE_KEYS)

    corners_omitted = "corners" not in data
    corners = _table(path, data, "corners", "corners")
    _check_keys(path, "corners", corners, _CORNERS_KEYS)
    corners_ngspice = _table(path, corners, "ngspice", "corners.ngspice")
    corners_vacask = _table(path, corners, "vacask", "corners.vacask")
    store = _table(path, data, "store", "store")
    _check_keys(path, "store", store, _STORE_KEYS)
    simulation = _table(path, data, "simulation", "simulation")
    _check_keys(path, "simulation", simulation, _SIMULATION_KEYS)
    units = _table(path, data, "units", "units")

    name = project.get("name")
    if not name:
        raise ConfigError(f"{path}: missing [project].name")

    def file_map(section: dict[str, Any], label: str) -> dict[str, Path]:
        files = section.get("files") or {}
        if not isinstance(files, dict):
            raise ConfigError(f"{path}: [{label}].files must be a table")
        return {str(key): _as_path(root, str(value)) for key, value in files.items()}

    corner_files = file_map(corners, "corners")
    ngspice_corner_files = file_map(corners_ngspice, "corners.ngspice")
    vacask_corner_files = file_map(corners_vacask, "corners.vacask")
    if corners_omitted and not corner_files and not ngspice_corner_files and not vacask_corner_files:
        corners_default = [NOMINAL_CORNER]
    else:
        corners_default = [str(item) for item in corners.get("default", ["tt"])]

    fake_model = fake.get("model")
    if fake_model is not None:
        fake_model = str(fake_model)
        if fake_model not in {"ota", "comparator"}:
            raise ConfigError(
                f"{path}: [simulator.fake] model must be \"ota\" or \"comparator\", got {fake_model!r}"
            )

    raw_va = spectre.get("verilog_a") or []
    if not isinstance(raw_va, list):
        raise ConfigError(f"{path}: [simulator.spectre].verilog_a must be a list")
    spectre_verilog_a: list[Path] = []
    for item in raw_va:
        if not isinstance(item, str) or not item.strip():
            raise ConfigError(
                f"{path}: [simulator.spectre].verilog_a entries must be non-empty paths"
            )
        spectre_verilog_a.append(_as_path(root, item.strip()))

    store_rel = store.get("path", "store")
    store_path = _as_path(root, str(store_rel))
    return ProjectConfig(
        root=root.resolve(),
        name=str(name),
        simulator_default=str(simulator.get("default", "ngspice")),
        simulator_setup=str(simulator.get("setup") or ""),
        max_jobs=int(simulator.get("max_jobs", 1)),
        timeout_s=timeout_s,
        slots_dir=str(simulator.get("slots_dir", "~/.averif/slots")),
        ngspice_binary=str(ngspice.get("binary", "ngspice")),
        ngspice_options=_options_map(path, ngspice, "simulator.ngspice"),
        ngspice_num_threads=(
            None
            if ngspice.get("num_threads") is None
            else _positive_int(
                path, ngspice.get("num_threads"), "simulator.ngspice.num_threads"
            )
        ),
        spectre_binary=str(spectre.get("binary", "spectre")),
        spectre_license_check=_as_path(root, license_check) if license_check else None,
        spectre_license_check_timeout=check_timeout,
        spectre_options=_options_map(path, spectre, "simulator.spectre"),
        spectre_rawfmt=str(spectre.get("rawfmt", "psfbin")),
        spectre_verilog_a=spectre_verilog_a,
        vacask_binary=str(vacask.get("binary", "vacask")),
        vacask_options=_options_map(path, vacask, "simulator.vacask"),
        vacask_num_threads=(
            None
            if vacask.get("num_threads") is None
            else _positive_int(
                path, vacask.get("num_threads"), "simulator.vacask.num_threads"
            )
        ),
        vacask_blas_threads=(
            None
            if vacask.get("blas_threads") is None
            else _positive_int(
                path, vacask.get("blas_threads"), "simulator.vacask.blas_threads"
            )
        ),
        corners_default=corners_default,
        corner_files=corner_files,
        ngspice_corner_files=ngspice_corner_files,
        vacask_corner_files=vacask_corner_files,
        fake_model=fake_model,
        simulation_save=_save_list(path, simulation),
        units=dict(units),
        store_path=store_path,
    )


def _save_list(path: Path, simulation: dict[str, Any]) -> list[str]:
    """Optional `[simulation] save` tokens. Empty means the caller default."""
    raw = simulation.get("save", [])
    if raw is None:
        return []
    if isinstance(raw, str):
        return [part.strip() for part in raw.split(",") if part.strip()]
    if isinstance(raw, list):
        return [str(item).strip() for item in raw if str(item).strip()]
    raise ConfigError(f"{path}: [simulation].save must be a list of nets or roles")
