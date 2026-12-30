/* The BYOK model setup wizard of the ATURB viewer.
 *
 * Reads GET /api/settings, fills the form, and saves through POST /api/settings.
 * The form only ever names an environment variable holding the API key; a raw
 * key is never entered, stored or answered. Every string reaches the page
 * through textContent only.
 */
(function (global) {
  "use strict";

  var PRESETS = {
    ollama: {
      base_url: "http://127.0.0.1:11434/v1",
      api_key_env: "ATURB_AGENT_API_KEY",
    },
    lmstudio: {
      base_url: "http://127.0.0.1:1234/v1",
      api_key_env: "ATURB_AGENT_API_KEY",
    },
    cloud: { base_url: "", api_key_env: "ATURB_AGENT_API_KEY" },
  };
  var ENV_NAME_RE = /^[A-Z_][A-Z0-9_]*$/;
  var lastPayload = null;

  function byId(id) {
    return document.getElementById(id);
  }

  function setTextValue(id, value) {
    var node = byId(id);
    if (node) {
      node.value = value || "";
    }
  }

  function fetchJson(url, options) {
    return fetch(url, options).then(function (response) {
      return response.json().then(function (body) {
        return { ok: response.ok, body: body };
      });
    });
  }

  function postJson(path, payload) {
    return fetchJson(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify(payload),
    });
  }

  function isLocalUrl(url) {
    try {
      var host = new URL(url).hostname;
      return host === "127.0.0.1" || host === "localhost" || host === "::1";
    } catch (error) {
      return false;
    }
  }

  function setNote(id, message, isError) {
    var node = byId(id);
    if (!node) {
      return;
    }
    node.hidden = !message;
    node.className = isError ? "error-text" : "note";
    node.textContent = message || "";
  }

  var showProbe = setNote.bind(null, "settings-probe-result");
  var showStatus = setNote.bind(null, "settings-status");

  function renderKeyStatus(payload) {
    var status = byId("settings-key-status");
    if (!status || !payload) {
      return;
    }
    var env = String(byId("settings-api-key-env").value || "").trim();
    var present = payload.api_key_present === true;
    var tail = present ? " is set)." : " not set).";
    if (payload.is_local_endpoint === true) {
      status.textContent =
        "Local endpoint detected — API key optional (" + env + tail;
    } else if (present) {
      status.textContent = "Environment variable " + env + " is set.";
    } else {
      status.textContent =
        "Set " +
        env +
        " in your shell before running jobs " +
        "(raw keys are never stored here).";
    }
  }

  function updateToggle(payload) {
    var toggle = byId("settings-toggle");
    if (!toggle || !payload) {
      return;
    }
    var warn = payload.needs_setup === true;
    toggle.classList.toggle("settings-toggle-warn", warn);
    toggle.textContent = warn ? "Setup required" : "Settings";
  }

  function applyPayload(payload) {
    if (!payload || typeof payload !== "object") {
      return;
    }
    lastPayload = payload;
    setTextValue("settings-base-url", payload.base_url);
    setTextValue("settings-model", payload.model);
    setTextValue("settings-api-key-env", payload.api_key_env);
    setTextValue("settings-reasoning", payload.reasoning_effort);
    byId("settings-stream").checked = payload.stream !== false;
    byId("settings-critic-auto-repair").checked =
      payload.critic_auto_repair === true;
    renderKeyStatus(payload);
    updateToggle(payload);
  }

  function setVisible(show) {
    byId("settings-panel").hidden = !show;
    byId("settings-toggle").setAttribute("aria-expanded", String(show));
  }

  function open() {
    setVisible(true);
  }

  function close() {
    setVisible(false);
  }

  function load() {
    return fetchJson("/api/settings", {
      headers: { Accept: "application/json" },
    })
      .then(function (result) {
        var payload = result.body || {};
        applyPayload(payload);
        if (payload.needs_setup === true) {
          open();
        }
        return payload;
      })
      .catch(function () {
        return {};
      });
  }

  function applyPreset(name) {
    var preset = PRESETS[name];
    if (!preset) {
      return;
    }
    setTextValue("settings-base-url", preset.base_url);
    setTextValue("settings-api-key-env", preset.api_key_env);
    renderKeyStatus({
      is_local_endpoint: isLocalUrl(preset.base_url),
      api_key_present: lastPayload
        ? lastPayload.api_key_present === true
        : false,
    });
  }

  function probe() {
    byId("settings-probe").disabled = true;
    byId("settings-save").disabled = true;
    return postJson("/api/settings/probe", {
      base_url: String(byId("settings-base-url").value || "").trim(),
      model: String(byId("settings-model").value || "").trim(),
      api_key_env: String(byId("settings-api-key-env").value || "").trim(),
    })
      .then(function (result) {
        var body = result.body || {};
        if (body.ok !== true) {
          showProbe(body.error || "the endpoint could not be reached", true);
          return body;
        }
        var text = "Connected (" + body.latency_ms + " ms)";
        if (body.models_count != null) {
          text += " · " + body.models_count + " models";
        }
        if (body.model_found === true) {
          text += " · model found";
        } else if (body.model_found === false) {
          text += " · model not listed";
        }
        showProbe(text, false);
        return body;
      })
      .catch(function (error) {
        showProbe(String(error.message || error), true);
        return {};
      })
      .finally(function () {
        byId("settings-probe").disabled = false;
        byId("settings-save").disabled = false;
      });
  }

  function save() {
    var env = String(byId("settings-api-key-env").value || "").trim();
    if (!env || !ENV_NAME_RE.test(env)) {
      showStatus("Enter an environment variable name, not a raw key.", true);
      return Promise.resolve({});
    }
    byId("settings-save").disabled = true;
    return postJson("/api/settings", {
      base_url: String(byId("settings-base-url").value || "").trim(),
      model: String(byId("settings-model").value || "").trim(),
      api_key_env: env,
      reasoning_effort: String(byId("settings-reasoning").value || "").trim(),
      stream: byId("settings-stream").checked,
      critic_auto_repair: byId("settings-critic-auto-repair").checked,
    })
      .then(function (result) {
        var body = result.body || {};
        if (!result.ok) {
          showStatus(body.error || "the settings could not be saved", true);
          return body;
        }
        applyPayload(body);
        showStatus("Settings saved to " + (body.config_path || ""), false);
        return body;
      })
      .catch(function (error) {
        showStatus(String(error.message || error), true);
        return {};
      })
      .finally(function () {
        byId("settings-save").disabled = false;
      });
  }

  function onClick(id, handler) {
    var node = byId(id);
    if (node) {
      node.addEventListener("click", handler);
    }
  }

  function wire() {
    onClick("settings-toggle", function () {
      setVisible(Boolean(byId("settings-panel").hidden));
    });
    onClick("settings-close", close);
    onClick("settings-probe", probe);
    onClick("settings-save", save);
    var presets = document.querySelectorAll(".settings-presets [data-preset]");
    Array.prototype.forEach.call(presets, function (button) {
      button.addEventListener("click", function () {
        applyPreset(button.getAttribute("data-preset"));
      });
    });
  }

  var api = { load: load, open: open, close: close, probe: probe, save: save };
  global.AturbSettings = api;

  function start() {
    wire();
    load();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})(window);
