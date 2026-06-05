# 0952F_R6 Workbench Render Block Registry Contract Report

## Result

```text
0952F_R6_WORKBENCH_RENDER_BLOCK_REGISTRY_CONTRACT=CONTRACT_PASS
final_status=CONTRACT_PASS
recommended_next_stage=0952F_R7_WORKBENCH_RENDER_BLOCK_REGISTRY_READONLY_APPLY
```

## Scope

0952F_R6 is a contract-only bridge. It defines how the existing Workbench card rendering path can evolve toward `render_blocks` without replacing the current runtime or UI.

This stage adds no endpoint, no provider integration, no memory access, no Feishu writeback, no formal scoring, no export, no deployment, and no real student-data handling.

## Source Review

Reviewed required anchors:

| Path | Observation |
| --- | --- |
| `frontend/workbench/index.html` | Right-side workspace still mounts through `componentGrid`; current page includes dynamic card and preview viewmodel scripts. |
| `frontend/workbench/workbench_dynamic_cards_v1.js` | Current dynamic render path uses `ensureCard()`, `cardHtmlFromUpdate()`, and `applyAiDryRunResponse()`. |
| `frontend/workbench/workbench_agent_runtime_client_v1.js` | Current client capability declares `can_render_card_updates`, not `can_render_blocks`; `applyStatePatch()` appends dry-run action events into `action_event_log`. |
| `frontend/workbench/workbench_preview_viewmodel_adapter_070G.js` | Preview ViewModel rendering exists, but it still creates `article.component doc-section` wrappers. |
| `backend/xiaobei_ai/workbench_agent_runtime.py` | Backend runtime response still emits `card_updates`, `state_patch`, and `runtime_state`; safety flags remain false. |
| `docs/foundation/workspace_block_contract_073E0.md` | Existing controlled workspace block contract is the business-block ancestor. |
| `docs/frontend_experience/workbench_markdown_renderer_v2_contract_070D2.md` | Existing safe render block direction is the UI-content-block ancestor. |
| `docs/audit/existing_workbench_runtime_product_decision_gate_0952F_R5_report.md` | R5 proves reversible card actions and 12 visible cards, but not true provider or write approval. |

## Deliverables

| File | Role |
| --- | --- |
| `docs/foundation/workbench_render_block_registry_contract_0952F_R6.md` | Human-readable contract. |
| `docs/foundation/workbench_render_block_registry_contract_0952F_R6.json` | Machine-readable contract summary. |
| `docs/audit/workbench_render_block_registry_contract_0952F_R6_report.md` | Audit report. |
| `scripts/validate_workbench_render_block_registry_contract_0952F_R6.py` | Validator with no-arg and `--root` support. |
| `docs/audit_packages/workbench_render_block_registry_contract_0952F_R6_manifest.json` | Package manifest. |

## Contract Summary

R6 defines:

1. Runtime capability may later add `can_render_blocks=true` while keeping `can_render_card_updates=true`.
2. Future response shape uses top-level `render_blocks`.
3. Whitelisted `block.type` values are `heading`, `paragraph`, `markdown`, `list`, `table`, `evidence`, `review_gate`, `action_bar`, `legacy_card`, `card_grid`, and `debug`.
4. Frontend registry responsibilities are named as `blockRendererRegistry`, `renderBlock(block, context)`, and `renderBlocks(render_blocks, target=componentGrid)`.
5. Existing `card_updates` can map to `legacy_card` or `card_grid`.
6. `action_bar` only appends dry-run log events such as `action_event_log` or `append_action_events`.
7. Agent output cannot include raw HTML, script, style, iframe, endpoint config, provider config, secrets, or executable environment instructions.
8. R6 inherits workspace composition rules from 073E0 and safe content block direction from 070D2.
9. 0952F_R5 actions are evidence only and do not become true writeback.
10. The next stage is readonly apply/smoke, not true runtime/provider/memory/Feishu/scoring/export/deploy.

## Boundary

```text
frontend_runtime_modified=false
backend_runtime_modified=false
endpoint_created=false
provider_called=false
memory_read=false
memory_write=false
feishu_write=false
formal_scoring=false
formal_export=false
server_deploy=false
student_data_processed=false
candidate_block_auto_active_runtime=false
```

## Validation

Expected validator command:

```bash
python scripts/validate_workbench_render_block_registry_contract_0952F_R6.py
```

Expected output:

```text
ALL_0952F_R6_WORKBENCH_RENDER_BLOCK_REGISTRY_CONTRACT_CHECKS_OK
```

The validator checks required files, contract keywords, JSON contract shape, clean ZIP paths, manifest/ZIP exact entry match, no forbidden source markers in frontend/backend runtime files, and package inventory.

## Final Status

```text
final_status=CONTRACT_PASS
recommended_next_stage=0952F_R7_WORKBENCH_RENDER_BLOCK_REGISTRY_READONLY_APPLY
```

