from pathlib import Path

# The custom selection inputs bundled with the package, read-only. Builds
# write to the SELECTION_TOOLS_DATA_DIR setting instead.
INPUTS_DIR = Path(__file__).parent.resolve() / "data"
