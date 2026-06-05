# 073E0 Composable Workspace Block Contract

## Status

```text
WORKSPACE_BLOCK_CONTRACT=READY_FOR_REVIEW
WORKSPACE_CANVAS_PLAN_VERSION=workspace_canvas_plan.v1
AGENT_RAW_MARKUP_ALLOWED=FALSE
FORMAL_ACTIONS_LOCKED_FALSE=TRUE
```

073E0 defines the controlled block contract for the right-side composable workspace. It does not implement frontend rendering and does not modify backend runtime. The goal is to make future agents output `workspace_canvas_plan.v1` instead of raw HTML, CSS, JSX, or unbounded UI instructions.

## Baseline

| Source | Role |
| --- | --- |
| 073B0 Foundation Field Registry | Supplies allowed `bound_fields`. |
| 073B1-P0 Object Spine | Supplies stable goal, evidence, and assessment refs. |
| 073B-prep Schema Scaffold | Supplies `component_plan.v1` scaffold direction. |
| 073B0R Goal Feasibility Judgement Model | Supplies draft goal judgement results for display. |

## Allowed Block Types

```text
markdown_block
field_group_block
question_block
table_block
timeline_block
material_block
lesson_block
semester_block
evidence_block
assessment_block
goal_feasibility_block
review_gate_block
```

## Required Canvas Plan Shape

`workspace_canvas_plan.v1` must contain:

| Field | Required | Meaning |
| --- | --- | --- |
| `schema_version` | yes | Must be `workspace_canvas_plan.v1`. |
| `task_id` | yes | Current workbench task id. |
| `planning_scope` | yes | Lesson, unit, semester, goal review, or other controlled scope. |
| `blocks` | yes | Array of controlled blocks. |
| `missing_slots` | yes | Missing teacher input or missing source references. |
| `formal_actions_allowed` | yes | All values must be false. |
| `needs_teacher_confirmation` | yes | Must be true. |
| `status` | yes | Must be `draft`. |

## Required Block Shape

Every block must contain:

| Field | Required | Meaning |
| --- | --- | --- |
| `block_id` | yes | Stable block id inside the canvas plan. |
| `block_type` | yes | One allowed block type. |
| `title` | yes | Teacher-facing title. |
| `bound_fields` | yes | Field ids from 073B0 Field Registry, or explicit `future_extension` markers. |
| `data_ref` | yes | Reference to data or object displayed by the block. |
| `status` | yes | Must be `draft`. |
| `teacher_confirmation_required` | yes | Must be true unless the block only displays readonly baseline context. |
| `actions` | yes | Draft UI action descriptors only, never formal actions. |
| `warnings` | yes | Block-level warnings and missing context notes. |

## Hard Boundaries

Agent output must not include:

```text
raw_html
custom_css
custom_js
html
jsx
script
style
```

Agent output must not define formal buttons or actions that write, score, export, publish, ingest, stream, or mutate runtime.

## Deferred Items

073E0 does not introduce `learning_activity` or `feedback_suggestion` as formal block types. It also does not expand `classroom_flow[]`. Those remain pending until the knowledge-field discovery line completes.

