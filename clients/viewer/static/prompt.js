/* The prompt panel of the ATURB viewer.
 *
 * Two actions share one text field: "Edit current" posts a natural-language
 * instruction to POST /api/edit and "New part" posts a natural-language
 * requirement to POST /api/generate. Both refresh the viewport, the inspector
 * and the revision history in place when the server answers. Every string
 * reaches the page through textContent only.
 */
(function (global) {
  "use strict";
  var PANEL_STYLE =
    ".prompt-textarea{display:block;width:100%;box-sizing:border-box;" +
    "margin-top:4px;padding:7px 9px;border:1px solid var(--line);" +
    "border-radius:4px;font:inherit;resize:vertical;}" +
    ".prompt-submit{margin-top:8px;background:var(--accent);color:#ffffff;}" +
    ".prompt-modes{display:flex;gap:6px;margin-bottom:6px;}" +
    ".prompt-hint{margin:6px 0 0;color:var(--muted);font-size:11px;}";
  var MODE_EDIT = "edit";
  var MODE_NEW = "new";
  var EDIT_LABEL = "Edit current part";
  var NEW_LABEL = "Generate new part";
  var EDIT_PLACEHOLDER = "Make the plate 10 mm thick.";
  var NEW_PLACEHOLDER = "A plate 120 mm by 60 mm with two 8 mm holes.";
  var NO_EDIT_HINT =
    "This workspace holds no verified part, so it cannot be edited.";
  var PENDING_HINT =
    "A revision waits for approval: approve or reject it before editing again.";
  var style = null;
  var panel = null;
  var input = null;
  var button = null;
  var statusLine = null;
  var hintLine = null;
  var modeButtons = {};
  var mode = MODE_NEW;
  var busy = false;
  var pending = false;
  var traceTimer = null;
  var traceSeq = 0;
  var traceCount = 0;
  var traceActive = false;
  var traceDuration = 0;

  function byId(id) {
    return document.getElementById(id);
  }

  function traceText(tag, className, text) {
    var node = document.createElement(tag);
    if (className) {
      node.className = className;
    }
    node.textContent = text;
    return node;
  }

  function traceDurationText(ms) {
    if (ms === null || ms === undefined) {
      return "";
    }
    return ms >= 1000 ? (ms / 1000).toFixed(1) + "s" : String(ms) + "ms";
  }

  function traceCopyButton(parent, prompt) {
    var copy = traceText("button", "trace-copy", "Copy prompt");
    copy.type = "button";
    copy.addEventListener("click", function () {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(prompt).catch(function () {});
      }
    });
    parent.appendChild(copy);
  }

  function tracePayload(parent, payload) {
    var data = payload || {};
    if (data.prompt_text) {
      parent.appendChild(traceText("h4", "trace-payload-label", "Prompt sent"));
      parent.appendChild(
        traceText("pre", "trace-prompt", String(data.prompt_text)),
      );
      traceCopyButton(parent, String(data.prompt_text));
    }
    if (data.response_preview) {
      parent.appendChild(
        traceText("h4", "trace-payload-label", "Response preview"),
      );
      parent.appendChild(
        traceText("pre", "trace-response", String(data.response_preview)),
      );
    }
    var metrics = {};
    Object.keys(data).forEach(function (key) {
      if (key !== "prompt_text" && key !== "response_preview") {
        metrics[key] = data[key];
      }
    });
    if (Object.keys(metrics).length) {
      parent.appendChild(
        traceText("h4", "trace-payload-label", "Build / verify / step payload"),
      );
      parent.appendChild(
        traceText("pre", "trace-metrics", JSON.stringify(metrics, null, 2)),
      );
    }
  }

  function traceRow(event) {
    var payload = event.payload || {};
    var row = document.createElement("details");
    row.className = "trace-row";
    var summary = document.createElement("summary");
    summary.appendChild(
      traceText(
        "span",
        "trace-status trace-" + event.status,
        String(event.status || "ok"),
      ),
    );
    summary.appendChild(
      traceText("span", "trace-phase", String(event.phase || "system")),
    );
    summary.appendChild(
      traceText(
        "span",
        "trace-title",
        String(event.title || event.kind || "event"),
      ),
    );
    var meta = traceDurationText(event.duration_ms);
    if (
      payload.input_tokens !== undefined ||
      payload.output_tokens !== undefined
    ) {
      meta +=
        (meta ? " · " : "") +
        String(payload.input_tokens || 0) +
        "/" +
        String(payload.output_tokens || 0) +
        " tokens";
    }
    if (meta) {
      summary.appendChild(traceText("span", "trace-meta", meta));
    }
    row.appendChild(summary);
    var inspector = document.createElement("div");
    inspector.className = "trace-inspector";
    tracePayload(inspector, payload);
    row.appendChild(inspector);
    return row;
  }

  function traceRender(body) {
    var list = byId("trace-list");
    if (!list || !body) {
      return;
    }
    if (traceActive && !body.in_progress && traceCount === 0) {
      return;
    }
    var events = Array.isArray(body.events) ? body.events : [];
    events.forEach(function (event) {
      list.appendChild(traceRow(event));
      traceCount += 1;
      if (event.kind === "run_done" && event.duration_ms) {
        traceDuration = event.duration_ms;
      }
    });
    traceSeq = Math.max(traceSeq, Number(body.latest_seq) || 0);
    var summary = byId("trace-summary");
    if (summary) {
      var text = traceActive
        ? "Running · " + traceCount + " events"
        : traceCount
          ? "Last run · " + traceCount + " events"
          : "No runs yet";
      if (!traceActive && traceDuration) {
        text += " · " + traceDurationText(traceDuration);
      }
      summary.textContent = text;
    }
  }

  function traceLoad() {
    fetch("/api/trace?after=" + traceSeq + "&include_prompts=1", {
      headers: { Accept: "application/json" },
    })
      .then(function (response) {
        return response.json();
      })
      .then(traceRender)
      .catch(function () {});
  }

  function traceStart() {
    var list = byId("trace-list");
    if (list) {
      while (list.firstChild) {
        list.removeChild(list.firstChild);
      }
    }
    traceSeq = 0;
    traceCount = 0;
    traceDuration = 0;
    traceActive = true;
    if (traceTimer) {
      clearInterval(traceTimer);
    }
    traceLoad();
    traceTimer = setInterval(traceLoad, 1000);
  }

  function traceStop() {
    traceActive = false;
    if (traceTimer) {
      clearInterval(traceTimer);
      traceTimer = null;
    }
    traceLoad();
  }

  function build() {
    panel = byId("prompt-panel");
    if (!panel) {
      return;
    }
    panel.hidden = false;
    panel.textContent = "";
    var heading = document.createElement("h2");
    heading.textContent = "Generate or edit a part";
    panel.appendChild(heading);
    style = document.createElement("style");
    style.textContent = PANEL_STYLE;
    panel.appendChild(style);
    var modes = document.createElement("div");
    modes.className = "prompt-modes";
    panel.appendChild(modes);
    modeButtons[MODE_EDIT] = modeButton(modes, "Edit current", MODE_EDIT);
    modeButtons[MODE_NEW] = modeButton(modes, "New part", MODE_NEW);
    var label = document.createElement("label");
    label.textContent = "Requirement";
    label.setAttribute("for", "prompt-requirement");
    panel.appendChild(label);
    input = document.createElement("textarea");
    input.id = "prompt-requirement";
    input.className = "prompt-textarea";
    input.rows = 4;
    input.placeholder = NEW_PLACEHOLDER;
    panel.appendChild(input);
    button = document.createElement("button");
    button.type = "button";
    button.className = "tool-button prompt-submit";
    button.textContent = NEW_LABEL;
    button.addEventListener("click", submit);
    panel.appendChild(button);
    statusLine = document.createElement("p");
    statusLine.className = "note";
    statusLine.hidden = true;
    panel.appendChild(statusLine);
    hintLine = document.createElement("p");
    hintLine.className = "prompt-hint";
    hintLine.hidden = true;
    panel.appendChild(hintLine);
    setMode(MODE_NEW);
  }

  function modeButton(parent, label, value) {
    var element = document.createElement("button");
    element.type = "button";
    element.className = "tool-button";
    element.textContent = label;
    element.addEventListener("click", function () {
      setMode(value);
    });
    parent.appendChild(element);
    return element;
  }

  function setMode(value) {
    mode = value;
    Object.keys(modeButtons).forEach(function (key) {
      var element = modeButtons[key];
      if (!element) {
        return;
      }
      element.className =
        key === mode ? "tool-button is-active" : "tool-button";
    });
    if (input) {
      input.placeholder =
        mode === MODE_EDIT ? EDIT_PLACEHOLDER : NEW_PLACEHOLDER;
    }
    refreshAvailability();
  }

  function isEditable() {
    var app = global.AturbApp;
    if (!app || !app.state) {
      return false;
    }
    return app.state.editable === true;
  }

  function refreshAvailability() {
    var editable = isEditable();
    var locked = busy || pending;
    if (modeButtons[MODE_EDIT]) {
      modeButtons[MODE_EDIT].disabled = locked || !editable;
    }
    if (button) {
      button.disabled = locked || (mode === MODE_EDIT && !editable);
    }
    if (input) {
      input.disabled = locked;
    }
    if (hintLine) {
      var message = pending ? PENDING_HINT : editable ? "" : NO_EDIT_HINT;
      hintLine.textContent = message;
      hintLine.hidden = !message;
    }
  }

  function setBusy(value) {
    busy = value;
    if (button) {
      button.textContent = value
        ? mode === MODE_EDIT
          ? "Editing..."
          : "Generating..."
        : mode === MODE_EDIT
          ? EDIT_LABEL
          : NEW_LABEL;
    }
    refreshAvailability();
  }

  function setStatus(message, isError) {
    if (!statusLine) {
      return;
    }
    statusLine.textContent = message || "";
    statusLine.hidden = !message;
    statusLine.className = isError ? "error-text" : "note";
  }

  function refresh() {
    var app = global.AturbApp;
    if (!app || typeof app.reload !== "function") {
      return;
    }
    app.reload();
  }

  function readBody(response) {
    return response.text().then(function (raw) {
      var body = {};
      try {
        body = raw ? JSON.parse(raw) : {};
      } catch (error) {
        body = {};
      }
      return { ok: response.ok, status: response.status, body: body };
    });
  }

  function post(path, payload) {
    return fetch(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(payload),
    }).then(readBody);
  }

  function submit() {
    if (busy || !input) {
      return;
    }
    var text = input.value.trim();
    if (!text) {
      setStatus("Type a requirement first.", true);
      return;
    }
    if (mode === MODE_EDIT) {
      submitEdit(text);
      return;
    }
    submitGenerate(text);
  }

  function submitGenerate(requirement) {
    setBusy(true);
    setStatus("Generating...", false);
    if (global.AturbTrace) {
      global.AturbTrace.start();
    }
    post("/api/generate", { requirement: requirement })
      .then(function (result) {
        setBusy(false);
        var body = result.body || {};
        if (body.workspace) {
          setStatus(
            "Workspace " +
              body.workspace +
              ": " +
              (body.status || "unknown") +
              " (" +
              (body.stop_reason || "no reason") +
              ")",
            body.status !== "ok",
          );
          refresh();
          return;
        }
        setStatus(body.error || "the request answered " + result.status, true);
      })
      .catch(function (error) {
        setBusy(false);
        setStatus(String(error && error.message ? error.message : error), true);
      })
      .finally(function () {
        if (global.AturbTrace) {
          global.AturbTrace.stop();
        }
      });
  }

  function submitEdit(instruction) {
    setBusy(true);
    setStatus("Editing...", false);
    if (global.AturbTrace) {
      global.AturbTrace.start();
    }
    post("/api/edit", { instruction: instruction })
      .then(function (result) {
        setBusy(false);
        var body = result.body || {};
        if (!result.ok || !body.revision_id) {
          setStatus(
            body.error || "the request answered " + result.status,
            true,
          );
          return;
        }
        if (body.status === "pending") {
          setStatus(
            "Revision " + body.revision_id + " waits for approval.",
            false,
          );
          var approval = global.AturbApproval;
          if (approval) {
            approval.show(body.revision_id, body.report_text);
          }
          var history = global.AturbHistory;
          if (history) {
            history.reload();
          }
          return;
        }
        if (body.promoted) {
          setStatus(
            "Revision " +
              body.active_revision +
              " active (" +
              (body.stop_reason || "no reason") +
              ")",
            false,
          );
        } else {
          setStatus(
            "Edit failed (" +
              body.revision_id +
              ") — active part kept at " +
              (body.active_revision || "the last verified revision"),
            true,
          );
        }
        refresh();
      })
      .catch(function (error) {
        setBusy(false);
        setStatus(String(error && error.message ? error.message : error), true);
      })
      .finally(function () {
        if (global.AturbTrace) {
          global.AturbTrace.stop();
        }
      });
  }

  function setPending(value) {
    pending = value === true;
    refreshAvailability();
  }

  global.AturbPrompt = {
    refresh: refreshAvailability,
    setPending: setPending,
    status: setStatus,
  };
  global.AturbTrace = { start: traceStart, stop: traceStop, reload: traceLoad };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", build);
  } else {
    build();
  }
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", traceLoad);
  } else {
    traceLoad();
  }
})(window);
