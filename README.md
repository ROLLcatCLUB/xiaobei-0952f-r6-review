# Xiaobei 0952F_R6 Review Area

This repository contains review materials for `0952F_R6_WORKBENCH_RENDER_BLOCK_REGISTRY_CONTRACT`.

Final status: `CONTRACT_PASS`.

Recommended next stage: `0952F_R7_WORKBENCH_RENDER_BLOCK_REGISTRY_READONLY_APPLY`.

This is a review area only. It is not the full source repository.

## Review Focus

Please review:

- `docs/foundation/workbench_render_block_registry_contract_0952F_R6.md`
- `docs/foundation/workbench_render_block_registry_contract_0952F_R6.json`
- `docs/audit/workbench_render_block_registry_contract_0952F_R6_report.md`
- `docs/audit_packages/workbench_render_block_registry_contract_0952F_R6_manifest.json`
- `docs/audit_packages/workbench_render_block_registry_contract_0952F_R6.zip`
- `scripts/validate_workbench_render_block_registry_contract_0952F_R6.py`

Minimal source anchors required by the validator are included as readonly evidence. They are included only so the review area can validate independently.

## Validate

```powershell
python scripts/validate_workbench_render_block_registry_contract_0952F_R6.py
python scripts/validate_workbench_render_block_registry_contract_0952F_R6.py --root .
```

Expected output:

```text
ALL_0952F_R6_WORKBENCH_RENDER_BLOCK_REGISTRY_CONTRACT_CHECKS_OK
```

## Boundary

This package must not include `.env`, token, secret, private student data, provider config, Feishu credentials, or deploy material.
