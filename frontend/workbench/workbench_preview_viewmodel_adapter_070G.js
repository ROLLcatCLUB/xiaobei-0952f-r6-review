(function (root) {
  "use strict";

  const ADAPTER_VERSION = "workbench_preview_viewmodel_adapter_070G_v0.1";
  const PREVIEW_SELECTOR = "[data-preview-viewmodel-070g]";
  const DANGEROUS_GATES = [
    "can_score",
    "formal_scoring_allowed",
    "formal_writeback_allowed",
    "feishu_write_allowed",
    "kb_ingest_allowed",
    "frontend_connect_allowed",
    "runtime_streaming_allowed",
    "export_allowed"
  ];
  const ALLOWED_CONTENT_FORMATS = ["plain_text", "safe_markdown", "structured_json"];

  function asObject(value) {
    return value && typeof value === "object" && !Array.isArray(value) ? value : {};
  }

  function asArray(value) {
    return Array.isArray(value) ? value : [];
  }

  function normalizeRole(role) {
    const value = String(role || "").toLowerCase();
    if (value === "teacher") return "teacher";
    if (value === "assistant" || value === "xiaobei" || value === "xb") return "assistant";
    if (value === "system") return "system";
    return "unknown";
  }

  function normalizeContentFormat(role, contentFormat) {
    const requested = String(contentFormat || "").toLowerCase();
    if (role === "teacher" || role === "system" || role === "unknown") return "plain_text";
    if (ALLOWED_CONTENT_FORMATS.includes(requested)) return requested;
    return role === "assistant" ? "safe_markdown" : "plain_text";
  }

  function normalizeRenderPolicy(policy) {
    const source = asObject(policy);
    return {
      html_allowed: source.html_allowed === true ? false : false,
      frontend_render_required: source.frontend_render_required !== false,
      sanitize_required: source.sanitize_required !== false
    };
  }

  function normalizeMessage(raw, index) {
    const source = asObject(raw);
    const role = normalizeRole(source.role);
    const content_format = normalizeContentFormat(role, source.content_format);
    return {
      message_id: String(source.message_id || source.id || `vm_msg_${index + 1}`),
      role,
      speaker: String(source.speaker || (role === "assistant" ? "xiaobei" : role)),
      content_format,
      content: source.content == null ? "" : source.content,
      render_policy: normalizeRenderPolicy(source.render_policy),
      source: asObject(source.source),
      status: String(source.status || "preview")
    };
  }

  function normalizeDocSection(raw, index) {
    const source = asObject(raw);
    return {
      section_id: String(source.section_id || source.id || `vm_doc_${index + 1}`),
      title: String(source.title || "预览文档块"),
      status: String(source.status || "pending_review"),
      content_format: normalizeContentFormat("assistant", source.content_format),
      content: source.content == null ? "" : source.content,
      render_policy: normalizeRenderPolicy(source.render_policy)
    };
  }

  function normalizeCandidate(raw, index) {
    const source = asObject(raw);
    return {
      candidate_id: String(source.candidate_id || source.id || `vm_candidate_${index + 1}`),
      kind: String(source.kind || "preview_candidate"),
      title: String(source.title || "候选预览"),
      status: String(source.status || "pending_review"),
      content_format: normalizeContentFormat("assistant", source.content_format),
      content: source.content == null ? "" : source.content,
      render_policy: normalizeRenderPolicy(source.render_policy)
    };
  }

  function normalizeTraceEvent(raw, index) {
    const source = asObject(raw);
    return {
      event_id: String(source.event_id || source.id || `trace_${String(index + 1).padStart(3, "0")}`),
      event_type: String(source.event_type || "unknown"),
      label: String(source.label || source.event_type || "预览事件"),
      status: String(source.status || "pending"),
      message: String(source.message || ""),
      severity: String(source.severity || "info"),
      source: String(source.source || "normalized")
    };
  }

  function normalizeViewModel(rawViewModel) {
    const source = asObject(rawViewModel);
    const gates = asObject(source.gates);
    const trace = asObject(source.trace);
    return {
      viewmodel_version: String(source.viewmodel_version || ""),
      mode: source.mode === "dry_run" ? "dry_run" : "dry_run",
      source: asObject(source.source),
      gates: {
        ...DANGEROUS_GATES.reduce((memo, key) => {
          memo[key] = gates[key] === true ? false : false;
          return memo;
        }, {}),
        teacher_review_required: true
      },
      left_chat: {
        messages: asArray(asObject(source.left_chat).messages).map(normalizeMessage)
      },
      right_workspace: {
        doc_sections: asArray(asObject(source.right_workspace).doc_sections).map(normalizeDocSection)
      },
      candidate_blocks: asArray(source.candidate_blocks).map(normalizeCandidate),
      verifier: {
        status: String(asObject(source.verifier).status || "pending_review"),
        blocking_reasons: asArray(asObject(source.verifier).blocking_reasons).map(String),
        warnings: asArray(asObject(source.verifier).warnings).map(String)
      },
      trace: {
        events: asArray(trace.events).map(normalizeTraceEvent),
        summary: asObject(trace.summary),
        audit: {
          normalized: asObject(trace.audit).normalized === true,
          dropped_events: asArray(asObject(trace.audit).dropped_events),
          warnings: asArray(asObject(trace.audit).warnings).map(String)
        }
      },
      actions: {
        primary: asArray(asObject(source.actions).primary),
        secondary: asArray(asObject(source.actions).secondary),
        disabled: asArray(asObject(source.actions).disabled).map((action, index) => {
          const item = asObject(action);
          return {
            action_id: String(item.action_id || `disabled_${index + 1}`),
            label: String(item.label || "禁用动作"),
            enabled: false,
            reason: String(item.reason || "dry-run 预览不允许执行。")
          };
        })
      },
      audit: {
        unsafe_true_flags: asArray(asObject(source.audit).unsafe_true_flags).map(String),
        normalization_notes: asArray(asObject(source.audit).normalization_notes).map(String)
      }
    };
  }

  function clearPreviewNodes(container) {
    if (!container || typeof container.querySelectorAll !== "function") return;
    container.querySelectorAll(PREVIEW_SELECTOR).forEach((node) => node.remove());
  }

  function markPreviewNode(node, value) {
    if (!node || typeof node.setAttribute !== "function") return;
    node.setAttribute("data-preview-viewmodel-070g", value);
  }

  function appendText(parent, tagName, text, className) {
    const node = document.createElement(tagName);
    if (className) node.className = className;
    node.textContent = String(text || "");
    parent.appendChild(node);
    return node;
  }

  function renderer() {
    const candidate = root.XIAOBEI_MESSAGE_RENDERER_V1;
    if (candidate && typeof candidate.renderMessage === "function") return candidate;
    return {
      renderMessage(payload) {
        const content = String(payload && payload.content != null ? payload.content : "");
        return {
          html: content.replace(/[&<>"']/g, (char) => ({
            "&": "&amp;",
            "<": "&lt;",
            ">": "&gt;",
            '"': "&quot;",
            "'": "&#39;"
          })[char]).replace(/\r?\n/g, "<br>"),
          role: normalizeRole(payload && payload.role),
          content_format: "plain_text",
          warnings: ["message_renderer_missing_plain_text_fallback"]
        };
      }
    };
  }

  function renderContentBlock(parent, role, contentFormat, content, className) {
    const result = renderer().renderMessage({
      role,
      content_format: contentFormat,
      content
    });
    const node = document.createElement("div");
    node.className = className || "wb-preview-vm-content";
    node.dataset.contentFormat = result.content_format || contentFormat || "plain_text";
    node.innerHTML = String(result.html || "");
    parent.appendChild(node);
    return node;
  }

  function renderLeftChat(viewModel, options) {
    const vm = normalizeViewModel(viewModel);
    const target = (options && options.chatStream) || document.getElementById("chatStream");
    if (!target) return { rendered: 0, reason: "chat_stream_missing" };
    clearPreviewNodes(target);
    vm.left_chat.messages.forEach((message) => {
      const row = document.createElement("div");
      row.className = message.role === "teacher" ? "msg teacher" : "msg xb";
      markPreviewNode(row, "left_chat");
      row.dataset.messageId = message.message_id;
      if (message.role !== "teacher") appendText(row, "div", message.speaker === "system" ? "系" : "小备", "avatar");
      const wrap = document.createElement("div");
      wrap.className = "bubble-wrap";
      appendText(wrap, "span", message.role === "teacher" ? "老师" : message.speaker, "speaker");
      const bubble = document.createElement("div");
      bubble.className = "bubble";
      renderContentBlock(bubble, message.role, message.content_format, message.content, "wb-message-text");
      wrap.appendChild(bubble);
      row.appendChild(wrap);
      target.appendChild(row);
    });
    target.scrollTop = target.scrollHeight;
    return { rendered: vm.left_chat.messages.length };
  }

  function createComponent(title, pillText, cardName) {
    const article = document.createElement("article");
    article.className = "component doc-section";
    markPreviewNode(article, cardName);
    article.dataset.card = cardName;
    const head = document.createElement("div");
    head.className = "component-head";
    const titleWrap = document.createElement("div");
    appendText(titleWrap, "span", pillText, "pill blue");
    appendText(titleWrap, "h3", title);
    head.appendChild(titleWrap);
    article.appendChild(head);
    return article;
  }

  function renderRightWorkspace(viewModel, options) {
    const vm = normalizeViewModel(viewModel);
    const target = (options && options.componentGrid) || document.getElementById("componentGrid");
    if (!target) return { rendered: 0, reason: "component_grid_missing" };
    clearPreviewNodes(target);
    vm.right_workspace.doc_sections.forEach((section) => {
      const article = createComponent(section.title, section.status, `previewDoc_${section.section_id}`);
      appendText(article, "p", `content_format=${section.content_format} · html_allowed=false`, "section-safe-note");
      renderContentBlock(article, "assistant", section.content_format, section.content, "wb-preview-vm-content");
      target.appendChild(article);
    });
    return { rendered: vm.right_workspace.doc_sections.length };
  }

  function renderCandidateBlocks(viewModel, options) {
    const vm = normalizeViewModel(viewModel);
    const target = (options && options.componentGrid) || document.getElementById("componentGrid");
    if (!target) return { rendered: 0, reason: "component_grid_missing" };
    vm.candidate_blocks.forEach((candidate) => {
      const article = createComponent(candidate.title, candidate.status, `previewCandidate_${candidate.candidate_id}`);
      appendText(article, "p", `kind=${candidate.kind} · 待审核 · content_format=${candidate.content_format}`, "section-safe-note");
      renderContentBlock(article, "assistant", candidate.content_format, candidate.content, "wb-preview-vm-content");
      target.appendChild(article);
    });
    return { rendered: vm.candidate_blocks.length };
  }

  function renderTrace(viewModel, options) {
    const vm = normalizeViewModel(viewModel);
    const target = (options && options.tracePanel) || document.getElementById("xbRunTracePanel");
    if (!target) return { rendered: 0, reason: "trace_panel_missing" };
    target.hidden = false;
    clearPreviewNodes(target);
    const panel = document.createElement("section");
    markPreviewNode(panel, "trace");
    panel.className = "xb-preview-vm-trace";
    appendText(panel, "strong", "ViewModel 执行轨迹预览");
    const summary = vm.trace.summary || {};
    appendText(panel, "p", `total=${summary.total || 0} · done=${summary.done || 0} · blocked=${summary.blocked || 0}`);
    const list = document.createElement("ol");
    vm.trace.events.forEach((event) => {
      const item = document.createElement("li");
      item.dataset.status = event.status;
      appendText(item, "span", `${event.label} · ${event.status}`, "trace-step-label");
      appendText(item, "small", event.message);
      list.appendChild(item);
    });
    panel.appendChild(list);
    if (vm.trace.audit.warnings.length) {
      appendText(panel, "p", `warnings=${vm.trace.audit.warnings.join(" | ")}`, "section-safe-note");
    }
    target.appendChild(panel);
    return { rendered: vm.trace.events.length };
  }

  function renderVerifierAndGates(viewModel, options) {
    const vm = normalizeViewModel(viewModel);
    const target = (options && options.componentGrid) || document.getElementById("componentGrid");
    if (!target) return { rendered: 0, reason: "component_grid_missing" };
    const article = createComponent("安全闸门与禁用动作", vm.verifier.status, "previewVerifierGates");
    appendText(article, "p", "这是 dry-run 预览：不会写飞书，不会评分，不会导出，不会接真实 runtime。");
    appendText(article, "p", `blocking_reasons=${vm.verifier.blocking_reasons.join(" | ") || "无"}`);
    appendText(article, "p", DANGEROUS_GATES.map((gate) => `${gate}=false`).join(" · "), "section-safe-note");
    if (vm.actions.disabled.length) {
      const list = document.createElement("ul");
      vm.actions.disabled.forEach((action) => {
        appendText(list, "li", `${action.label}：${action.reason}`);
      });
      article.appendChild(list);
    }
    target.appendChild(article);
    return { rendered: 1 };
  }

  function renderPreviewViewModel(rawViewModel, options) {
    const vm = normalizeViewModel(rawViewModel);
    const results = {
      adapter_version: ADAPTER_VERSION,
      normalized: vm,
      left_chat: renderLeftChat(vm, options),
      right_workspace: renderRightWorkspace(vm, options)
    };
    results.candidate_blocks = renderCandidateBlocks(vm, options);
    results.trace = renderTrace(vm, options);
    results.verifier_and_gates = renderVerifierAndGates(vm, options);
    return results;
  }

  root.XIAOBEI_PREVIEW_VIEWMODEL_ADAPTER_070G = {
    normalizeViewModel,
    renderLeftChat,
    renderRightWorkspace,
    renderCandidateBlocks,
    renderTrace,
    renderVerifierAndGates,
    renderPreviewViewModel
  };

  if (typeof module !== "undefined" && module.exports) {
    module.exports = root.XIAOBEI_PREVIEW_VIEWMODEL_ADAPTER_070G;
  }
})(typeof window !== "undefined" ? window : globalThis);
