"""MOS instance table from the design netlist after `{name}` substitution.

The table is the deck text with design parameters filled in. It does not expand
PDK subcircuits. Area and perimeter numbers are SI (m² and m), parsed from the
netlist suffix, so a Spectre `f` is femto and not a farad.
"""

from __future__ import annotations

from pathlib import Path

from averif.render import referenced_tokens, substitute
from averif.units import format_compact, parse_value

_COLUMNS = ("w", "l", "m", "mf", "ad", "as", "pd", "ps")


def write_devices(
    directory: Path,
    netlist: Path,
    parameters: dict[str, float],
    *,
    design_name: str,
) -> Path:
    """Write ``devices.md`` next to the scorecard."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "devices.md"
    path.write_text(
        render_devices(netlist, parameters, design_name=design_name),
        encoding="utf-8",
    )
    return path


def render_devices(netlist: Path, parameters: dict[str, float], *, design_name: str) -> str:
    """Markdown device table for one substituted netlist."""
    netlist = Path(netlist)
    if not netlist.is_file():
        return f"# Devices: {design_name}\n\nNetlist not found: `{netlist}`\n"
    raw = netlist.read_text(encoding="utf-8")
    text = _substitute_parameters(raw, parameters, source=netlist.name)
    sections = _mos_sections(text)
    lines = [
        f"# Devices: {design_name}",
        "",
        f"Substituted from `{netlist.name}` with this invocation's parameters. "
        "Blank cells were not in the netlist. "
        "`w` and `l` are metres; `ad` and `as` are m²; `pd` and `ps` are metres.",
        "",
    ]
    if not any(rows for _name, rows in sections):
        lines.append("(no MOS instances)")
        lines.append("")
        return "\n".join(lines)
    for name, rows in sections:
        if not rows:
            continue
        title = "Top" if name == "top" else name
        lines.extend([f"## {title}", ""])
        lines.extend(_table(rows))
        lines.append("")
    return "\n".join(lines)


def _substitute_parameters(text: str, parameters: dict[str, float], *, source: str) -> str:
    """Fill `{parameter}` tokens. Other `{identifiers}` stay as written."""
    values = {name: format_compact(float(value)) for name, value in parameters.items()}
    for token in referenced_tokens(text):
        values.setdefault(token, "{" + token + "}")
    return substitute(text, values, source=source)


def _mos_sections(text: str) -> list[tuple[str, list[dict[str, str]]]]:
    sections: list[tuple[str, list[dict[str, str]]]] = []
    current_name = "top"
    current: list[dict[str, str]] = []
    stack: list[tuple[str, list[dict[str, str]]]] = [("top", current)]
    for line in _logical_lines(text):
        tokens = _tokenize(line)
        if not tokens:
            continue
        head = tokens[0].lower()
        if head in {".subckt", "subckt"} and len(tokens) >= 2:
            current = []
            current_name = tokens[1]
            stack.append((current_name, current))
            continue
        if head in {".ends", "ends"} and len(stack) > 1:
            name, rows = stack.pop()
            sections.append((name, rows))
            current_name, current = stack[-1]
            continue
        row = _mos_row(tokens)
        if row is not None:
            current.append(row)
    if stack and stack[0][1]:
        sections.insert(0, stack[0])
    for name, rows in stack[1:]:
        if rows:
            sections.append((name, rows))
    return sections


def _logical_lines(text: str) -> list[str]:
    logical: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("+") and logical:
            logical[-1] = f"{logical[-1]} {stripped[1:].strip()}"
        else:
            logical.append(raw)
    return logical


def _tokenize(line: str) -> list[str]:
    for marker in ("//",):
        index = line.find(marker)
        if index >= 0:
            line = line[:index]
    if "$" in line:
        line = line.split("$", 1)[0]
    line = line.strip()
    if not line or line.startswith("*"):
        return []
    tokens: list[str] = []
    buffer: list[str] = []
    index = 0
    while index < len(line):
        char = line[index]
        if char == "(":
            if buffer:
                tokens.append("".join(buffer))
                buffer = []
            end = line.find(")", index)
            if end < 0:
                tokens.append(line[index:])
                return tokens
            tokens.append(line[index : end + 1])
            index = end + 1
            continue
        if char.isspace():
            if buffer:
                tokens.append("".join(buffer))
                buffer = []
            index += 1
            continue
        buffer.append(char)
        index += 1
    if buffer:
        tokens.append("".join(buffer))
    return tokens


def _mos_row(tokens: list[str]) -> dict[str, str] | None:
    name = tokens[0]
    if name.startswith(".") or name.lower() in {"subckt", "ends", "include", "parameters", "model"}:
        return None
    rest = tokens[1:]
    terminals: list[str] = []
    if rest and rest[0].startswith("(") and rest[0].endswith(")"):
        terminals = rest[0][1:-1].split()
        rest = rest[1:]
    positional: list[str] = []
    params: dict[str, str] = {}
    for token in rest:
        if "=" in token:
            key, value = token.split("=", 1)
            params[key.lower()] = value
        else:
            positional.append(token)
    if terminals:
        model = positional[0] if positional else ""
    elif positional:
        model = positional[-1]
        terminals = positional[:-1]
    else:
        return None
    prefix = name[0].upper()
    model_name = model.lower()
    if prefix == "M":
        keep = True
    elif prefix == "X" and "mos" in model_name:
        keep = True
    else:
        keep = False
    if not keep or not model:
        return None
    row = {
        "instance": name,
        "model": model,
        "terminals": " ".join(terminals),
    }
    for key in _COLUMNS:
        row[key] = _show(params.get(key, ""))
    return row


def _show(raw: str) -> str:
    if not raw:
        return "—"
    try:
        return format_compact(parse_value(raw))
    except ValueError:
        return raw


def _table(rows: list[dict[str, str]]) -> list[str]:
    header = (
        "| Instance | Model | Terminals | w | l | m | mf | ad | as | pd | ps |",
        "| :--- | :--- | :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    )
    body = []
    for row in rows:
        cells = [
            f"`{row['instance']}`",
            f"`{row['model']}`",
            f"`{row['terminals']}`",
            *(row[key] for key in _COLUMNS),
        ]
        body.append("| " + " | ".join(cells) + " |")
    return [*header, *body]
