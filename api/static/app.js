(() => {
  const $ = (id) => document.getElementById(id);
  const STAGES = ["photos", "pose", "measurements"];
  const STAGE_TEXT = {
    queued: "Waiting for a free worker...",
    photos: "Dropping blurry frames...",
    pose: "Finding the body...",
    measurements: "Scaling to the height you entered...",
  };
  let payment = { required: false };
  let pollTimer = null;
  let otpStep = "phone";

  function showError(message) {
    const el = $("error");
    if (!el) return;
    el.textContent = message;
    el.hidden = !message;
  }

  async function api(path, options = {}) {
    const response = await fetch(path, { credentials: "same-origin", ...options });
    let body = {};
    try { body = await response.json(); } catch (_) {}
    return { ok: response.ok, status: response.status, body };
  }

  function formatUntil(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "";
    return d.toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" });
  }

  function renderAuth(user, authenticated) {
    const form = $("otp-form");
    const status = $("auth-status");
    const userEl = $("auth-user");
    const logout = $("otp-logout");
    if (!form) return;
    if (authenticated && user) {
      otpStep = "signed-in";
      form.hidden = true;
      if (status) status.textContent = "Signed in.";
      if (userEl) {
        userEl.hidden = false;
        userEl.textContent = (user.name ? user.name + " · " : "") + (user.phone || "");
      }
      if (logout) logout.hidden = false;
    } else {
      form.hidden = false;
      if (userEl) userEl.hidden = true;
      if (logout) logout.hidden = true;
      if (status) status.textContent = "Use your phone number. We send a one-time code — no password.";
      setOtpStep("phone");
    }
  }

  function setOtpStep(step) {
    otpStep = step;
    const codeWrap = $("otp-code-wrap");
    const hint = $("otp-hint");
    const submit = $("otp-submit");
    if (codeWrap) codeWrap.hidden = step !== "code";
    if (submit) submit.textContent = step === "code" ? "Verify code" : "Send code";
    if (hint && step !== "code") hint.hidden = true;
  }

  function renderEntitlement(entitlement) {
    if (!$("billing")) return;
    const e = entitlement || {};
    $("billing").hidden = false;
    let text = `Subscribe for ${payment.price_label || "a plan"} to unlock scans.`;
    if (e.subscription_active) {
      text = `Subscription active (${payment.price_label || "plan"}): unlimited scans.`;
    } else if (e.plan_active && e.paid_until) {
      const period = e.interval === "year" || e.interval === "yearly" ? "Yearly" : "Monthly";
      text = `${period} plan active until ${formatUntil(e.paid_until)}. Unlimited scans until then.`;
    } else if (e.scans_remaining > 0) {
      text = `${e.scans_remaining} scan(s) remaining.`;
    }
    $("billing-status").textContent = text;
    if ($("portal-btn")) $("portal-btn").hidden = !e.customer || !e.subscription_active;
    if ($("buy-btn")) $("buy-btn").hidden = Boolean(e.subscription_active || e.plan_active);
  }

  async function claim(transactionId, email = "", attempt = 0) {
    const { ok, status, body } = await api("/api/payments/claim", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ transaction_id: transactionId, email }),
    });
    if (ok) { showError(""); renderEntitlement(body.entitlement); return; }
    if (status === 409 && attempt < 10) { setTimeout(() => claim(transactionId, email, attempt + 1), 2000); return; }
    if (body.email_required && $("restore-details")) {
      $("restore-details").open = true;
      $("restore-txn").value = transactionId;
      $("restore-email").focus();
    }
    showError(body.message || "Could not confirm your payment");
  }

  async function loadMe() {
    const { body } = await api("/api/auth/me");
    renderAuth(body.user, body.authenticated);
    if (body.entitlement) renderEntitlement(body.entitlement);
    return body;
  }

  async function initPayments() {
    const { body } = await api("/api/payments/config");
    payment = body || {};
    if (payment.authenticated) await loadMe();
    if (!payment.required || !$("buy-btn")) {
      if (payment.entitlement) renderEntitlement(payment.entitlement);
      return;
    }
    $("buy-btn").textContent = `Subscribe – ${payment.price_label}`;
    renderEntitlement(payment.entitlement || {});
    claimFromRedirect();
    if (!window.Paddle || !payment.client_token) return;
    if (payment.environment === "sandbox") Paddle.Environment.set("sandbox");
    Paddle.Initialize({
      token: payment.client_token,
      eventCallback: (event) => {
        if (event.name === "checkout.completed" && event.data && event.data.transaction_id) {
          claim(event.data.transaction_id);
        }
      },
    });
  }

  function claimFromRedirect() {
    const params = new URLSearchParams(window.location.search);
    const transactionId = params.get("transaction_id") || params.get("transactionId");
    if (!transactionId) return;
    params.delete("transaction_id");
    params.delete("transactionId");
    const query = params.toString();
    window.history.replaceState(null, "", window.location.pathname + (query ? `?${query}` : ""));
    claim(transactionId);
  }

  function hostedCheckoutUrl() {
    const url = new URL(payment.checkout_url);
    const isHosted = /(^|\.)pay\.paddle\.io$/.test(url.hostname);
    if (isHosted && payment.price_id && !url.searchParams.has("price_id")) {
      url.searchParams.set("price_id", payment.price_id);
    }
    return url.toString();
  }

  if ($("buy-btn")) {
    $("buy-btn").addEventListener("click", () => {
      if (payment.checkout_url) { window.location.href = hostedCheckoutUrl(); return; }
      if (window.Paddle && payment.price_id) {
        Paddle.Checkout.open({ items: [{ priceId: payment.price_id, quantity: 1 }] });
      } else {
        showError("Checkout is not configured. Pay via UPI and ask admin to Mark paid.");
      }
    });
  }
  if ($("portal-btn")) {
    $("portal-btn").addEventListener("click", async () => {
      const { ok, body } = await api("/api/payments/portal", { method: "POST" });
      if (ok && body.url) window.open(body.url, "_blank", "noopener");
      else showError(body.message || "Could not open billing portal");
    });
  }

  if ($("otp-form")) {
    $("otp-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      showError("");
      const phone = ($("otp-phone") || {}).value || "";
      const name = ($("otp-name") || {}).value || "";
      const code = ($("otp-code") || {}).value || "";
      const submit = $("otp-submit");
      if (submit) submit.disabled = true;
      try {
        if (otpStep === "code") {
          const { ok, body } = await api("/api/auth/otp/verify", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ phone, code, name }),
          });
          if (!ok) { showError(body.message || "Could not verify code"); return; }
          renderAuth(body.user, true);
          renderEntitlement(body.entitlement || {});
          showError("");
        } else {
          const { ok, body } = await api("/api/auth/otp/request", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ phone, name }),
          });
          if (!ok) { showError(body.message || "Could not send code"); return; }
          setOtpStep("code");
          const hint = $("otp-hint");
          if (hint) {
            hint.hidden = false;
            hint.textContent = body.dev_code
              ? `Dev code: ${body.dev_code} (SMS console mode)`
              : `Code sent to ${body.phone || phone}. Valid ${Math.round((body.expires_in || 300) / 60)} min.`;
          }
          if ($("otp-code")) $("otp-code").focus();
        }
      } finally {
        if (submit) submit.disabled = false;
      }
    });
  }
  if ($("otp-logout")) {
    $("otp-logout").addEventListener("click", async () => {
      await api("/api/auth/logout", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      renderAuth(null, false);
      renderEntitlement({});
    });
  }

  const uploadForm = $("upload-form");
  if (uploadForm && !$("height-cm")) {
    const wrap = document.createElement("label");
    wrap.className = "muted";
    wrap.style.display = "block";
    wrap.style.marginTop = "14px";
    wrap.innerHTML = 'Person height (cm) <input id="height-cm" type="number" min="120" max="220" step="0.5" required placeholder="175" style="margin-left:8px;padding:8px 10px;border-radius:8px;border:1px solid rgba(148,163,184,.35);background:#0b1020;color:#e6edf7;width:7rem">';
    const actions = uploadForm.querySelector(".form-actions");
    uploadForm.insertBefore(wrap, actions);
  }

  const dropzone = $("dropzone");
  if ($("photos") && dropzone) {
    $("photos").addEventListener("change", () => {
      const files = $("photos").files;
      dropzone.classList.toggle("has-file", Boolean(files && files.length));
      $("dz-title").textContent = files && files.length
        ? `${files.length} photo${files.length > 1 ? "s" : ""} selected`
        : "Drop photos here or browse";
    });
    ["dragenter", "dragover"].forEach((type) => dropzone.addEventListener(type, (event) => {
      event.preventDefault();
      dropzone.classList.add("dragover");
    }));
    dropzone.addEventListener("dragleave", () => dropzone.classList.remove("dragover"));
    dropzone.addEventListener("drop", (event) => {
      event.preventDefault();
      dropzone.classList.remove("dragover");
      if (!event.dataTransfer || !event.dataTransfer.files.length) return;
      $("photos").files = event.dataTransfer.files;
      $("photos").dispatchEvent(new Event("change"));
    });
  }

  if ($("restore-form")) {
    $("restore-form").addEventListener("submit", (event) => {
      event.preventDefault();
      claim($("restore-txn").value.trim(), $("restore-email").value.trim());
    });
  }

  function setStage(stage) {
    const current = STAGES.indexOf(stage);
    document.querySelectorAll("#steps li").forEach((li) => {
      const index = STAGES.indexOf(li.dataset.stage);
      li.classList.toggle("done", stage === "done" || (current >= 0 && index < current));
      li.classList.toggle("active", index === current);
    });
  }

  function label(key) {
    return key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
  }

  function renderResults(job) {
    const result = job.result;
    const tbody = $("measurements");
    tbody.replaceChildren();
    const entries = Object.entries(result.measurements);
    entries.sort(([a], [b]) => (a === "height" ? -1 : b === "height" ? 1 : a.localeCompare(b)));
    entries.forEach(([key, m]) => {
      const row = document.createElement("tr");
      const name = document.createElement("td");
      name.textContent = label(key);
      const value = document.createElement("td");
      value.textContent = `${m.value_cm} cm`;
      const method = document.createElement("td");
      const tag = document.createElement("span");
      tag.className = `tag ${m.method}`;
      tag.textContent = m.method;
      method.appendChild(tag);
      row.append(name, value, method);
      tbody.appendChild(row);
    });
    $("confidence").textContent = `Confidence: ${result.confidence}`;
    const anchor = result.scale && result.scale.known_cm;
    $("model-stats").textContent = anchor
      ? `Scaled to ${anchor} cm. Girths are 2\u03c0r on the body widths. No points tapped.`
      : (result.note || "");
    $("results").hidden = false;
  }

  const JOB_KEY = "measulor.activeJob";

  function remember(jobId) {
    try {
      if (jobId) localStorage.setItem(JOB_KEY, jobId);
      else localStorage.removeItem(JOB_KEY);
    } catch (_) {}
  }

  async function poll(jobId) {
    remember(jobId);
    if ($("submit-btn")) $("submit-btn").disabled = true;
    if ($("progress")) $("progress").hidden = false;
    const { ok, body } = await api(`/api/jobs/${jobId}`);
    if (!ok) { finish(); showError(body.message || "Lost track of the job"); return; }
    const job = body.job;
    setStage(job.stage);
    if ($("status")) $("status").textContent = STAGE_TEXT[job.stage] || "";
    if (job.status === "completed") { finish(); renderResults(job); return; }
    if (job.status === "failed") { finish(); showError(job.error); refreshEntitlement(); return; }
    pollTimer = setTimeout(() => poll(jobId), 1500);
  }

  function finish() {
    clearTimeout(pollTimer);
    remember(null);
    if ($("progress")) $("progress").hidden = true;
    if ($("submit-btn")) $("submit-btn").disabled = false;
  }

  async function refreshEntitlement() {
    const { body } = await api("/api/payments/config");
    renderEntitlement(body.entitlement || {});
  }

  if (uploadForm) {
    uploadForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      showError("");
      if ($("results")) $("results").hidden = true;
      const height = parseFloat(($("height-cm") || {}).value);
      if (!height || height < 120 || height > 220) {
        showError("Enter the person's height in cm. The tailor's height is the scale.");
        return;
      }
      const form = new FormData();
      const files = $("photos").files;
      if (!files || !files.length) {
        showError("Select at least one photo");
        return;
      }
      for (let i = 0; i < files.length; i++) form.append("photos", files[i]);
      form.append("height_cm", String(height));
      $("submit-btn").disabled = true;
      $("progress").hidden = false;
      $("status").textContent = "Uploading...";
      const { ok, body } = await api("/api/jobs", { method: "POST", body: form });
      if (!ok) {
        finish();
        showError(body.message || "Upload failed");
        if (body.auth_required && $("auth-card")) $("auth-card").scrollIntoView({ behavior: "smooth" });
        else if (body.payment_required && $("billing")) $("billing").scrollIntoView({ behavior: "smooth" });
        return;
      }
      renderEntitlement(body.entitlement || {});
      poll(body.job_id);
    });
  }

  initPayments().catch(() => {});
  loadMe().catch(() => {});
  let activeJob = null;
  try { activeJob = localStorage.getItem(JOB_KEY); } catch (_) {}
  if (activeJob) poll(activeJob);
})();
