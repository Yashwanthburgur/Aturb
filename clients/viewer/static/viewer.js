/* The WebGL viewport of the ATURB viewer.
 *
 * Plain WebGL with no library: a shaded solid pass, a line pass for the
 * feature edges, the axes and the bounding box, and an orbit camera driven
 * by the pointer. The matrix and camera math lives in math3d.js.
 */
(function (global) {
  "use strict";
  var M = global.AturbMath3D;
  var BACKGROUND = [0.93, 0.94, 0.95];
  var PART_COLOR = [0.72, 0.75, 0.79];
  var EDGE_COLOR = [0.16, 0.18, 0.21];
  var BOX_COLOR = [0.35, 0.42, 0.52];
  var LIGHT = [0.42, 0.76, 0.5];
  var SOLID_VERTEX =
    "attribute vec3 aPosition; attribute vec3 aNormal; uniform mat4 uProjection; uniform mat4 uView; varying vec3 vNormal; void main() { vNormal = aNormal; gl_Position = uProjection * uView * vec4(aPosition, 1.0); }";
  var SOLID_FRAGMENT =
    "precision mediump float; varying vec3 vNormal; uniform vec3 uLight; uniform vec3 uColor; void main() { vec3 n = normalize(vNormal); if (!gl_FrontFacing) { n = -n; } float shade = 0.3 + 0.7 * max(dot(n, normalize(uLight)), 0.0); gl_FragColor = vec4(uColor * shade, 1.0); }";
  var LINE_VERTEX =
    "attribute vec3 aPosition; attribute vec3 aColor; uniform mat4 uProjection; uniform mat4 uView; varying vec3 vColor; void main() { vColor = aColor; gl_Position = uProjection * uView * vec4(aPosition, 1.0); }";
  var LINE_FRAGMENT =
    "precision mediump float; varying vec3 vColor; uniform float uAlpha; void main() { gl_FragColor = vec4(vColor, uAlpha); }";
  var canvas = null;
  var gl = null;
  var solidProgram = null;
  var lineProgram = null;
  var solid = { position: null, normal: null, count: 0 };
  var edges = { position: null, color: null, count: 0 };
  var axes = { position: null, color: null, count: 0 };
  var box = { position: null, color: null, count: 0 };
  var bounds = null;
  var camera = M.makeCamera();
  var mode = "shaded";
  var showAxes = true;
  var showBox = true;
  var ready = false;
  var frameNeeded = false;
  var dragging = false;
  var panning = false;
  var lastX = 0;
  var lastY = 0;
  var pendingMesh = null;
  var pendingMessage = null;
  var projection = null;
  var view = null;
  function byId(id) {
    return document.getElementById(id);
  }
  function showOverlay(title, detail) {
    var overlay = byId("viewport-overlay");
    if (byId("overlay-title")) {
      byId("overlay-title").textContent = title;
    }
    if (byId("overlay-detail")) {
      byId("overlay-detail").textContent = detail;
    }
    if (overlay) {
      overlay.hidden = false;
    }
  }
  function hideOverlay() {
    var overlay = byId("viewport-overlay");
    if (overlay) {
      overlay.hidden = true;
    }
  }
  function compile(type, source) {
    var shader = gl.createShader(type);
    gl.shaderSource(shader, source);
    gl.compileShader(shader);
    if (!gl.getShaderParameter(shader, gl.COMPILE_STATUS)) {
      throw new Error(
        "the shader did not compile: " + gl.getShaderInfoLog(shader),
      );
    }
    return shader;
  }
  function makeProgram(vertex, fragment) {
    var program = gl.createProgram();
    gl.attachShader(program, compile(gl.VERTEX_SHADER, vertex));
    gl.attachShader(program, compile(gl.FRAGMENT_SHADER, fragment));
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) {
      throw new Error(
        "the program did not link: " + gl.getProgramInfoLog(program),
      );
    }
    var loc = function (name) {
      return gl.getAttribLocation(program, name);
    };
    var uni = function (name) {
      return gl.getUniformLocation(program, name);
    };
    return {
      program: program,
      position: loc("aPosition"),
      normal: loc("aNormal"),
      color: loc("aColor"),
      projection: uni("uProjection"),
      view: uni("uView"),
      light: uni("uLight"),
      fill: uni("uColor"),
      alpha: uni("uAlpha"),
    };
  }
  function buffer(data) {
    var target = gl.createBuffer();
    gl.bindBuffer(gl.ARRAY_BUFFER, target);
    gl.bufferData(gl.ARRAY_BUFFER, data, gl.STATIC_DRAW);
    return target;
  }
  function colorBuffer(count, color) {
    var data = new Float32Array(count * 3);
    for (var i = 0; i < count; i++) {
      data[i * 3] = color[0];
      data[i * 3 + 1] = color[1];
      data[i * 3 + 2] = color[2];
    }
    return buffer(data);
  }
  function bindAttribute(location, target) {
    if (location === null || location < 0 || !target) {
      return;
    }
    gl.bindBuffer(gl.ARRAY_BUFFER, target);
    gl.vertexAttribPointer(location, 3, gl.FLOAT, false, 0, 0);
    gl.enableVertexAttribArray(location);
  }
  function resize() {
    var ratio = global.devicePixelRatio || 1;
    var width = Math.max(1, Math.round(canvas.clientWidth * ratio));
    var height = Math.max(1, Math.round(canvas.clientHeight * ratio));
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
  }
  function drawLines(target, alpha) {
    if (!target.position || target.count === 0) {
      return;
    }
    gl.useProgram(lineProgram.program);
    gl.uniformMatrix4fv(lineProgram.projection, false, projection);
    gl.uniformMatrix4fv(lineProgram.view, false, view);
    gl.uniform1f(lineProgram.alpha, alpha);
    bindAttribute(lineProgram.position, target.position);
    bindAttribute(lineProgram.color, target.color);
    gl.drawArrays(gl.LINES, 0, target.count);
  }
  function render() {
    frameNeeded = false;
    if (!gl) {
      return;
    }
    resize();
    gl.viewport(0, 0, canvas.width, canvas.height);
    gl.clearColor(BACKGROUND[0], BACKGROUND[1], BACKGROUND[2], 1);
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT);
    if (!ready) {
      return;
    }
    var near = Math.max(camera.distance * 0.01, 0.001);
    var far = camera.distance * 10 + (bounds ? bounds.radius * 10 : 100) + 100;
    projection = M.perspective(
      camera.fov,
      canvas.width / Math.max(canvas.height, 1),
      near,
      far,
    );
    view = M.lookAt(M.eyeOf(camera), camera.target, [0, 1, 0]);
    if (mode !== "wireframe" && solid.count > 0) {
      gl.useProgram(solidProgram.program);
      gl.uniformMatrix4fv(solidProgram.projection, false, projection);
      gl.uniformMatrix4fv(solidProgram.view, false, view);
      gl.uniform3f(solidProgram.light, LIGHT[0], LIGHT[1], LIGHT[2]);
      gl.uniform3f(
        solidProgram.fill,
        PART_COLOR[0],
        PART_COLOR[1],
        PART_COLOR[2],
      );
      bindAttribute(solidProgram.position, solid.position);
      bindAttribute(solidProgram.normal, solid.normal);
      gl.drawArrays(gl.TRIANGLES, 0, solid.count);
    }
    if (mode !== "shaded") {
      drawLines(edges, 1);
    }
    if (showAxes) {
      drawLines(axes, 1);
    }
    if (showBox) {
      drawLines(box, 0.85);
    }
  }
  function requestRender() {
    if (frameNeeded) {
      return;
    }
    frameNeeded = true;
    global.requestAnimationFrame(render);
  }
  /* Re-frame the camera on the bounding sphere of the mesh. */
  function resetView() {
    if (!bounds) {
      return;
    }
    M.frameCamera(
      camera,
      bounds,
      canvas.clientWidth / Math.max(canvas.clientHeight, 1),
    );
    requestRender();
  }
  function setMesh(payload) {
    if (!gl) {
      pendingMesh = payload;
      return;
    }
    var positions = payload && payload.positions ? payload.positions : [];
    var indices = payload && payload.indices ? payload.indices : [];
    if (!positions.length || !indices.length) {
      setEmptyState("the mesh payload holds no triangle");
      return;
    }
    bounds = M.computeBounds(positions);
    var flat = M.buildFlatShadedMesh(positions, indices);
    solid.position = buffer(flat.positions);
    solid.normal = buffer(flat.normals);
    solid.count = flat.vertexCount;
    var edgeData = M.buildEdgeLines(positions, indices);
    edges.position = buffer(edgeData);
    edges.color = colorBuffer(edgeData.length / 3, EDGE_COLOR);
    edges.count = edgeData.length / 3;
    var axisData = M.buildAxes(bounds);
    axes.position = buffer(axisData.positions);
    axes.color = buffer(axisData.colors);
    axes.count = axisData.positions.length / 3;
    var boxData = M.buildBoxLines(bounds);
    box.position = buffer(boxData);
    box.color = colorBuffer(boxData.length / 3, BOX_COLOR);
    box.count = boxData.length / 3;
    ready = true;
    hideOverlay();
    resetView();
  }
  /* The failed or empty workspace: clear the scene and show the reason. */
  function setEmptyState(message) {
    if (!gl) {
      pendingMessage = message;
      return;
    }
    ready = false;
    bounds = null;
    solid.count = 0;
    edges.count = 0;
    axes.count = 0;
    box.count = 0;
    showOverlay(
      "No geometry to draw",
      message || "the workspace holds no usable STEP file",
    );
    requestRender();
  }
  function onPointerDown(event) {
    if (!ready) {
      return;
    }
    dragging = true;
    panning = event.shiftKey || event.button === 1 || event.button === 2;
    lastX = event.clientX;
    lastY = event.clientY;
    if (canvas.setPointerCapture) {
      canvas.setPointerCapture(event.pointerId);
    }
    event.preventDefault();
  }
  function onPointerMove(event) {
    if (!dragging) {
      return;
    }
    var dx = event.clientX - lastX;
    var dy = event.clientY - lastY;
    lastX = event.clientX;
    lastY = event.clientY;
    if (panning) {
      M.pan(camera, dx, dy, canvas.clientHeight);
    } else {
      M.orbit(camera, dx, dy);
    }
    requestRender();
  }
  function onPointerUp(event) {
    dragging = false;
    if (
      canvas.releasePointerCapture &&
      canvas.hasPointerCapture &&
      canvas.hasPointerCapture(event.pointerId)
    ) {
      canvas.releasePointerCapture(event.pointerId);
    }
  }
  function onWheel(event) {
    if (!ready) {
      return;
    }
    event.preventDefault();
    M.zoom(camera, event.deltaY, bounds ? bounds.radius : 1);
    requestRender();
  }
  function each(nodes, action) {
    Array.prototype.forEach.call(nodes, action);
  }
  /* The toolbar: the view mode, the two overlays and the reset. */
  function wireToolbar() {
    var modeButtons = document.querySelectorAll("[data-mode]");
    each(modeButtons, function (button) {
      button.addEventListener("click", function () {
        mode = button.getAttribute("data-mode");
        each(modeButtons, function (other) {
          other.classList.toggle("is-active", other === button);
        });
        requestRender();
      });
    });
    each(document.querySelectorAll("[data-toggle]"), function (button) {
      button.addEventListener("click", function () {
        var on = !button.classList.contains("is-active");
        button.classList.toggle("is-active", on);
        if (button.getAttribute("data-toggle") === "axes") {
          showAxes = on;
        } else {
          showBox = on;
        }
        requestRender();
      });
    });
    if (byId("reset-view")) {
      byId("reset-view").addEventListener("click", resetView);
    }
  }
  function wireControls() {
    canvas.addEventListener("pointerdown", onPointerDown);
    canvas.addEventListener("pointermove", onPointerMove);
    canvas.addEventListener("pointerup", onPointerUp);
    canvas.addEventListener("pointercancel", onPointerUp);
    canvas.addEventListener("wheel", onWheel, { passive: false });
    canvas.addEventListener("contextmenu", function (event) {
      event.preventDefault();
    });
  }
  function init() {
    canvas = byId("viewport-canvas");
    if (!canvas) {
      return;
    }
    gl =
      canvas.getContext("webgl2") ||
      canvas.getContext("webgl") ||
      canvas.getContext("experimental-webgl");
    if (!gl) {
      showOverlay(
        "WebGL is unavailable",
        "this browser has no WebGL context, so the viewport cannot draw",
      );
      return;
    }
    try {
      solidProgram = makeProgram(SOLID_VERTEX, SOLID_FRAGMENT);
      lineProgram = makeProgram(LINE_VERTEX, LINE_FRAGMENT);
    } catch (error) {
      showOverlay(
        "The shaders did not build",
        String(error && error.message ? error.message : error),
      );
      return;
    }
    gl.enable(gl.DEPTH_TEST);
    gl.depthFunc(gl.LEQUAL);
    gl.disable(gl.CULL_FACE);
    gl.enable(gl.BLEND);
    gl.blendFunc(gl.SRC_ALPHA, gl.ONE_MINUS_SRC_ALPHA);
    gl.enable(gl.POLYGON_OFFSET_FILL);
    gl.polygonOffset(1, 1);
    wireControls();
    wireToolbar();
    global.addEventListener("resize", requestRender);
    if (pendingMesh) {
      var mesh = pendingMesh;
      pendingMesh = null;
      setMesh(mesh);
    } else if (pendingMessage) {
      var note = pendingMessage;
      pendingMessage = null;
      setEmptyState(note);
    }
    requestRender();
  }
  /* Flat pattern section: shows blank size, thickness, bends, K-factor, method,
   * and a download link when the manifest declares a flat pattern. */
  function addFact(list, label, value) {
    var term = document.createElement("dt");
    term.textContent = label;
    var detail = document.createElement("dd");
    detail.textContent = value;
    list.appendChild(term);
    list.appendChild(detail);
  }
  function fixNum(value) {
    var n = Number(value);
    return isFinite(n) ? n.toFixed(3) : String(value);
  }
  function renderFlatPattern(manifest) {
    var panel = byId("flat-pattern-panel");
    if (!panel) {
      return;
    }
    var flat = manifest && manifest.flat_pattern;
    if (!flat || typeof flat !== "object") {
      panel.hidden = true;
      return;
    }
    panel.hidden = false;
    var facts = byId("flat-pattern-facts");
    var errorNode = byId("flat-pattern-error");
    var download = byId("flat-pattern-download");
    if (facts) {
      while (facts.firstChild) {
        facts.removeChild(facts.firstChild);
      }
    }
    if (flat.status === "ok") {
      if (errorNode) {
        errorNode.hidden = true;
      }
      if (download) {
        download.hidden = false;
        download.setAttribute("href", "/api/flat-pattern/dxf");
      }
      if (facts) {
        addFact(
          facts,
          "Blank size",
          fixNum(flat.flat_length_mm) +
            " x " +
            fixNum(flat.flat_width_mm) +
            " mm",
        );
        addFact(facts, "Thickness", fixNum(flat.thickness_mm) + " mm");
        addFact(facts, "Bends", String(flat.bend_count));
        addFact(facts, "K-factor", String(flat.k_factor));
        addFact(facts, "Method", String(flat.method || ""));
      }
    } else if (flat.status === "error") {
      if (errorNode) {
        errorNode.textContent =
          "Flat pattern unavailable: " + String(flat.error || "unknown error");
        errorNode.hidden = false;
      }
      if (download) {
        download.hidden = true;
      }
      if (facts) {
        addFact(facts, "Status", "error");
      }
    }
  }
  function fetchManifest() {
    fetch("/api/manifest", { headers: { Accept: "application/json" } })
      .then(function (r) {
        return r.json();
      })
      .then(function (manifest) {
        renderFlatPattern(manifest);
        if (manifest && manifest.empty === true) {
          setEmptyState(
            "Empty workspace — describe a part in the Work tab " +
              "or attach a drawing to begin.",
          );
        }
        renderReportActions(manifest);
        renderCompareRender(manifest);
      })
      .catch(function () {});
  }
  /* The receipt report row: hidden while the workspace is empty, otherwise
   * pointed at the known active revision or the active one. */
  function renderReportActions(manifest) {
    var actions = byId("report-actions");
    if (!actions) {
      return;
    }
    if (manifest && manifest.empty === true) {
      actions.hidden = true;
      return;
    }
    actions.hidden = false;
    var revision =
      manifest && typeof manifest.active_revision === "string"
        ? manifest.active_revision
        : "";
    var app = global.AturbApp;
    if (!revision && app && app.state) {
      revision = String(app.state.active_revision || "");
    }
    if (!revision) {
      return;
    }
    var view = byId("report-view-link");
    var download = byId("report-download-link");
    if (view) {
      view.setAttribute(
        "href",
        "/api/report/" + encodeURIComponent(revision) + ".html",
      );
    }
    if (download) {
      download.setAttribute(
        "href",
        "/api/report/" + encodeURIComponent(revision) + ".html?download=1",
      );
    }
  }
  /* The side-by-side active render: prefers the sheet view, falls back to the
   * first declared render, and cache-busts so a fresh render shows at once. */
  function renderCompareRender(manifest) {
    var select = byId("compare-render-view");
    var img = byId("compare-render-img");
    var empty = byId("compare-render-empty");
    if (!select || !img || !empty) {
      return;
    }
    var views = Array.isArray(manifest && manifest.renders)
      ? manifest.renders
      : [];
    while (select.firstChild) {
      select.removeChild(select.firstChild);
    }
    if (!views.length) {
      select.hidden = true;
      img.hidden = true;
      img.removeAttribute("src");
      empty.hidden = false;
      return;
    }
    var preferred = views.indexOf("sheet") >= 0 ? "sheet" : String(views[0]);
    views.forEach(function (view) {
      var option = document.createElement("option");
      option.value = String(view);
      option.textContent = String(view);
      select.appendChild(option);
    });
    select.value = preferred;
    select.hidden = views.length < 2;
    img.hidden = false;
    empty.hidden = true;
    img.setAttribute(
      "src",
      "/api/renders/" + encodeURIComponent(preferred) + "?t=" + Date.now(),
    );
  }
  /* ADR-0024 Grounded-UI Honesty Rule: the badge of a step is computed from
   * its measured data only; a free-text verify focus is never a verdict. */
  function stepBadge(step) {
    var jobs = global.AturbJobs;
    var label =
      jobs && typeof jobs.stepVerificationLabel === "function"
        ? jobs.stepVerificationLabel(step)
        : "Intent — not measured";
    var span = document.createElement("span");
    span.className =
      label === "Intent — not measured"
        ? "step-intent-badge"
        : label === "Measured — passed"
          ? "step-measured-ok"
          : "step-measured-fail";
    span.textContent = label;
    return span;
  }
  function renderConstructSteps(body) {
    var steps = byId("construct-steps");
    if (!steps) {
      return;
    }
    while (steps.firstChild) {
      steps.removeChild(steps.firstChild);
    }
    var jobs = global.AturbJobs;
    var list = Array.isArray(body.steps) ? body.steps : [];
    list.forEach(function (step) {
      var div = document.createElement("div");
      div.className = "construct-step";
      var title = document.createElement("span");
      title.className = "construct-step-title";
      title.textContent =
        (step.step_id || "") +
        " - " +
        (step.title || "") +
        (step.status ? ": " + step.status : "");
      div.appendChild(title);
      div.appendChild(stepBadge(step));
      var focus = String(step.verify_focus || "").trim();
      var measured =
        jobs && typeof jobs.isStepMeasured === "function"
          ? jobs.isStepMeasured(step)
          : false;
      if (focus && !measured) {
        var note = document.createElement("div");
        note.className = "construct-step-focus";
        note.textContent = "Focus: " + focus;
        div.appendChild(note);
      }
      steps.appendChild(div);
    });
    if (body.failed_step) {
      var fail = document.createElement("div");
      fail.className = "construct-step construct-step-failed";
      fail.textContent =
        "Failed at " + body.failed_step + (body.error ? ": " + body.error : "");
      steps.appendChild(fail);
    }
  }
  function submitConstruct() {
    var input = byId("construct-input");
    var button = byId("construct-submit");
    var status = byId("construct-status");
    if (!input || !button) {
      return;
    }
    var text = input.value.trim();
    if (!text) {
      if (status) {
        status.textContent = "Type a requirement first.";
        status.hidden = false;
        status.className = "error-text";
      }
      return;
    }
    button.disabled = true;
    button.textContent = "Constructing...";
    if (status) {
      status.textContent = "Constructing...";
      status.hidden = false;
      status.className = "note";
    }
    var steps = byId("construct-steps");
    if (steps) {
      while (steps.firstChild) {
        steps.removeChild(steps.firstChild);
      }
    }
    if (global.AturbTrace) {
      global.AturbTrace.start();
    }
    var finish = function () {
      button.disabled = false;
      button.textContent = "Construct";
      if (global.AturbTrace) {
        global.AturbTrace.stop();
      }
    };
    var jobs = global.AturbJobs;
    if (!jobs || typeof jobs.start !== "function") {
      /* jobs.js did not load: fall back to the synchronous endpoint. */
      fetch("/api/construct", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Accept: "application/json",
        },
        body: JSON.stringify({ prompt: text }),
      })
        .then(function (response) {
          return response.text().then(function (raw) {
            var body = {};
            try {
              body = raw ? JSON.parse(raw) : {};
            } catch (e) {
              body = {};
            }
            return { ok: response.ok, status: response.status, body: body };
          });
        })
        .then(function (result) {
          finish();
          var body = result.body || {};
          if (result.ok && body.status === "ok") {
            if (status) {
              status.textContent =
                "Constructed " +
                (body.steps_completed || 0) +
                "/" +
                (body.total_steps || 0) +
                " steps - revision " +
                (body.active_revision || "");
              status.className = "note";
              status.hidden = false;
            }
            renderConstructSteps(body);
            var app = global.AturbApp;
            if (app && typeof app.reload === "function") {
              app.reload();
            }
            fetchManifest();
          } else {
            if (status) {
              status.textContent =
                body.error || "the request answered " + result.status;
              status.className = "error-text";
              status.hidden = false;
            }
            renderConstructSteps(body);
          }
        })
        .catch(function (error) {
          finish();
          if (status) {
            status.textContent = String(
              error && error.message ? error.message : error,
            );
            status.className = "error-text";
            status.hidden = false;
          }
        });
      return;
    }
    jobs.start(
      "construct",
      { requirement: text },
      {
        onStarted: function () {},
        onProgress: function () {},
        onDone: function (snapshot) {
          var snap = snapshot || {};
          var body = snap.result || {};
          if (snap.status === "cancelled") {
            if (status) {
              status.textContent =
                "Cancelled — " + (snap.error || "cancelled by user");
              status.className = "note";
              status.hidden = false;
            }
            renderConstructSteps(body);
            finish();
            return;
          }
          if (snap.status === "failed") {
            if (status) {
              status.textContent = snap.error || "the job failed";
              status.className = "error-text";
              status.hidden = false;
            }
            renderConstructSteps(body);
            finish();
            return;
          }
          if (body.status === "ok") {
            if (status) {
              status.textContent =
                "Constructed " +
                (body.steps_completed || 0) +
                "/" +
                (body.total_steps || 0) +
                " steps - revision " +
                (body.active_revision || "");
              status.className = "note";
              status.hidden = false;
            }
            renderConstructSteps(body);
            var app = global.AturbApp;
            if (app && typeof app.reload === "function") {
              app.reload();
            }
            fetchManifest();
          } else {
            var msg = body.error || "the construct answered without a result";
            if (status) {
              status.textContent = msg;
              status.className = "error-text";
              status.hidden = false;
            }
            renderConstructSteps(body);
          }
          finish();
        },
        onError: function (message) {
          if (status) {
            status.textContent = String(
              message || "the job could not be started",
            );
            status.className = "error-text";
            status.hidden = false;
          }
          finish();
        },
      },
    );
  }
  function wireConstruct() {
    var button = byId("construct-submit");
    if (button) {
      button.addEventListener("click", submitConstruct);
    }
    fetchManifest();
  }
  global.AturbViewer = {
    setMesh: setMesh,
    setEmptyState: setEmptyState,
    resetView: resetView,
  };
  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
    document.addEventListener("DOMContentLoaded", wireConstruct);
  } else {
    init();
    wireConstruct();
  }
})(window);
