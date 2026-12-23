import sys
import importlib.util
import os
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sdk_path = os.getenv("MAIBOT_PLUGIN_SDK_PATH")
if sdk_path:
    sys.path.insert(0, sdk_path)
plugin_root = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("maibot_plugin_bilibili", plugin_root / "__init__.py", submodule_search_locations=[str(plugin_root)])
module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = module
spec.loader.exec_module(module)
