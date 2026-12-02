/* The pending-review panel of the ATURB viewer.
 *
 * A single-part edit that waits for approval shows its change report here,
 * with an Approve and a Reject button. The panel is restored from the history
 * after a browser reload, so a pending revision never waits unseen. Every
 * string reaches the page through textContent only.
 */
(function (global) {
  "use strict";
  var NO_REPORT = "No change report available.";
  var panel = null;
  var title = null;
  var report = null;
  var approveButton = null;
  var rejectButton = null;
  var statusLine = null;
  var pendingId = null;
  var busy = false;

  function byId(id) {
    return document.getElementById(id);
  }

  function ensureBuilt() {
    if (panel) {
      return;
    }
    panel = byId("pending-review");
    title = byId("pending-title");
    report = byId("pending-report");
    approveButton = byId("pending-approve");
    rejectButton = byId("pending-reject");
    statusLine = byId("pending-status");
    if (!panel) {
      return;
    }
    approveButton.addEventListener("click", function () {
      decide("/api/approve", "Approving...");
    });
    rejectButton.addEventListener("click", function () {
      decide("/api/reject", "Rejecting...");
    });
  }

  function setStatus(message, isError) {
    if (!statusLine) {
      return;
    }
    statusLine.textContent = message || "";
    statusLine.hidden = !message;
    statusLine.className = isError ? "error-text" : "note";
  }

  function setPromptPending(value) {
    var prompt = global.AturbPrompt;
    if (prompt && typeof prompt.setPending === "function") {
      prompt.setPending(value);
    }
  }

  function show(revisionId, reportText) {
    ensureBuilt();
    if (!panel) {
      return;
    }
    pendingId = String(revisionId || "");
    title.textContent = "Pending review: " + pendingId;
    report.textContent = reportText ? String(reportText) : NO_REPORT;
    panel.hidden = false;
    approveButton.disabled = false;
    rejectButton.disabled = false;
    setStatus("", false);
    setPromptPending(true);
  }

  function clear() {
    ensureBuilt();
    if (!panel) {
      return;
    }
    pendingId = null;
    panel.hidden = true;
    title.textContent = "Pending review";
    report.textContent = "";
    setStatus("", false);
    setPromptPending(false);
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

  function decide(path, message) {
    if (busy || !pendingId) {
      return;
    }
    busy = true;
    approveButton.disabled = true;
    rejectButton.disabled = true;
    setStatus(message, false);
    fetch(path, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: JSON.stringify({ revision_id: pendingId }),
    })
      .then(readBody)
      .then(function (result) {
        busy = false;
        if (!result.ok) {
          approveButton.disabled = false;
          rejectButton.disabled = false;
          setStatus(
            result.body && result.body.error
              ? result.body.error
              : "the request was refused",
            true,
          );
          return;
        }
        var decided = pendingId;
        clear();
        reportDecision(decided, path === "/api/approve" ? "approved" : "rejected");
        var app = global.AturbApp;
        if (app && typeof app.reload === "function") {
          app.reload();
        }
      })
      .catch(function (error) {
        busy = false;
        approveButton.disabled = false;
        rejectButton.disabled = false;
        setStatus(String(error && error.message ? error.message : error), true);
      });
  }

  function reportDecision(revisionId, verb) {
    var prompt = global.AturbPrompt;
    if (prompt && typeof prompt.status === "function") {
      prompt.status("Revision " + revisionId + " " + verb + ".", false);
    }
  }

  global.AturbApproval = { show: show, clear: clear };
})(window);
