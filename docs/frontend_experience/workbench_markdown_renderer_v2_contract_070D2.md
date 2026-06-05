# 070D2 Workbench Markdown Renderer v2 Contract

## 目标

070D2 只建立 Workbench Markdown Renderer v2 的契约，不改前端运行代码。

v2 的核心路径是：

```text
markdown -> parsed_ir -> safe_render_blocks
```

070D2 的目标不是把 `frontend/workbench` 里的 renderer 立即替换掉，而是先把安全边界、IR 形状、渲染块能力、教师复制文本和 issue capture 的派生方式钉住。

## 当前扫描结论

现有链路已经有三个关键层：

- `frontend/workbench/workbench_markdown_renderer_v1.js`：早期手写 Markdown renderer，包含表格、字段块、标题、列表等启发式逻辑。
- `frontend/workbench/workbench_markdown_engine_adapter_070H.js`：内置安全 Markdown adapter，补了 fenced code block、链接、二级列表，仍是 HTML-first。
- `frontend/workbench/workbench_message_renderer_v1.js`：消息角色边界，teacher/system/unknown 走纯文本，assistant/xiaobei 走 safe_markdown。

配套调用点和下游：

- `frontend/workbench/index.html` 已挂载 message renderer，并由 070F 收口 `appendTeacher()` / `appendXiaobei()`。
- `frontend/workbench/workbench_viewmodel_adapter_069B.js` 会调用 `XIAOBEI_MESSAGE_RENDERER_V1.renderMessage()`。
- `frontend/workbench/workbench_issue_capture_v1.js` 当前通过 DOM `textContent` 采集消息文本。
- `backend/xiaobei_ai/workbench_issue_capture.py` 只把 issue/replay 写到 `samples/workbench_issue_reports` 与 `samples/workbench_replay_cases`，不写数据库或飞书。

v1/070H 的主要缺口：

- 输出以 HTML 为中心，缺少稳定 parsed IR。
- 表格、教学字段启发式、Markdown 解析仍可能耦合。
- issue capture 目前从 DOM 文本反推内容，后续应从 IR 派生 `issue_capture_text`。
- 教师可复制文本应由 IR 或 safe render block 生成，不应复制隐藏调试字段或 raw HTML。

## v2 契约对象

v2 至少包含四层对象：

```text
WorkbenchMarkdownRenderRequestV2
WorkbenchMarkdownParsedIRV2
WorkbenchMarkdownSafeRenderBlockV2
WorkbenchMarkdownRenderResultV2
```

`RenderRequestV2` 描述输入来源、角色、原始 Markdown 和 parser 配置。

`ParsedIRV2` 是纯结构化中间表示，不包含 raw HTML，也不包含可执行代码。

`SafeRenderBlockV2` 是 UI 可消费的安全块，不直接要求 `innerHTML`。后续前端实现可以用安全 DOM 创建或受控模板渲染。

`RenderResultV2` 必须同时提供：

- `safe_render.blocks`
- `plain_text`
- `teacher_copy_text`
- `issue_capture_text`
- `warnings`
- `blocked_features`
- `safety`

## 必须支持的内容块

| 能力 | IR / render block 形态 | 070D2 要求 |
| --- | --- | --- |
| 表格 | `table` block | 支持 GFM pipe table；单元格只含安全 inline 内容 |
| 代码块 | `code_block` block | fenced code block；内容 escape；`executable=false` |
| 引用 | `blockquote` block | 支持 `>` 引用，可包含 paragraph/list/link |
| 链接 | `link` inline | 只允许 `http`/`https`，带 `target=_blank` 策略但不开放 raw attr |
| 分级标题 | `heading` block | 支持 `#` 到 `######`，保留 level |
| 列表 | `list` block | 支持有序/无序和至少二级嵌套 |
| 警示块 | `alert` block | 支持 `> [!NOTE]` / `TIP` / `WARNING` / `IMPORTANT` / `CAUTION` |
| 教师可复制文本 | `teacher_copy_text` + `copyable_text` block | 从 IR 派生，不从 HTML 反推 |
| issue capture | `issue_capture_text` + block refs | 记录教师可见文本、block id、warnings，不记录 hidden debug HTML |

## 安全边界

070D2 固定以下边界，后续实现不得打开：

```text
html=false
script=false
raw_iframe=false
provider_call=false
runtime_render=false
workbench_connected=false
frontend_implementation_changed=false
backend_runtime_changed=false
endpoint_connected=false
streaming_connected=false
database_write=false
feishu_write=false
formal_scoring=false
formal_export=false
```

具体解释：

- Markdown parser 配置必须是 `html=false`。
- 输入中的 `<script>`、事件属性、`javascript:`、`iframe`、`style`、`svg`、`img onerror` 一律作为文本或 blocked feature 处理。
- 070D2 不允许 provider call，不允许调用 Workbench runtime，不允许创建 endpoint，不允许 streaming。
- 070D2 不改 `frontend/workbench`，不改 `backend/xiaobei_ai`。
- safe render block 只描述可渲染意图，不携带 raw HTML 字符串作为执行表面。

## 教师复制文本策略

`teacher_copy_text` 是结果对象的一等字段。

生成规则：

1. 只来自 `paragraph`、`heading`、`list`、`table`、`blockquote`、`alert`、`copyable_text`、`code_block.copy_text`。
2. 链接输出为可读文本加 URL，例如 `说明：https://example.com`。
3. 表格输出为稳定纯文本表格或 TSV，不复制 HTML。
4. 不包含 hidden debug、provider、endpoint、API、backend、dry-run、mock、candidate_content、app_link、official_field_name。
5. 如果输入包含不安全内容，复制文本保留可读内容，但不保留可执行语义。

## Issue Capture 策略

`issue_capture_text` 也是结果对象的一等字段，供后续 issue capture 从 renderer 结果读取。

最小结构：

```json
{
  "issue_capture_text": "教师可见的纯文本摘要",
  "issue_capture_refs": [
    {
      "block_id": "b_001",
      "type": "table",
      "source_span": {"start_line": 4, "end_line": 8}
    }
  ],
  "warnings": [],
  "blocked_features": []
}
```

issue capture 不应读取 `innerHTML`，不应记录隐藏调试卡，不应把 safe render block 当作运行指令。

## 与现有系统的关系

070D2 不废弃 v1，只定义 v2 接口。

后续建议阶段：

1. `070D3`：在 `samples`/`scripts` 做 isolated parser prototype，输入 Markdown，输出 parsed IR 和 safe render blocks，不挂 Workbench。
2. `070D4`：做 contract case runner，对表格、代码块、引用、链接、标题、列表、警示块、复制文本、issue capture、安全降级跑固定样例。
3. `070D5`：评估是否引入 `markdown-it`，若引入也必须 `html:false`，并保持链接协议白名单。
4. `070D6`：通过 review gate 后，再决定是否接入 `frontend/workbench` 的 message renderer。

## 本轮文件

- `docs/frontend_experience/workbench_markdown_renderer_v2_contract_070D2.md`
- `docs/audit/workbench_markdown_renderer_v2_scan_070D2.md`
- `docs/contracts/workbench_markdown_renderer_v2_070D2.schema.json`
- `samples/workbench_markdown_renderer_v2_070D2_contract_cases.json`
- `scripts/validate_workbench_markdown_renderer_v2_contract_070D2.py`

## 状态标记

```text
070D2_WORKBENCH_MARKDOWN_RENDERER_V2_CONTRACT=READY_FOR_REVIEW
MARKDOWN_TO_PARSED_IR_TO_SAFE_RENDER_BLOCKS=REQUIRED
FRONTEND_IMPLEMENTATION_CHANGED=FALSE
WORKBENCH_CONNECTED=FALSE
PROVIDER_CALL=FALSE
RUNTIME_RENDER=FALSE
```
