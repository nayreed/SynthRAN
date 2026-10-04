"""Static source analysis shared by the inventory, layering and runtime guards."""

from __future__ import annotations

import ast
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import re
import subprocess

ROOT = Path(__file__).resolve().parents[2]
FROZEN_PREFIXES = ("synthran/model/", "synthran/ambient_iot/")
DYNAMIC_IMPORTERS = {"import_module", "__import__", "run_module", "run_path"}


@dataclass(frozen=True)
class ImportEdge:
    source: str
    target: str
    line: int
    lazy: bool


@lru_cache(maxsize=None)
def tracked_files(*prefixes: str) -> tuple[str, ...]:
    output = subprocess.run(
        [
            "git",
            "ls-files",
            "--cached",
            "--others",
            "--exclude-standard",
            "--",
            *prefixes,
        ],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    return tuple(sorted(output.split()))


def module_name(relative: str) -> str:
    name = relative.removesuffix(".py").replace("/", ".")
    return name.removesuffix(".__init__")


@lru_cache(maxsize=None)
def module_files() -> dict[str, str]:
    """Every tracked Python module in the package, frozen modules included."""

    return {
        module_name(path): path
        for path in tracked_files("synthran")
        if path.endswith(".py")
    }


def non_frozen_modules() -> list[str]:
    return sorted(
        name
        for name, path in module_files().items()
        if not path.startswith(FROZEN_PREFIXES)
    )


def is_package(name: str) -> bool:
    return module_files().get(name, "").endswith("__init__.py")


@lru_cache(maxsize=None)
def parse(relative: str) -> ast.Module:
    return ast.parse((ROOT / relative).read_text(encoding="utf-8"), filename=relative)


def _eager_imports(tree: ast.Module) -> set[int]:
    eager: set[int] = set()

    def visit(nodes: list[ast.stmt]) -> None:
        for node in nodes:
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                eager.add(id(node))
            elif isinstance(node, (ast.If, ast.Try)):
                for block in ("body", "orelse", "finalbody"):
                    visit(getattr(node, block, []))
                for handler in getattr(node, "handlers", []):
                    visit(handler.body)

    visit(tree.body)
    return eager


def _absolute(source: str, node: ast.ImportFrom) -> str:
    if not node.level:
        return node.module or ""
    package = source if is_package(source) else source.rsplit(".", 1)[0]
    parts = package.split(".")
    if node.level > 1:
        parts = parts[: len(parts) - (node.level - 1)]
    return ".".join(parts + ([node.module] if node.module else []))


def imports_of(source: str, relative: str | None = None) -> list[ImportEdge]:
    """Absolute, relative and function-local imports of one module or file."""

    relative = relative or module_files()[source]
    tree = parse(relative)
    eager = _eager_imports(tree)
    edges: list[ImportEdge] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                edges.append(
                    ImportEdge(source, alias.name, node.lineno, id(node) not in eager)
                )
        elif isinstance(node, ast.ImportFrom):
            base = _absolute(source, node)
            for alias in node.names:
                candidate = f"{base}.{alias.name}"
                target = candidate if candidate in module_files() else base
                edges.append(
                    ImportEdge(source, target, node.lineno, id(node) not in eager)
                )
    return sorted(set(edges), key=lambda edge: (edge.line, edge.target))


def dynamic_imports(relative: str) -> list[tuple[int, str, str | None]]:
    """Calls that load code by name; the constant argument when there is one."""

    found = []
    for node in ast.walk(parse(relative)):
        if not isinstance(node, ast.Call):
            continue
        function = node.func
        name = (
            function.attr
            if isinstance(function, ast.Attribute)
            else function.id
            if isinstance(function, ast.Name)
            else None
        )
        if name not in DYNAMIC_IMPORTERS:
            continue
        argument = node.args[0] if node.args else None
        value = (
            argument.value
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
            else None
        )
        found.append((node.lineno, name, value))
    return found


def internal_target(name: str) -> str | None:
    """Map an imported name to the package module that provides it."""

    if name != "synthran" and not name.startswith("synthran."):
        return None
    while name and name not in module_files():
        name = name.rsplit(".", 1)[0] if "." in name else ""
    return name or None


_MODULE_REFERENCE = re.compile(r"\bsynthran(?:\.[A-Za-z_][A-Za-z0-9_]*)+")
# ``synthran AREA COMMAND`` in shell or prose, or as YAML argv list items.
_COMMAND_REFERENCE = re.compile(
    r"\bsynthran(?:\s+-\s+|\s+)([a-z]+)(?:\s+-\s+|\s+)([a-z][a-z-]*)\b"
)


def module_references(text: str) -> set[str]:
    """Package modules named in text such as YAML argv, shell or prose.

    A module is named by its path or by the ``synthran`` command it owns.
    """

    from synthran.cli import DELEGATED

    found = set()
    for match in _MODULE_REFERENCE.finditer(text):
        target = internal_target(match.group(0))
        if target and target != "synthran":
            found.add(target)
    for area, command in _COMMAND_REFERENCE.findall(text):
        owner = DELEGATED.get(area, {}).get(command)
        if owner:
            found.add(owner[0])
    return found


def _bound_modules(tree: ast.Module) -> dict[str, str]:
    bound: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name in module_files():
                    bound[alias.asname or alias.name.split(".")[0]] = (
                        alias.name if alias.asname else alias.name.split(".")[0]
                    )
        elif isinstance(node, ast.ImportFrom) and not node.level:
            for alias in node.names:
                candidate = f"{node.module}.{alias.name}"
                if candidate in module_files():
                    bound[alias.asname or alias.name] = candidate
    return bound


def private_references(relative: str) -> set[tuple[str, str]]:
    """Private package names a file reaches through a module or a patch string."""

    tree = parse(relative)
    bound = _bound_modules(tree)
    found: set[tuple[str, str]] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Attribute)
            and node.attr.startswith("_")
            and not node.attr.startswith("__")
        ):
            chain = []
            value: ast.expr = node.value
            while isinstance(value, ast.Attribute):
                chain.append(value.attr)
                value = value.value
            if isinstance(value, ast.Name) and value.id in bound:
                module = ".".join([bound[value.id], *reversed(chain)])
                if module in module_files():
                    found.add((module, node.attr))
        elif (
            isinstance(node, ast.Call)
            and len(node.args) >= 2
            and isinstance(node.args[0], ast.Name)
            and node.args[0].id in bound
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
            and node.args[1].value.startswith("_")
            and not node.args[1].value.startswith("__")
        ):
            found.add((bound[node.args[0].id], node.args[1].value))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if not node.value.startswith("synthran."):
                continue
            module, _, attribute = node.value.rpartition(".")
            if (
                module in module_files()
                and attribute.startswith("_")
                and not attribute.startswith("__")
            ):
                found.add((module, attribute))
    return found


def referenced_private_names() -> dict[str, list[str]]:
    """Private helpers referenced by tests, tools and deployment scripts."""

    references: dict[str, set[str]] = {}
    for relative in tracked_files("tests", "tools", "deployment/scripts"):
        if not relative.endswith(".py"):
            continue
        for module, name in private_references(relative):
            references.setdefault(module, set()).add(name)
    return {module: sorted(names) for module, names in sorted(references.items())}
