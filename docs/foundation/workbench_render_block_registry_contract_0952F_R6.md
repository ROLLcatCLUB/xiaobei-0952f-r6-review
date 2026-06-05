# 0952F_R6 Workbench Render Block Registry Contract

## Status

```text
stage_id=0952F_R6_WORKBENCH_RENDER_BLOCK_REGISTRY_CONTRACT
contract_status=READY_FOR_REVIEW
final_status=CONTRACT_PASS
recommended_next_stage=0952F_R7_WORKBENCH_RENDER_BLOCK_REGISTRY_READONLY_APPLY
source_modified=false
frontend_runtime_modified=false
backend_runtime_modified=false
endpoint_created=false
provider_called=false
memory_read=false
memory_write=false
feishu_write=false
formal_scoring=false
formal_export=false
deploy_performed=false
```

0952F_R6 is a contract bridge. It does not create a new rendering foundation. It reconnects the existing 073E0 workspace block contract and the 070D2 markdown safe render block direction to the current Workbench `card_updates` / `runtime_state` pipeline.

## Existing Anchors

| Anchor | Current role |
| --- | --- |
| `frontend/workbench/index.html` | Hosts the right-side `componentGrid` render target. |
| `frontend/workbench/workbench_dynamic_cards_v1.js` | Owns `ensureCard()` and current `card_updates` rendering. |
| `frontend/workbench/workbench_agent_runtime_client_v1.js` | Sends `client_capabilities.can_render_card_updates=true` and applies `state_patch.append_action_events` into `action_event_log`. |
| `frontend/workbench/workbench_preview_viewmodel_adapter_070G.js` | Renders dry-run `doc_sections` and `candidate_blocks`, still using `article.component doc-section`. |
| `backend/xiaobei_ai/workbench_agent_runtime.py` | Returns `card_updates`, `state_patch`, `runtime_state`, and guarded false safety flags. |
| `docs/foundation/workspace_block_contract_073E0.md` | Defines `workspace_canvas_plan.v1` and controlled workspace block boundaries. |
| `docs/frontend_experience/workbench_markdown_renderer_v2_contract_070D2.md` | Defines `markdown -> parsed_ir -> safe_render_blocks`. |
| `docs/audit/existing_workbench_runtime_product_decision_gate_0952F_R5_report.md` | Records current reversible card actions as interaction evidence, not write approval. |

## Runtime Capability Bridge

Current client capability remains:

```json
{
  "can_render_card_updates": true,
  "can_render_field_question_state": true,
  "single_input_only": true
}
```

Future R7+ clients may add:

```json
{
  "can_render_blocks": true,
  "render_block_contract": "workbench_render_block_registry_0952F_R6",
  "render_block_registry_version": "render_block_registry.v1"
}
```

`can_render_blocks` must be additive. A response may include both `render_blocks` and `card_updates`; when the client does not declare `can_render_blocks`, the backend must continue returning card-compatible output.

## Top-Level Render Blocks Shape

Future Workbench responses may include:

```json
{
  "render_blocks": {
    "schema_version": "workbench_render_blocks.v1",
    "source_contract": "workbench_render_block_registry_0952F_R6",
    "target": "right_workspace",
    "mode": "readonly_preview",
    "blocks": [],
    "compatibility": {
      "card_updates_preserved": true,
      "legacy_card_allowed": true,
      "card_grid_allowed": true
    },
    "safety": {
      "teacher_review_required": true,
      "raw_html_allowed": false,
      "provider_call_allowed": false,
      "runtime_mutation_allowed": false,
      "memory_write_allowed": false,
      "feishu_write_allowed": false,
      "formal_scoring_allowed": false,
      "formal_export_allowed": false
    }
  }
}
```

`render_blocks.blocks[]` is ordered. The frontend registry may group, collapse, or visually restyle blocks, but it must preserve teacher-visible order unless a later contract explicitly defines priority rules.

## Block Type Whitelist

R6 only allows these `block.type` values:

```text
heading
paragraph
markdown
list
table
evidence
review_gate
action_bar
legacy_card
card_grid
debug
```

All other block types must be ignored or downgraded to a safe `debug` block in R7 readonly apply. Unknown blocks must not execute.

## Required Block Fields

Every block must include:

| Field | Required | Meaning |
| --- | --- | --- |
| `block_id` | yes | Stable id inside this render response. |
| `type` | yes | One whitelisted block type. |
| `title` | conditional | Required for section-like blocks: `heading`, `evidence`, `review_gate`, `legacy_card`, `card_grid`, `debug`. |
| `content` | conditional | Plain text, safe markdown, structured rows, or safe structured data depending on type. |
| `status` | yes | `draft`, `pending_review`, `accepted_local`, `rejected_local`, `locked_local`, or `debug_only`. |
| `teacher_confirmation_required` | yes | Must be true except debug/read-only baseline blocks. |
| `actions` | yes | Draft action descriptors only. |
| `source` | yes | Source pointer such as `card_updates`, `073E0`, `070D2`, `0952F_R5`, or `runtime_state`. |
| `warnings` | yes | Missing context, safety, or compatibility notes. |

## Frontend Registry Responsibility

R7 readonly apply may introduce a small frontend registry:

```text
blockRendererRegistry[type] -> renderer
renderBlock(block, context) -> HTMLElement
renderBlocks(render_blocks, target=componentGrid)
```

The registry must:

1. Use DOM creation or existing safe message renderer paths for content.
2. Avoid assigning agent-provided raw HTML to `innerHTML`.
3. Preserve existing `ensureCard()` behavior for `legacy_card` and `card_grid`.
4. Keep `componentGrid` as the mount target until a later UI contract changes it.
5. Store unknown or unsupported blocks as non-executable debug information.
6. Keep `action_bar` clicks as log events only.

## Compatibility Rules

### card_updates to legacy_card

Each existing `card_updates[]` item can map to:

```json
{
  "type": "legacy_card",
  "block_id": "legacy_card:<card_id>",
  "title": "<teacher_title>",
  "content": {
    "teacher_summary": "...",
    "candidate_text": "...",
    "field_rows": [],
    "impact_targets": []
  },
  "status": "pending_review",
  "teacher_confirmation_required": true,
  "source": {"kind": "card_updates", "card_id": "..."},
  "actions": []
}
```

The `legacy_card` renderer may call the existing `cardHtmlFromUpdate(update)` and `ensureCard(cardId, html, options)` until a later implementation replaces that path.

### card_updates to card_grid

Multiple related `card_updates[]` or 0952F cards can map to one `card_grid`:

```json
{
  "type": "card_grid",
  "block_id": "card_grid:0952f_cards",
  "title": "结构化备课卡片",
  "content": {
    "cards": [
      {"type": "legacy_card", "block_id": "legacy_card:topic_understanding"}
    ]
  },
  "status": "pending_review",
  "teacher_confirmation_required": true,
  "source": {"kind": "card_updates"}
}
```

`card_grid` is a compatibility container, not a new authority layer. Cards remain draft preview blocks.

## Action Bar Policy

`action_bar` is allowed only as a dry UI intent surface:

```json
{
  "type": "action_bar",
  "block_id": "actions:unit_brief",
  "actions": [
    {"action_type": "accept", "label": "采纳", "target_block_id": "legacy_card:unit_brief"},
    {"action_type": "refine", "label": "精修", "target_block_id": "legacy_card:unit_brief"},
    {"action_type": "ask_followup", "label": "追问", "target_block_id": "legacy_card:unit_brief"},
    {"action_type": "regenerate", "label": "重写这一块", "target_block_id": "legacy_card:unit_brief"},
    {"action_type": "lock", "label": "锁定", "target_block_id": "legacy_card:unit_brief"},
    {"action_type": "fill_context", "label": "作为后续依据", "target_block_id": "legacy_card:unit_brief"}
  ]
}
```

Allowed R6 action types:

```text
accept
refine
ask_followup
regenerate
lock
unlock
reject
restore
fill_context
defer
mark_pending
```

An action may only append an event to `action_event_log` or an equivalent dry-run `append_action_events` queue. It must not write database rows, write Feishu, call a provider, score, export, deploy, mutate memory, or activate a candidate as real runtime state.

## Agent Output Ban

Agent-visible contracts and responses must not include executable or environment configuration:

```text
raw_html
html
unsafe_html
script
style
iframe
svg
onload
onclick
javascript:
custom_css
custom_js
endpoint_config
provider_config
api_key
secret
token
database_write
feishu_write
formal_scoring
formal_export
deploy
```

## Inheritance

R6 inherits from 073E0:

- Controlled workspace composition.
- No raw HTML, CSS, JSX, script, or unbounded UI instructions.
- Draft-only actions.
- Teacher confirmation required.
- Formal actions locked false.

R6 inherits from 070D2:

- `markdown` blocks must use safe markdown or later `safe_render_blocks`.
- `heading`, `paragraph`, `list`, and `table` blocks align with safe render block shapes.
- Copy/issue-capture text must be derived from structured content, not hidden HTML.
- HTML, script, iframe, provider call, runtime render, database write, Feishu write, scoring, and export remain false.

## R5 Evidence Boundary

0952F_R5 proves that the existing Workbench can display 12 visible cards and record teacher actions such as undo accept, unlock, restore, refine, follow-up, context backfill, and regenerate-blocked. R6 treats that as interaction evidence only. It does not approve true provider execution, writeback, memory mutation, Feishu, scoring, export, deploy, or active runtime promotion.

## Next Stage

```text
recommended_next_stage=0952F_R7_WORKBENCH_RENDER_BLOCK_REGISTRY_READONLY_APPLY
```

R7 may add a small readonly `renderBlock()` and `blockRendererRegistry` implementation. R7 must remain read-only and smoke-gated. It must not directly enter true runtime/provider/memory/Feishu/scoring/export/deploy work.

