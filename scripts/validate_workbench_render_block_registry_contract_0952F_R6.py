from __future__ import annotations

import argparse
import json
import sys
import zipfile
from pathlib import Path


STAGE_ID = "0952F_R6_WORKBENCH_RENDER_BLOCK_REGISTRY_CONTRACT"
OK = "ALL_0952F_R6_WORKBENCH_RENDER_BLOCK_REGISTRY_CONTRACT_CHECKS_OK"
RECOMMENDED_NEXT = "0952F_R7_WORKBENCH_RENDER_BLOCK_REGISTRY_READONLY_APPLY"

REQUIRED_FILES = [
    "docs/foundation/workbench_render_block_registry_contract_0952F_R6.md",
    "docs/foundation/workbench_render_block_registry_contract_0952F_R6.json",
    "docs/audit/workbench_render_block_registry_contract_0952F_R6_report.md",
    "scripts/validate_workbench_render_block_registry_contract_0952F_R6.py",
    "docs/audit_packages/workbench_render_block_registry_contract_0952F_R6_manifest.json",
]

REQUIRED_SOURCE_REVIEW = [
    "frontend/workbench/index.html",
    "frontend/workbench/workbench_dynamic_cards_v1.js",
    "frontend/workbench/workbench_agent_runtime_client_v1.js",
    "frontend/workbench/workbench_preview_viewmodel_adapter_070G.js",
    "backend/xiaobei_ai/workbench_agent_runtime.py",
    "docs/foundation/workspace_block_contract_073E0.md",
    "docs/frontend_experience/workbench_markdown_renderer_v2_contract_070D2.md",
    "docs/audit/existing_workbench_runtime_product_decision_gate_0952F_R5_report.md",
]

ALLOWED_BLOCK_TYPES = [
    "heading",
    "paragraph",
    "markdown",
    "list",
    "table",
    "evidence",
    "review_gate",
    "action_bar",
    "legacy_card",
    "card_grid",
    "debug",
]

FORBIDDEN_AGENT_OUTPUT = [
    "raw_html",
    "script",
    "style",
    "iframe",
    "endpoint_config",
    "provider_config",
    "api_key",
    "database_write",
    "feishu_write",
    "formal_scoring",
    "formal_export",
    "deploy",
]

FORBIDDEN_RUNTIME_MARKERS = [
    "workbench_render_block_registry_contract_0952F_R6",
    "0952F_R6_WORKBENCH_RENDER_BLOCK_REGISTRY_CONTRACT",
    "can_render_blocks",
    "render_blocks",
    "blockRendererRegistry",
]


def fail(message: str) -> None:
    raise AssertionError(message)


def rel(path: str) -> str:
    return path.replace("\\", "/")


def read_text(root: Path, path: str) -> str:
    file_path = root / path
    if not file_path.exists():
        fail(f"missing file: {path}")
    return file_path.read_text(encoding="utf-8")


def read_json(root: Path, path: str) -> dict:
    try:
        return json.loads(read_text(root, path))
    except json.JSONDecodeError as exc:
        fail(f"invalid json: {path}: {exc}")
    return {}


def validate_required_files(root: Path) -> None:
    for path in REQUIRED_FILES + REQUIRED_SOURCE_REVIEW:
        if not (root / path).exists():
            fail(f"required path missing: {path}")


def validate_contract_md(root: Path) -> None:
    text = read_text(root, REQUIRED_FILES[0])
    required_terms = [
        STAGE_ID,
        "final_status=CONTRACT_PASS",
        f"recommended_next_stage={RECOMMENDED_NEXT}",
        "can_render_card_updates",
        "can_render_blocks",
        "render_blocks",
        "blockRendererRegistry",
        "renderBlock(block, context)",
        "card_updates to legacy_card",
        "card_updates to card_grid",
        "action_event_log",
        "073E0",
        "070D2",
        "0952F_R5",
        "provider_called=false",
        "memory_read=false",
        "feishu_write=false",
        "formal_scoring=false",
        "formal_export=false",
    ]
    for term in required_terms:
        if term not in text:
            fail(f"contract md missing term: {term}")
    for block_type in ALLOWED_BLOCK_TYPES:
        if block_type not in text:
            fail(f"contract md missing block type: {block_type}")
    for forbidden in FORBIDDEN_AGENT_OUTPUT:
        if forbidden not in text:
            fail(f"contract md missing forbidden output term: {forbidden}")


def validate_contract_json(root: Path) -> None:
    data = read_json(root, REQUIRED_FILES[1])
    if data.get("stage_id") != STAGE_ID:
        fail("json stage_id mismatch")
    if data.get("final_status") != "CONTRACT_PASS":
        fail("json final_status mismatch")
    if data.get("recommended_next_stage") != RECOMMENDED_NEXT:
        fail("json recommended_next_stage mismatch")
    if data.get("allowed_block_types") != ALLOWED_BLOCK_TYPES:
        fail("json allowed_block_types mismatch")
    required_review = data.get("required_source_review") or []
    for path in REQUIRED_SOURCE_REVIEW:
        if path not in required_review:
            fail(f"json required source review missing: {path}")
    future = ((data.get("runtime_capability_bridge") or {}).get("future_additive") or {})
    if future.get("can_render_blocks") is not True:
        fail("future capability can_render_blocks must be true")
    current = ((data.get("runtime_capability_bridge") or {}).get("current") or {})
    if current.get("can_render_card_updates") is not True:
        fail("current capability can_render_card_updates must stay true")
    shape = data.get("render_blocks_shape") or {}
    if shape.get("required_top_level_field") != "render_blocks":
        fail("render_blocks top-level field missing")
    registry = data.get("frontend_registry_contract") or {}
    if registry.get("registry_name") != "blockRendererRegistry":
        fail("registry name mismatch")
    entrypoints = registry.get("entrypoints") or []
    for entrypoint in ["renderBlock(block, context)", "renderBlocks(render_blocks, target=componentGrid)"]:
        if entrypoint not in entrypoints:
            fail(f"registry entrypoint missing: {entrypoint}")
    compat = data.get("compatibility_rules") or {}
    if "card_updates_to_legacy_card" not in compat or "card_updates_to_card_grid" not in compat:
        fail("compatibility rules incomplete")
    action = data.get("action_bar_policy") or {}
    if "append action_event_log" not in action.get("effect", ""):
        fail("action_bar effect must be log-only")
    for forbidden in ["database_write", "feishu_write", "provider_call", "formal_scoring", "formal_export", "memory_write"]:
        if forbidden not in action.get("must_not", []):
            fail(f"action_bar must_not missing: {forbidden}")
    for forbidden in FORBIDDEN_AGENT_OUTPUT:
        if forbidden not in data.get("agent_output_ban", []):
            fail(f"agent_output_ban missing: {forbidden}")
    boundaries = data.get("safety_boundaries") or {}
    for key, value in boundaries.items():
        if value is not False:
            fail(f"safety boundary must be false: {key}")
    next_stage = data.get("next_stage_constraints") or {}
    if next_stage.get("readonly_apply_only") is not True:
        fail("next stage must be readonly apply only")
    if next_stage.get("stage") != RECOMMENDED_NEXT:
        fail("next stage mismatch")


def validate_report(root: Path) -> None:
    text = read_text(root, REQUIRED_FILES[2])
    for term in [
        STAGE_ID,
        "final_status=CONTRACT_PASS",
        f"recommended_next_stage={RECOMMENDED_NEXT}",
        "frontend_runtime_modified=false",
        "backend_runtime_modified=false",
        "endpoint_created=false",
        "provider_called=false",
        "memory_read=false",
        "memory_write=false",
        "feishu_write=false",
        "formal_scoring=false",
        "formal_export=false",
        "student_data_processed=false",
    ]:
        if term not in text:
            fail(f"report missing term: {term}")


def validate_existing_source_unchanged_by_marker(root: Path) -> None:
    scan_roots = [
        root / "frontend" / "workbench",
        root / "backend" / "xiaobei_ai",
    ]
    for scan_root in scan_roots:
        if not scan_root.exists():
            continue
        for path in scan_root.rglob("*"):
            if not path.is_file() or path.suffix.lower() not in {".js", ".html", ".css", ".py"}:
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            for marker in FORBIDDEN_RUNTIME_MARKERS:
                if marker in text:
                    fail(f"runtime source contains R6 marker: {path.relative_to(root).as_posix()} -> {marker}")


def clean_zip_name(name: str) -> bool:
    if "\\" in name:
        return False
    if name.startswith("/") or name.startswith("../") or "/../" in name or name == "..":
        return False
    if ":" in name:
        return False
    return True


def validate_manifest_and_zip(root: Path) -> None:
    manifest_path = REQUIRED_FILES[4]
    manifest = read_json(root, manifest_path)
    if manifest.get("stage_id") != STAGE_ID:
        fail("manifest stage_id mismatch")
    if manifest.get("final_status") != "CONTRACT_PASS":
        fail("manifest final_status mismatch")
    zip_path = manifest.get("zip_path")
    if not isinstance(zip_path, str) or not zip_path:
        fail("manifest zip_path missing")
    if not clean_zip_name(zip_path):
        fail(f"manifest zip_path is not clean: {zip_path}")
    zip_file = root / zip_path
    if not zip_file.exists():
        fail(f"zip missing: {zip_path}")
    entries = manifest.get("zip_entries")
    if not isinstance(entries, list) or not entries:
        fail("manifest zip_entries missing")
    for entry in entries:
        if not isinstance(entry, str) or not clean_zip_name(entry):
            fail(f"manifest entry is not clean: {entry}")
        if not (root / entry).exists():
            fail(f"manifest entry file missing: {entry}")
    with zipfile.ZipFile(zip_file, "r") as zf:
        names = sorted(zf.namelist())
    if any(name.endswith("/") for name in names):
        fail("zip must not contain directory entries")
    for name in names:
        if not clean_zip_name(name):
            fail(f"zip entry is not clean: {name}")
    if names != sorted(entries):
        fail(f"manifest and zip entries differ: manifest={sorted(entries)} zip={names}")


def validate_no_forbidden_package_paths(root: Path) -> None:
    manifest = read_json(root, REQUIRED_FILES[4])
    entries = manifest.get("zip_entries") or []
    forbidden_prefixes = [
        "frontend/",
        "backend/",
        "archive/",
        "outputs/",
        "test-results/",
    ]
    for entry in entries:
        if any(entry.startswith(prefix) for prefix in forbidden_prefixes):
            fail(f"zip entry includes forbidden source path: {entry}")


def validate(root: Path) -> None:
    validate_required_files(root)
    validate_contract_md(root)
    validate_contract_json(root)
    validate_report(root)
    validate_existing_source_unchanged_by_marker(root)
    validate_manifest_and_zip(root)
    validate_no_forbidden_package_paths(root)


def parse_args(argv: list[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate 0952F_R6 render block registry contract.")
    parser.add_argument("--root", default=".", help="Repository root. Defaults to current directory.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(sys.argv[1:] if argv is None else argv)
    root = Path(args.root).resolve()
    validate(root)
    print(OK)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

