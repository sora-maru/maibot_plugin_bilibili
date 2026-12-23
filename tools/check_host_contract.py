from __future__ import annotations

import argparse
import ast
import asyncio
import contextlib
import importlib
import importlib.util
import json
import logging
import sys
import types
import typing
from pathlib import Path


def package(name: str, path: Path) -> types.ModuleType:
    module = types.ModuleType(name)
    module.__path__ = [str(path)]
    sys.modules[name] = module
    return module


def load(name: str, path: Path) -> types.ModuleType:
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def check_contract(host: Path, root: Path) -> dict:
    sys.dont_write_bytecode = True
    for name in ("src", "src.common", "src.plugin_runtime", "src.plugin_runtime.runner", "src.plugin_runtime.protocol"):
        package(name, host.joinpath(*name.split(".")))
    logger = types.ModuleType("src.common.logger")
    logger.get_logger = logging.getLogger
    sys.modules[logger.__name__] = logger
    paths = types.ModuleType("src.common.paths")
    paths.get_instance_root = lambda: host
    paths.project_metadata_path = lambda *args: host / "pyproject.toml"
    paths.resolve_plugin_config_path = lambda path: Path(path) / "config.toml"
    sys.modules[paths.__name__] = paths
    diagnostic = types.ModuleType("src.common.startup_diagnostics")
    diagnostic.diagnostic_stage = lambda *args, **kwargs: contextlib.nullcontext()
    sys.modules[diagnostic.__name__] = diagnostic
    runtime = sys.modules["src.plugin_runtime"]
    runtime.detect_host_application_version = lambda *args: "1.5.0"
    runtime.ENV_LOCAL_PLUGIN_SDK_PATH = "MAIBOT_PLUGIN_SDK_PATH"
    validator_module = importlib.import_module("src.plugin_runtime.runner.manifest_validator")
    manifest = json.loads((root / "_manifest.json").read_text(encoding="utf-8"))
    matrix = []
    for host_version in ("1.4.4", "1.4.7", "1.4.10", "1.4.11", "1.5.0"):
        for sdk_version in ("2.23.0", "2.24.0"):
            validator = validator_module.ManifestValidator(host_version=host_version, sdk_version=sdk_version, project_root=host)
            assert validator.validate(manifest), validator.errors
            assert not validator.errors and not validator.warnings, (validator.errors, validator.warnings)
            matrix.append(f"{host_version} / {sdk_version}")
    schema = importlib.import_module("src.plugin_runtime.webui_schema")
    extension = schema.load_webui_extension(str(root))
    loader_module = importlib.import_module("src.plugin_runtime.runner.plugin_loader")
    loader = loader_module.PluginLoader(host_version="1.5.0")
    parsed = validator_module.PluginManifest.model_validate(manifest)
    before = list(sys.path)
    meta = loader._load_single_plugin(parsed.id, root, parsed, root / "plugin.py")
    assert meta is not None and sys.path == before
    meta.instance.set_plugin_config({})
    components = meta.instance.get_components()
    by_name = {item["name"]: item for item in components}
    for page in extension.pages:
        for binding in [*page.queries.values(), *page.actions.values()]:
            assert binding.api in by_name, binding.api
            metadata = by_name[binding.api]["metadata"]
            assert not metadata.get("public", False)

    registry_path = host / "src/plugin_runtime/capabilities/registry.py"
    registry_source = registry_path.read_text(encoding="utf-8")
    registered = set()
    for node in ast.walk(ast.parse(registry_source)):
        if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
            if isinstance(node.func, ast.Name) and node.func.id == "_register":
                registered.add(node.args[0].value)
            if isinstance(node.func, ast.Attribute) and node.func.attr == "register_capability":
                registered.add(node.args[0].value)
    assert set(manifest["capabilities"]) <= registered

    envelope = importlib.import_module("src.plugin_runtime.protocol.envelope")
    buttons = importlib.import_module("src.plugin_runtime.desktop_pet_buttons")
    runner_path = host / "src/plugin_runtime/runner/runner_main.py"
    runner_tree = ast.parse(runner_path.read_text(encoding="utf-8"))
    runner_class = next(node for node in runner_tree.body if isinstance(node, ast.ClassDef) and node.name == "PluginRunner")
    selected = {"_build_plugin_registration_payload", "_get_plugin_default_config", "_get_plugin_config_schema"}
    methods = [node for node in runner_class.body if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name in selected]
    isolated = ast.ClassDef(name="PluginRunner", bases=[], keywords=[], body=methods, decorator_list=[])
    namespace = {**vars(typing), **vars(envelope), "asyncio": asyncio, "PluginMeta": loader_module.PluginMeta,
                 "load_webui_extension": schema.load_webui_extension, "read_button_declarations": buttons.read_button_declarations,
                 "_ConfigAwarePlugin": typing.Any, "logger": logging.getLogger("contract")}
    exec(compile(ast.fix_missing_locations(ast.Module(body=[isolated], type_ignores=[])), str(runner_path), "exec"), namespace)
    runner = namespace["PluginRunner"]()
    registration = asyncio.run(runner._build_plugin_registration_payload(meta))
    assert len(registration.components) == len(components) == 20
    assert registration.webui is not None and registration.config_schema
    assert {item.name for item in registration.components} == set(by_name)
    for name in list(sys.modules):
        if name == meta.module_name or name.startswith(meta.module_name + "."):
            sys.modules.pop(name)
    assert meta.module_name not in sys.modules and sys.path == before
    return {"matrix": matrix, "errors": 0, "warnings": 0, "components": len(components), "capabilities": len(manifest["capabilities"]),
            "webui": "通过", "registration": "通过", "isolated_import": "通过",
            "boundary": "原始源码模块及注册方法；隔离日志、路径和启动诊断依赖，未启动完整机器人"}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="使用原始宿主源码检查插件契约")
    parser.add_argument("--host", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(check_contract(args.host.resolve(), Path(__file__).resolve().parents[1]), ensure_ascii=False, indent=2))
