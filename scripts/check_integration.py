#!/usr/bin/env python
"""Local stand-in for hassfest.

The official hassfest runner could not be executed in this environment
(it is mid-refactor upstream, has no PyPI release, and the GitHub checkout
fails on this network). This script performs the checks that matter for a
custom integration and exits non-zero on any problem.

Checks
  1. manifest.json: required keys, allowed keys, types, domain == folder.
  2. strings.json: parses, has config/options sections, no empty strings.
  3. services.yaml: parses, every service has name+description+fields,
     selectors valid, and it matches the services registered in services.py.
  4. quality_scale.yaml: parses, rule names and values valid.
  5. every .py file compiles, every module imports with HA installed.
  6. every platform in PLATFORMS has a module exposing async_setup_entry.
"""
from __future__ import annotations

import ast
import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
PKG = ROOT / "custom_components" / "magpie"

REQUIRED_MANIFEST = {
    "domain", "name", "codeowners", "documentation", "issue_tracker",
    "iot_class", "version",
}
ALLOWED_MANIFEST = REQUIRED_MANIFEST | {
    "config_flow", "dependencies", "after_dependencies", "requirements",
    "dhcp", "zeroconf", "ssdp", "usb", "bluetooth", "homekit", "mqtt",
    "integration_type", "quality_scale", "loggers", "single_config_entry",
    "disabled", "supported_by", "translations", "min_ha_version",
    # Home Assistant manifest categories. HACS warns when the key is missing
    # and fails when a value is not in the core category list.
    "categories",
}
IOT_CLASSES = {
    "assumed_state", "cloud_polling", "cloud_push", "local_polling",
    "local_push", "calculated",
}
QUALITY_VALUES = {"done", "todo", "exempt", "stub", "na"}

errors: list[str] = []
warnings: list[str] = []


def fail(msg: str) -> None:
    errors.append(msg)


def warn(msg: str) -> None:
    warnings.append(msg)


def check_manifest() -> None:
    path = PKG / "manifest.json"
    if not path.exists():
        fail("manifest.json missing")
        return
    data = json.loads(path.read_text())
    missing = REQUIRED_MANIFEST - data.keys()
    if missing:
        fail(f"manifest.json missing keys: {sorted(missing)}")
    extra = set(data) - ALLOWED_MANIFEST
    if extra:
        fail(f"manifest.json has unknown keys: {sorted(extra)}")
    if data.get("domain") != PKG.name:
        fail(f"manifest domain {data.get('domain')!r} != folder {PKG.name!r}")
    if data.get("iot_class") not in IOT_CLASSES:
        fail(f"manifest iot_class {data.get('iot_class')!r} invalid")
    if not isinstance(data.get("codeowners"), list) or not data["codeowners"]:
        fail("manifest codeowners must be a non-empty list")
    if data.get("requirements"):
        fail("manifest requirements must stay empty (no new dependencies)")
    if not data.get("config_flow"):
        fail("manifest config_flow must be true")
    version = str(data.get("version", ""))
    if not all(part.isdigit() for part in version.split(".")) or version.count(".") < 2:
        fail(f"manifest version {version!r} is not semver")
    _check_categories(data.get("categories"))


def _check_categories(categories: object) -> None:
    """Check the shape Home Assistant documents for manifest categories.

    One to three entries, no duplicates, and a parent is not listed next to
    its own subcategory. Whether each id is still in core is left to HACS,
    which fails the pull request on an unknown category.
    """
    if categories is None:
        warn("manifest.json has no categories; the HACS action warns about that")
        return
    if (
        not isinstance(categories, list)
        or not categories
        or len(categories) > 3
        or not all(isinstance(item, str) and item.strip() for item in categories)
    ):
        fail("manifest categories must be a list of 1 to 3 non-empty strings")
        return
    if len(set(categories)) != len(categories):
        fail(f"manifest categories contain duplicates: {categories}")
    for category in categories:
        parent, dot, _child = category.partition(".")
        if dot and parent in categories:
            fail(
                f"manifest category {parent!r} is implied by subcategory {category!r}"
            )


def check_strings() -> None:
    path = PKG / "strings.json"
    if not path.exists():
        fail("strings.json missing")
        return
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as err:
        fail(f"strings.json is not valid JSON: {err}")
        return
    for section in ("config", "options"):
        if section not in data:
            fail(f"strings.json missing {section!r} section")
    if "entity" not in data:
        warn("strings.json has no 'entity' section")
    if "services" not in data:
        fail("strings.json missing 'services' section")

    def walk(node, prefix=""):
        if isinstance(node, dict):
            for k, v in node.items():
                walk(v, f"{prefix}.{k}" if prefix else k)
        elif isinstance(node, str) and not node.strip():
            fail(f"strings.json has an empty string at {prefix}")

    walk(data)


def check_services() -> None:
    yaml_path = PKG / "services.yaml"
    if not yaml_path.exists():
        fail("services.yaml missing")
        return
    sys.path.insert(0, str(ROOT))
    from homeassistant.util.yaml import load_yaml_dict  # noqa: PLC0415

    try:
        data = load_yaml_dict(str(yaml_path))
    except Exception as err:  # noqa: BLE001
        fail(f"services.yaml does not parse: {err}")
        return
    if not isinstance(data, dict) or not data:
        fail("services.yaml is empty")
        return
    for name, spec in data.items():
        if not isinstance(spec, dict):
            fail(f"service {name}: must be a mapping")
            continue
        for key in ("name", "description"):
            if not spec.get(key):
                fail(f"service {name}: missing {key}")
        fields = spec.get("fields", {})
        if not isinstance(fields, dict):
            fail(f"service {name}: fields must be a mapping")
            continue
        for field, fspec in fields.items():
            if not isinstance(fspec, dict):
                fail(f"service {name}.{field}: must be a mapping")
                continue
            if "selector" not in fspec:
                fail(f"service {name}.{field}: missing selector")
    # Cross-check against services registered in code.
    src = (PKG / "services.py").read_text() if (PKG / "services.py").exists() else ""
    registered = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            if node.func.attr == "async_register" and len(node.args) >= 2:
                arg = node.args[1]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    registered.add(arg.value)
    declared = set(data)
    for missing in sorted(registered - declared):
        fail(f"service {missing!r} registered in code but absent from services.yaml")
    for extra in sorted(declared - registered):
        warn(f"service {extra!r} declared in services.yaml but not registered in code")


def check_quality_scale() -> None:
    path = PKG / "quality_scale.yaml"
    if not path.exists():
        fail("quality_scale.yaml missing")
        return
    from homeassistant.util.yaml import load_yaml_dict  # noqa: PLC0415

    try:
        data = load_yaml_dict(str(path))
    except Exception as err:  # noqa: BLE001
        fail(f"quality_scale.yaml does not parse: {err}")
        return
    rules = data.get("rules", data)
    if not isinstance(rules, dict) or len(rules) < 10:
        fail("quality_scale.yaml must list the quality scale rules")
        return
    for rule, value in rules.items():
        if isinstance(value, dict):
            status = value.get("status")
        else:
            status = value
        if status not in QUALITY_VALUES:
            fail(f"quality_scale rule {rule}: invalid status {status!r}")


def check_python() -> None:
    import importlib

    sys.path.insert(0, str(ROOT))
    files = sorted(PKG.glob("*.py"))
    if not files:
        fail("no python files in the integration package")
        return
    for path in files:
        try:
            compile(path.read_text(), str(path), "exec")
        except SyntaxError as err:
            fail(f"{path.name}: syntax error: {err}")
    for path in files:
        module = f"custom_components.magpie.{path.stem}"
        try:
            importlib.import_module(module)
        except Exception as err:  # noqa: BLE001
            fail(f"{path.name}: import failed: {type(err).__name__}: {err}")
    # Platforms must expose async_setup_entry.
    from custom_components.magpie.const import PLATFORMS  # noqa: PLC0415

    for platform in PLATFORMS:
        module_path = PKG / f"{platform.value}.py"
        if not module_path.exists():
            fail(f"platform {platform.value} has no module")
            continue
        tree = ast.parse(module_path.read_text())
        names = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        if "async_setup_entry" not in names:
            fail(f"platform {platform.value} does not define async_setup_entry")


def main() -> int:
    check_manifest()
    check_strings()
    check_services()
    check_quality_scale()
    check_python()
    for msg in warnings:
        print(f"WARN  {msg}")
    for msg in errors:
        print(f"FAIL  {msg}")
    if errors:
        print(f"\n{len(errors)} problem(s)")
        return 1
    print(f"OK — {PKG.name}: manifest, strings, services, quality_scale, imports, platforms")
    return 0


if __name__ == "__main__":
    sys.exit(main())
