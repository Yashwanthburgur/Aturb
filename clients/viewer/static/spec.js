/* Drawing-spec intake and confirmation for the ATURB viewer. */
(function (global) {
  "use strict";
  var current = null,
    selectedFile = null,
    busy = false;
  const byId = (id) => document.getElementById(id);
  const setStatus = (message, isError) => {
    const status = byId("spec-status");
    status.textContent = message || "";
    status.className = isError ? "error-text" : "note";
    status.hidden = !message;
  };
  const request = async (method, path, payload) => {
    const response = await fetch(path, {
      method,
      headers: {
        "Content-Type": "application/json",
        Accept: "application/json",
      },
      body: payload === undefined ? undefined : JSON.stringify(payload),
    });
    const body = await response.json();
    return { ok: response.ok, status: response.status, body };
  };
  const loadSpec = async () => {
    const result = await request("GET", "/api/spec");
    if (result.ok) render(result.body);
    else
      setStatus(result.body.error || "Unable to load the drawing spec", true);
    return result;
  };
  const encodeFile = (file) =>
    new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () =>
        resolve(String(reader.result).split(",", 2)[1] || "");
      reader.onerror = reject;
      reader.readAsDataURL(file);
    });
  const run = async (promise) => {
    busy = true;
    render(current);
    if (global.AturbTrace) global.AturbTrace.start();
    try {
      return await promise;
    } finally {
      busy = false;
      render(current);
      if (global.AturbTrace) global.AturbTrace.stop();
    }
  };
  function render(payload) {
    current = payload;
    const badge = byId("spec-badge"),
      content = byId("spec-content"),
      build = byId("spec-build"),
      confirm = byId("spec-confirm");
    const dot = byId("spec-tab-dot");
    if (dot) {
      const dotConfirmed = Boolean(
        payload && payload.spec && payload.spec.status === "confirmed",
      );
      dot.hidden = !(payload && payload.present);
      dot.className =
        "tab-dot " + (dotConfirmed ? "tab-dot-ok" : "tab-dot-pending");
    }
    if (!payload || !payload.present) {
      badge.textContent = "No drawing";
      badge.className = "spec-badge";
      content.hidden = true;
      build.disabled = true;
      confirm.disabled = true;
      return;
    }
    const spec = payload.spec || {},
      notes = spec.notes || {},
      confirmed = spec.status === "confirmed";
    badge.textContent = confirmed ? "CONFIRMED" : "PENDING";
    badge.className =
      "spec-badge " + (confirmed ? "badge-ok" : "badge-pending");
    content.hidden = false;
    const notesText = [
      "Material: " + (notes.material || "unknown"),
      "Thickness: " +
        (notes.thickness_mm == null ? "unknown" : notes.thickness_mm + " mm"),
      "Units: " + (notes.units || "unknown"),
      "Scale: " + (notes.scale || "unknown"),
      "Holes: " + (notes.hole_count == null ? "unknown" : notes.hole_count),
      "Diameters: " + ((notes.hole_diameters_mm || []).join(", ") || "none"),
    ].join("\n");
    const dims = (spec.dimensions || [])
      .map((d) =>
        [d.id, d.feature, d.value, d.unit, d.tolerance || "none"].join(" | "),
      )
      .join("\n");
    const issues =
      (payload.issues || [])
        .map((i) => i.severity + " " + i.code + ": " + i.message)
        .join("\n") || "No consistency issues.";
    const checks = (payload.spec_checks || [])
      .map(
        (c) =>
          (c.passed ? "[PASS] " : "[FAIL] ") +
          c.name +
          ": expected=" +
          c.expected +
          " actual=" +
          c.actual,
      )
      .join("\n");
    byId("spec-text").textContent = [
      spec.summary || "",
      notesText,
      "Dimensions:",
      dims,
      "Issues:",
      issues,
      checks ? "Checks:\n" + checks : "",
    ].join("\n");
    byId("spec-projection").value = notes.projection_angle || "unknown";
    byId("spec-projection").disabled = busy;
    const unknowns = byId("spec-unknowns");
    unknowns.textContent = "";
    const openUnknowns = (spec.unknowns || []).filter(
      (item) => !item.resolved_answer,
    );
    openUnknowns.forEach((item) => {
      const wrap = document.createElement("div");
      wrap.className = "spec-unknown";
      const label = document.createElement("label");
      label.textContent = item.question;
      const input = document.createElement("input");
      input.dataset.unknownId = item.id;
      Object.assign(input, { placeholder: item.question, disabled: busy });
      wrap.appendChild(label);
      wrap.appendChild(input);
      unknowns.appendChild(wrap);
    });
    byId("spec-allow-row").hidden = openUnknowns.length === 0;
    build.disabled = busy || !confirmed;
    confirm.disabled = busy;
    byId("spec-read").disabled = byId("spec-file").disabled = busy;
  }
  const fail = (error) =>
    setStatus(String(error && error.message ? error.message : error), true);
  /* Side-by-side drawing preview: a PNG/JPEG is shown from an object URL, a
   * PDF is named in the note until the reader has turned it into a spec. */
  let drawingUrl = null;
  const isImageFile = (file) => {
    if (!file) return false;
    const type = String(file.type || "");
    if (type === "image/png" || type === "image/jpeg") return true;
    const name = String(file.name || "").toLowerCase();
    return (
      name.endsWith(".png") || name.endsWith(".jpg") || name.endsWith(".jpeg")
    );
  };
  const isPdfFile = (file) => {
    if (!file) return false;
    if (String(file.type || "") === "application/pdf") return true;
    return String(file.name || "")
      .toLowerCase()
      .endsWith(".pdf");
  };
  const previewDrawing = (file) => {
    const img = byId("compare-drawing-img");
    const empty = byId("compare-drawing-empty");
    if (!img || !empty) return;
    if (drawingUrl) {
      URL.revokeObjectURL(drawingUrl);
      drawingUrl = null;
    }
    if (isImageFile(file)) {
      drawingUrl = URL.createObjectURL(file);
      img.src = drawingUrl;
      img.hidden = false;
      empty.hidden = true;
      return;
    }
    img.hidden = true;
    img.removeAttribute("src");
    empty.hidden = false;
    empty.textContent =
      file && isPdfFile(file)
        ? "PDF selected: " + file.name + " (preview available after reading)"
        : "Attach a PNG or JPEG drawing above to preview side by side.";
  };
  const wireCompareRenderView = () => {
    const select = byId("compare-render-view");
    if (!select) return;
    select.addEventListener("change", () => {
      const img = byId("compare-render-img");
      if (img && select.value) {
        img.src =
          "/api/renders/" +
          encodeURIComponent(select.value) +
          "?t=" +
          Date.now();
      }
    });
  };
  const readDrawing = async () => {
    if (!selectedFile) {
      setStatus("Choose a PNG, JPEG or PDF drawing first.", true);
      return;
    }
    setStatus("Reading drawing...", false);
    const type =
      selectedFile.type ||
      (selectedFile.name.toLowerCase().endsWith(".pdf")
        ? "application/pdf"
        : "image/png");
    const data = await encodeFile(selectedFile);
    const result = await run(
      request("POST", "/api/spec/read", {
        filename: selectedFile.name,
        media_type: type,
        data_b64: data,
      }),
    );
    if (result.ok && result.body.status === "ok") {
      render(result.body);
      setStatus("Drawing read; review and confirm the spec.", false);
    } else {
      setStatus(result.body.error || "The drawing could not be read", true);
    }
  };
  const confirmSpec = async () => {
    const answers = {};
    document.querySelectorAll("#spec-unknowns input").forEach((input) => {
      if (input.value.trim())
        answers[input.dataset.unknownId] = input.value.trim();
    });
    setStatus("Confirming spec...", false);
    const result = await run(
      request("POST", "/api/spec/confirm", {
        overrides: { projection_angle: byId("spec-projection").value },
        answers,
        allow_unresolved: Boolean(byId("spec-allow-unresolved").checked),
      }),
    );
    if (result.ok) {
      render(result.body);
      setStatus("Spec confirmed — Build is now unlocked.", false);
    } else {
      setStatus(result.body.error || "Confirmation was refused", true);
    }
  };
  const buildSpec = async () => {
    if (!current || !current.spec || current.spec.status !== "confirmed")
      return;
    setStatus("Building from confirmed spec...", false);
    const result = await run(
      request("POST", "/api/construct", { use_confirmed_spec: true }),
    );
    if (result.ok) {
      setStatus("Build " + (result.body.status || "ok"), false);
      if (global.AturbApp && typeof global.AturbApp.reload === "function")
        global.AturbApp.reload();
      await loadSpec();
    } else {
      setStatus(result.body.error || "The build was refused", true);
    }
  };
  const init = () => {
    document
      .querySelectorAll("#inspector-tabs .inspector-tab")
      .forEach((btn) => {
        btn.addEventListener("click", () => {
          document
            .querySelectorAll("#inspector-tabs .inspector-tab")
            .forEach((b) => {
              b.classList.toggle("is-active", b === btn);
            });
          document.querySelectorAll(".tab-pane").forEach((pane) => {
            pane.hidden = pane.dataset.tabPane !== btn.dataset.tab;
          });
        });
      });
    byId("spec-file").addEventListener("change", (event) => {
      selectedFile =
        event.target.files && event.target.files[0]
          ? event.target.files[0]
          : null;
      setStatus(selectedFile ? selectedFile.name : "", false);
      previewDrawing(selectedFile);
    });
    wireCompareRenderView();
    byId("spec-read").addEventListener("click", () =>
      readDrawing().catch(fail),
    );
    byId("spec-confirm").addEventListener("click", () =>
      confirmSpec().catch(fail),
    );
    byId("spec-build").addEventListener("click", () => buildSpec().catch(fail));
    loadSpec().catch(fail);
  };
  if (document.readyState === "loading")
    document.addEventListener("DOMContentLoaded", init);
  else init();
})(window);
