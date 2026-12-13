"""design.toml schema, role resolution, and parameter parsing."""

from __future__ import annotations

import tomllib
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from averif.errors import ConfigError, PlanError
from averif.units import parse_value


class Design(BaseModel):
    """One circuit variant loaded from design.toml."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    root: Path
    """Project root (directory containing project.toml)."""
    design_dir: Path
    """Directory containing this design.toml (project root or designs/<name>/)."""
    path: Path
    name: str
    description: str = ""
    based_on: str | None = None
    netlist: Path
    testbenches: dict[str, Path]
    analyses: dict[str, str]
    roles: dict[str, str | list[str]]
    parameters: dict[str, float]
    parameter_text: dict[str, str]
    settings: dict[str, object] = Field(default_factory=dict)
    schematic: str | None = None

    def resolve_role(self, token: str) -> str:
        """Map `role:name` to a netlist identifier. Other names pass through."""
        if not token.startswith("role:"):
            return token
        key = token.split(":", 1)[1]
        if key not in self.roles:
            raise PlanError(f"{self.path}: unknown role {key!r}")
        value = self.roles[key]
        if isinstance(value, list):
            if not value:
                raise PlanError(f"{self.path}: role {key!r} is empty")
            return str(value[0])
        return str(value)

    def testbench_for(self, analysis: str, tb: str | None = None) -> tuple[str, Path]:
        if tb is not None:
            if tb not in self.testbenches:
                raise PlanError(f"{self.path}: unknown testbench {tb!r}")
            return tb, self.testbenches[tb]
        if analysis not in self.analyses:
            raise PlanError(f"{self.path}: unknown analysis {analysis!r}")
        key = self.analyses[analysis]
        if key not in self.testbenches:
            raise PlanError(f"{self.path}: analysis {analysis!r} points at unknown testbench {key!r}")
        return key, self.testbenches[key]

    def analysis_template(self, analysis: str, tb: str | None = None) -> Path | None:
        """Optional `analyses/<name>.cir` or `.scs` template, if the project has one."""
        key, tb_path = self.testbench_for(analysis, tb=tb)
        suffix = tb_path.suffix or ".cir"
        candidate = self.root / "analyses" / f"{analysis}{suffix}"
        if candidate.is_file():
            return candidate
        alt = self.root / "analyses" / f"{key}{suffix}"
        if alt.is_file():
            return alt
        return None


def _resolve(project_root: Path, design_dir: Path, value: str) -> Path:
    """Resolve a path from design.toml against design_dir, then project root."""
    path = Path(value).expanduser()
    if path.is_absolute():
        return path
    from_design = (design_dir / path).resolve()
    if from_design.is_file() or from_design.is_dir():
        return from_design
    return (project_root / path).resolve()


def discover_design_tomls(project_root: Path) -> list[Path]:
    """Return design.toml paths for flat or multi-design layouts (not both)."""
    root = Path(project_root).resolve()
    flat = root / "design.toml"
    designs_dir = root / "designs"
    multi: list[Path] = []
    if designs_dir.is_dir():
        multi = sorted(
            path
            for path in designs_dir.glob("*/design.toml")
            if path.is_file()
        )
    if flat.is_file() and multi:
        raise ConfigError(
            f"{root}: both design.toml and designs/*/design.toml found; use one layout"
        )
    if multi:
        return multi
    if flat.is_file():
        return [flat]
    raise ConfigError(f"missing {flat} (or designs/<name>/design.toml under {root})")


def list_designs(project_root: Path) -> list[tuple[str, Path, str | None]]:
    """Return ``(name, design.toml path, based_on)`` for every design, sorted by name."""
    rows: list[tuple[str, Path, str | None]] = []
    for path in discover_design_tomls(project_root):
        data = _read_toml(path)
        name = data.get("name")
        if not name:
            raise ConfigError(f"{path}: missing name")
        based = data.get("based_on")
        rows.append((str(name), path, str(based) if based else None))
    names = [row[0] for row in rows]
    if len(names) != len(set(names)):
        dupes = sorted({n for n in names if names.count(n) > 1})
        raise ConfigError(f"{project_root}: duplicate design name(s): {', '.join(dupes)}")
    rows.sort(key=lambda row: row[0])
    return rows


def has_design_layout(project_root: Path) -> bool:
    """True if this directory looks like an averif project with at least one design."""
    root = Path(project_root)
    if not (root / "project.toml").is_file():
        return False
    try:
        discover_design_tomls(root)
    except ConfigError:
        return False
    return True


def load_design(root: Path, expected_name: str | None = None) -> Design:
    """Load a design by name from flat ``design.toml`` or ``designs/<name>/design.toml``."""
    root = Path(root).resolve()
    rows = list_designs(root)
    if expected_name is None:
        if len(rows) != 1:
            names = ", ".join(name for name, _, _ in rows)
            raise ConfigError(f"{root}: multiple designs ({names}); pass a design name")
        path = rows[0][1]
    else:
        matches = [path for name, path, _ in rows if name == expected_name]
        if not matches:
            known = ", ".join(name for name, _, _ in rows) or "(none)"
            raise ConfigError(f"{root}: unknown design {expected_name!r}; known: {known}")
        path = matches[0]
    return _load_design_file(root, path, expected_name=expected_name)


def _read_toml(path: Path) -> dict:
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc


_DESIGN_KEYS = frozenset(
    {
        "name",
        "description",
        "based_on",
        "netlist",
        "schematic",
        "testbenches",
        "analyses",
        "roles",
        "parameters",
        "sizing",
        "settings",
    }
)


def _load_design_file(project_root: Path, path: Path, *, expected_name: str | None) -> Design:
    data = _read_toml(path)
    extra = sorted(set(data) - _DESIGN_KEYS)
    if extra:
        raise ConfigError(f"{path}: unknown design.toml key(s): {', '.join(extra)}")
    design_dir = path.parent.resolve()
    name = data.get("name")
    if not name:
        raise ConfigError(f"{path}: missing name")
    if expected_name is not None and str(name) != expected_name:
        raise ConfigError(f"{path}: design name is {name!r}, not {expected_name!r}")
    netlist = data.get("netlist")
    if not netlist:
        raise ConfigError(f"{path}: missing netlist")

    raw_tb = data.get("testbenches") or {}
    raw_an = data.get("analyses") or {}
    raw_roles = data.get("roles") or {}
    raw_params = data.get("parameters") or {}
    if not isinstance(raw_tb, dict) or not isinstance(raw_an, dict):
        raise ConfigError(f"{path}: [testbenches] and [analyses] must be tables")
    if not isinstance(raw_params, dict):
        raise ConfigError(f"{path}: [parameters] must be a table")

    parameters: dict[str, float] = {}
    parameter_text: dict[str, str] = {}
    for key, value in raw_params.items():
        parameter_text[str(key)] = str(value)
        try:
            parameters[str(key)] = parse_value(value)
        except ValueError as exc:
            raise ConfigError(f"{path}: [parameters].{key}: {exc}") from exc

    roles: dict[str, str | list[str]] = {}
    for key, value in raw_roles.items():
        if isinstance(value, list):
            roles[str(key)] = [str(item) for item in value]
        else:
            roles[str(key)] = str(value)

    based = data.get("based_on")
    schematic = data.get("schematic")
    design = Design(
        root=project_root.resolve(),
        design_dir=design_dir,
        path=path.resolve(),
        name=str(name),
        description=str(data.get("description") or ""),
        based_on=str(based) if based else None,
        netlist=_resolve(project_root, design_dir, str(netlist)),
        testbenches={
            str(key): _resolve(project_root, design_dir, str(value)) for key, value in raw_tb.items()
        },
        analyses={str(key): str(value) for key, value in raw_an.items()},
        roles=roles,
        parameters=parameters,
        parameter_text=parameter_text,
        settings=dict(data.get("settings") or {}),
        schematic=str(schematic) if schematic else None,
    )
    for label, file_path in [("netlist", design.netlist), *design.testbenches.items()]:
        if not file_path.is_file():
            raise ConfigError(f"{path}: {label} file does not exist: {file_path}")
    if design.based_on is not None:
        known = {name for name, _, _ in list_designs(project_root)}
        if design.based_on not in known:
            raise ConfigError(
                f"{path}: based_on={design.based_on!r} is not a design in this project"
            )
        if design.based_on == design.name:
            raise ConfigError(f"{path}: based_on cannot refer to itself")
    return design
