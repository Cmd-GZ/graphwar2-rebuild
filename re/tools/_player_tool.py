"""Keep legacy imports and scripts backed by a single player-tool module."""
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from runpy import run_path
import sys


def forward(name, filename):
    source = Path(filename).resolve()
    target = source.parents[2] / "build_support" / source.name
    sys.path.insert(0, str(target.parent))
    if name == "__main__":
        run_path(str(target), run_name="__main__")
        return

    # Loading under the original name keeps patch.object and PackError identity.
    spec = spec_from_file_location(name, target)
    module = module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
