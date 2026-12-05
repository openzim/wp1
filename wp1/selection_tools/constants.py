from pathlib import Path

BASE_DIR = Path(__file__).parent.resolve()
# Read-only inputs shipped with the package: the custom selection lists and
# the endless lists. Builds write to the SELECTION_TOOLS_DATA_DIR setting (or
# --data-dir), never here.
BUNDLED_DATA_DIR = BASE_DIR / "data"
