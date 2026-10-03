"""Run with the clean installed-wheel interpreter, never through checkout imports."""

import csv
import importlib
from importlib import metadata, resources
import json
from pathlib import Path
import pkgutil
import sys

import synthran
from synthran.cli import parser
from synthran.qualification import load_matrix


mode, output = sys.argv[1:]
prefix = Path(sys.prefix).resolve()
origin = Path(synthran.__file__).resolve()
assert origin.is_relative_to(prefix), (origin, prefix)
assert not prefix.is_relative_to(Path(__file__).resolve().parents[2])
assert not any(
    Path(item).resolve() == Path(__file__).resolve().parents[2]
    for item in sys.path
    if item
)
assert parser().prog == "synthran"
assert len(load_matrix()["rows"]) == 27
package = resources.files("synthran")
for name in (
    "configs/reference.yml",
    "configs/deployment-matrix.schema.json",
    "execution/ansible/playbooks/prepare.yml",
    "execution/ansible/roles/reader_service/tasks/physical.yml",
    "services/ansible/roles/mqtt_service/tasks/main.yml",
    "ambient_iot/examples/base.yml",
):
    assert package.joinpath(name).read_text().strip(), name
with package.joinpath("data/stable.csv").open() as handle:
    assert len(list(csv.reader(handle))) > 1
modules = ["synthran", "synthran.cli", "synthran.qualification"]
if mode == "extras":
    modules = [
        item.name for item in pkgutil.walk_packages(synthran.__path__, "synthran.")
    ]
    for name in modules:
        module = importlib.import_module(name)
        assert Path(module.__file__).resolve().is_relative_to(prefix), name
else:
    installed = {dist.metadata["Name"].lower() for dist in metadata.distributions()}
    assert not installed & {"pytest", "build", "twine", "numpy", "ansible-core"}, (
        installed
    )
Path(output, f"installed-{mode}.json").write_text(
    json.dumps(
        {
            "mode": mode,
            "python": sys.version,
            "package_origin": str(origin),
            "modules": modules,
            "matrix_rows": 27,
        },
        indent=2,
    )
    + "\n"
)
print(
    f"Installed {mode} smoke passed: {len(modules)} modules; packaged resources readable"
)
