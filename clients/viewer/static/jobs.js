/* Live job progress, cancellation and grounded step labels (Phase 27).
 *
 * One shared job bar serves every mutating action of the Work tab: it shows
 * the live stage and event count of the running job, offers the cooperative
 * cancel button and hides itself when the job reaches a terminal state. The
 * module also owns the ADR-0024 Grounded-UI Honesty Rule for construction
 * steps: a step is only "Measured" when it carries real measured data, and a
 * step with a free-text verify focus is always "Intent — not measured".
 * Every string reaches the page through textContent only.
 */
(function (global) {
  "use strict";
  var INTENT_UNMEASURED_LABEL = "Intent — not measured";
  var MEASURED_PASSED = "Measured — passed";
  var MEASURED_FAILED = "Measured — failed";
  var TERMINAL = { succeeded: true, failed: true, cancelled: true };
  var POLL_MS = 250;
  var CANCEL_REASON = "cancelled from browser viewer";
  var activeJobId = null;
  var cancelling = false;
  var pollTimer = null;
  var seq = 0;

  function byId(id) {
    return document.getElementById(id);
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
      body: JSON.stringify(payload || {}),
    }).then(readBody);
  }

  function stopPolling() {
    if (pollTimer) {
      global.clearTimeout(pollTimer);
      pollTimer = null;
    }
  }

  function stageText(snapshot) {
    var data = snapshot || {};
    var stage = String(data.stage || "Working");
    return stage + " · " + String(data.latest_seq || 0) + " events";
  }

  function showBar(text) {
    var stage = byId("job-stage");
    var bar = byId("job-bar");
    if (stage) {
      stage.textContent = text;
    }
    if (bar) {
      bar.hidden = false;
    }
  }

  function hideBar() {
    var bar = byId("job-bar");
    var cancel = byId("job-cancel");
    if (bar) {
      bar.hidden = true;
    }
    if (cancel) {
      cancel.disabled = false;
    }
    cancelling = false;
  }

  function requestCancel(jobId, reason) {
    var path =
      "/api/jobs/" + encodeURIComponent(String(jobId || "")) + "/cancel";
    return post(path, { reason: reason || CANCEL_REASON }).then(
      function (result) {
        if (!result.ok) {
          /* A refused cancel leaves the bar and the button usable again. */
          cancelling = false;
          var cancel = byId("job-cancel");
          if (cancel) {
            cancel.disabled = false;
          }
        }
        return result;
      },
    );
  }

  function wireCancel() {
    var cancel = byId("job-cancel");
    if (!cancel || cancel.dataset.wired === "1") {
      return;
    }
    cancel.dataset.wired = "1";
    cancel.addEventListener("click", function () {
      if (!activeJobId || cancelling) {
        return;
      }
      cancelling = true;
      cancel.disabled = true;
      requestCancel(activeJobId).catch(function () {
        cancelling = false;
        cancel.disabled = false;
      });
    });
  }

  function finishJob(jobId, callbacks) {
    stopPolling();
    hideBar();
    if (activeJobId === jobId) {
      activeJobId = null;
    }
  }

  function poll(jobId, callbacks) {
    if (activeJobId !== jobId) {
      return;
    }
    var path =
      "/api/jobs/" +
      encodeURIComponent(jobId) +
      "?after=" +
      seq +
      "&include_prompts=0";
    fetch(path, { headers: { Accept: "application/json" } })
      .then(readBody)
      .then(function (result) {
        if (activeJobId !== jobId) {
          return;
        }
        if (!result.ok) {
          finishJob(jobId, callbacks);
          if (typeof callbacks.onError === "function") {
            callbacks.onError(
              result.body.error || "the job could not be polled",
              result.status,
              result.body,
            );
          }
          return;
        }
        var snapshot = result.body || {};
        seq = Math.max(seq, Number(snapshot.latest_seq) || 0);
        showBar(stageText(snapshot));
        if (TERMINAL[snapshot.status]) {
          finishJob(jobId, callbacks);
          if (typeof callbacks.onDone === "function") {
            callbacks.onDone(snapshot);
          }
          return;
        }
        if (typeof callbacks.onProgress === "function") {
          callbacks.onProgress(snapshot);
        }
        pollTimer = global.setTimeout(function () {
          poll(jobId, callbacks);
        }, POLL_MS);
      })
      .catch(function () {
        if (activeJobId !== jobId) {
          return;
        }
        pollTimer = global.setTimeout(function () {
          poll(jobId, callbacks);
        }, POLL_MS);
      });
  }

  function start(kind, payload, callbacks) {
    var handlers = callbacks || {};
    return post("/api/jobs/start", Object.assign({}, payload, { kind: kind }))
      .then(function (result) {
        if (!result.ok) {
          if (typeof handlers.onError === "function") {
            handlers.onError(
              result.body.error || "the job could not be started",
              result.status,
              result.body,
            );
          }
          return result;
        }
        var snapshot = result.body || {};
        activeJobId = String(snapshot.job_id || "");
        seq = 0;
        wireCancel();
        showBar(stageText(snapshot));
        if (typeof handlers.onStarted === "function") {
          handlers.onStarted(snapshot);
        }
        stopPolling();
        pollTimer = global.setTimeout(function () {
          poll(activeJobId, handlers);
        }, POLL_MS);
        return result;
      })
      .catch(function (error) {
        if (typeof handlers.onError === "function") {
          handlers.onError(
            String(error && error.message ? error.message : error),
            0,
            {},
          );
        }
        return { ok: false, status: 0, body: {} };
      });
  }

  function isStepMeasured(step) {
    if (!step || typeof step !== "object") {
      return false;
    }
    if (step.measured === true) {
      return true;
    }
    if (
      Array.isArray(step.measured_checks) &&
      step.measured_checks.length > 0
    ) {
      return true;
    }
    if (
      step.change_report &&
      typeof step.change_report === "object" &&
      Object.keys(step.change_report).length > 0
    ) {
      return true;
    }
    return Boolean(
      step.engineering_delta &&
      typeof step.engineering_delta === "object" &&
      Object.keys(step.engineering_delta).length > 0,
    );
  }

  function checkPassed(check) {
    if (!check || typeof check !== "object") {
      return false;
    }
    if (check.passed === true) {
      return true;
    }
    return (
      check.status === "ok" ||
      check.status === "pass" ||
      check.status === "passed"
    );
  }

  function stepVerificationLabel(step) {
    if (!isStepMeasured(step)) {
      return INTENT_UNMEASURED_LABEL;
    }
    if (
      Array.isArray(step.measured_checks) &&
      step.measured_checks.length > 0
    ) {
      var allPassed = step.measured_checks.every(checkPassed);
      return allPassed ? MEASURED_PASSED : MEASURED_FAILED;
    }
    var passed = step.measured_passed === true || step.status === "ok";
    return passed ? MEASURED_PASSED : MEASURED_FAILED;
  }

  global.AturbJobs = {
    start: start,
    cancel: requestCancel,
    isRunning: function () {
      return activeJobId !== null;
    },
    isStepMeasured: isStepMeasured,
    stepVerificationLabel: stepVerificationLabel,
    INTENT_UNMEASURED_LABEL: INTENT_UNMEASURED_LABEL,
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", wireCancel);
  } else {
    wireCancel();
  }
})(window);
