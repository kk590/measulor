(() => {
  const $ = (id) => document.getElementById(id);
  const STAGES = ["photos", "pose", "measurements"];
  const STAGE_TEXT = {
    queued: "Queued — worker starting...",
    photos: "Selecting sharp frames (max 12 @ 480px for GPU)...",
    pose: "Pose / depth on GPU (or local fallback)...",
    measurements: "Computing measurements...",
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

  async function api(path, options = {}, retries = 2) {
    const timeoutMs = options.timeoutMs != null ? options.timeoutMs : 20000;
    const { timeoutMs: _drop, ...fetchOpts } = options;
    let lastErr = null;
    for (let attempt = 0; attempt <= retries; attempt++) {
      const ctrl = typeof AbortController !== "undefined" ? new AbortController() : null;
      const timer = ctrl ? setTimeout(() => ctrl.abort(), timeoutMs) : null;
      try {
        const response = await fetch(path, {
          credentials: "same-origin",
          ...fetchOpts,
          signal: ctrl ? ctrl.signal : undefined,
        });
        if (timer) clearTimeout(timer);
        let body = {};
        try { body = await response.json(); } catch (_) {}
        if ((response.status === 502 || response.status === 503) && attempt < retries) {
          await new Promise((r) => setTimeout(r, 800 * (attempt + 1)));
          continue;
        }
        return { ok: response.ok, status: response.status, body };
      } catch (err) {
        if (timer) clearTimeout(timer);
        lastErr = err;
        const name = (err && err.name) || "";
        const msg = (err && err.message) || String(err);
        if (attempt < retries && (name === "AbortError" || /fetch|network|Failed/i.test(msg))) {
          await new Promise((r) => setTimeout(r, 900 * (attempt + 1)));
          continue;
        }
        if (name === "AbortError") {
          return { ok: false, status: 0, body: { message: "Request timed out. Server may be busy — try again." } };
        }
        return {
          ok: false,
          status: 0,
          body: {
            message: "Network error (tunnel/server unreachable). Check GPU health or try again. " + msg,
          },
        };
      }
    }
    return { ok: false, status: 0, body: { message: (lastErr && lastErr.message) || "Request failed" } };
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
      if (status) status.textContent = "OTP once. Next time the app opens directly — or unlock with PIN / fingerprint offline.";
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

  function showLock(show) {
    const lock = $("lock-card");
    const auth = $("auth-card");
    if (lock) lock.hidden = !show;
    if (auth) auth.hidden = show;
  }

  function showPinSetup(show) {
    const el = $("pin-setup");
    if (el) el.hidden = !show;
  }

  function afterSignedIn(user, entitlement, fromOtp) {
    renderAuth(user, true);
    renderEntitlement(entitlement || {});
    showLock(false);
    const fb = window.MeasulorFirebaseAuth;
    if (fromOtp && fb && !fb.lockEnabled()) showPinSetup(true);
    else showPinSetup(false);
  }

  if ($("otp-form")) {
    $("otp-form").addEventListener("submit", async (event) => {
      event.preventDefault();
      showError("");
      const phoneRaw = ($("otp-phone") || {}).value || "";
      const name = ($("otp-name") || {}).value || "";
      const code = ($("otp-code") || {}).value || "";
      const submit = $("otp-submit");
      if (submit) submit.disabled = true;
      const fb = window.MeasulorFirebaseAuth;
      try {
        if (fb && fb.enabled()) {
          if (otpStep === "code") {
            const { ok, body } = await fb.verifyCode(code, name, api);
            if (!ok) { showError(body.message || "Could not complete sign-in"); return; }
            afterSignedIn(body.user, body.entitlement, true);
            showError("");
          } else {
            const phone = await fb.sendCode(phoneRaw);
            setOtpStep("code");
            const hint = $("otp-hint");
            if (hint) {
              hint.hidden = false;
              hint.textContent = "SMS sent to " + phone + ". Enter the code.";
            }
            if ($("otp-code")) $("otp-code").focus();
          }
        } else if (otpStep === "code") {
          const phone = fb ? fb.normalizePhone(phoneRaw) : phoneRaw;
          const { ok, body } = await api("/api/auth/otp/verify", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ phone, code, name }),
          });
          if (!ok) { showError(body.message || "Could not verify code"); return; }
          afterSignedIn(body.user, body.entitlement, true);
          showError("");
        } else {
          const phone = fb ? fb.normalizePhone(phoneRaw) : phoneRaw;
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
      } catch (err) {
        showError((err && err.message) || "Sign-in failed");
      } finally {
        if (submit) submit.disabled = false;
      }
    });
  }

  if ($("otp-logout")) {
    $("otp-logout").addEventListener("click", async () => {
      const fb = window.MeasulorFirebaseAuth;
      if (fb) await fb.signOut(api);
      else await api("/api/auth/logout", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" });
      renderAuth(null, false);
      renderEntitlement({});
      showPinSetup(false);
      showLock(false);
    });
  }

  if ($("setup-pin-save")) {
    $("setup-pin-save").addEventListener("click", async () => {
      const fb = window.MeasulorFirebaseAuth;
      if (!fb) return;
      const a = ($("setup-pin") || {}).value || "";
      const b = ($("setup-pin2") || {}).value || "";
      const note = $("setup-pin-note");
      if (a !== b) { if (note) note.textContent = "PINs do not match"; return; }
      try {
        await fb.setPin(a);
        if (note) note.textContent = "PIN saved. Next time unlock offline without SMS.";
        showPinSetup(false);
      } catch (err) {
        if (note) note.textContent = (err && err.message) || "Could not save PIN";
      }
    });
  }
  if ($("setup-pin-skip")) {
    $("setup-pin-skip").addEventListener("click", () => showPinSetup(false));
  }
  if ($("setup-fingerprint")) {
    $("setup-fingerprint").addEventListener("click", async () => {
      const fb = window.MeasulorFirebaseAuth;
      const note = $("setup-pin-note");
      if (!fb) return;
      try {
        await fb.enableFingerprint();
        if (note) note.textContent = "Fingerprint unlock enabled on this device.";
      } catch (err) {
        if (note) note.textContent = (err && err.message) || "Fingerprint not available";
      }
    });
  }

  async function tryUnlock() {
    const fb = window.MeasulorFirebaseAuth;
    if (!fb) return;
    const pin = ($("lock-pin") || {}).value || "";
    try {
      await fb.unlockWithPin(pin);
      showLock(false);
      showError("");
      await loadMe();
    } catch (err) {
      showError((err && err.message) || "Wrong PIN");
    }
  }
  if ($("lock-unlock")) $("lock-unlock").addEventListener("click", tryUnlock);
  if ($("lock-pin")) {
    $("lock-pin").addEventListener("keydown", (e) => {
      if (e.key === "Enter") tryUnlock();
    });
  }
  if ($("lock-fingerprint")) {
    $("lock-fingerprint").addEventListener("click", async () => {
      const fb = window.MeasulorFirebaseAuth;
      if (!fb) return;
      try {
        await fb.unlockWithFingerprint();
        showLock(false);
        showError("");
        await loadMe();
      } catch (err) {
        showError((err && err.message) || "Fingerprint failed");
      }
    });
  }
  if ($("lock-otp-again")) {
    $("lock-otp-again").addEventListener("click", async () => {
      const fb = window.MeasulorFirebaseAuth;
      if (fb) await fb.signOut(api);
      showLock(false);
      renderAuth(null, false);
    });
  }

  const existingHeight = $("height-cm");
  if (existingHeight) {
    const wrap = existingHeight.closest("label") || existingHeight.parentElement;
    if (wrap) wrap.remove();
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
    const scale = result.scale || {};
    if (scale.anchor === "height" && scale.known_cm) {
      $("model-stats").textContent =
        `Scaled to ${scale.known_cm} cm. Girths are 2\u03c0r on the body widths. No points tapped.`;
    } else if (scale.pose_cm) {
      $("model-stats").textContent =
        `Height estimated from pose: ${scale.pose_cm} cm. Girths are 2\u03c0r on the body widths.`;
    } else {
      $("model-stats").textContent = result.note || "";
    }
    $("results").hidden = false;
  }

  const JOB_KEY = "measulor.activeJob";

  function remember(jobId) {
    try {
      if (jobId) localStorage.setItem(JOB_KEY, jobId);
      else localStorage.removeItem(JOB_KEY);
    } catch (_) {}
  }

  let pollStartedAt = 0;
  async function poll(jobId) {
    remember(jobId);
    if (!pollStartedAt) pollStartedAt = Date.now();
    if ($("submit-btn")) $("submit-btn").disabled = true;
    if ($("progress")) $("progress").hidden = false;
    const { ok, body } = await api(`/api/jobs/${jobId}`, {}, 1);
    if (!ok) {
      finish();
      showError(body.message || "Lost track of the job (network). Retry upload.");
      return;
    }
    const job = body.job;
    setStage(job.stage);
    const elapsed = Math.round((Date.now() - pollStartedAt) / 1000);
    let statusText = STAGE_TEXT[job.stage] || job.stage || "Working...";
    if (elapsed > 25 && (job.stage === "pose" || job.stage === "measurements")) {
      statusText += " — GPU may be cold-starting (" + elapsed + "s)";
    } else if (elapsed > 5) {
      statusText += " (" + elapsed + "s)";
    }
    if ($("status")) $("status").textContent = statusText;
    if (job.status === "completed") { finish(); pollStartedAt = 0; renderResults(job); return; }
    if (job.status === "failed") {
      finish();
      pollStartedAt = 0;
      const err = job.error || "Processing failed";
      showError(/tunnel|GPU|offline|unreachable/i.test(err)
        ? err + " — local MediaPipe may still work if remote is optional."
        : err);
      refreshEntitlement();
      return;
    }
    if (elapsed > 180) {
      finish();
      pollStartedAt = 0;
      showError("Still processing after 3 minutes. Check /api/depth-engine/health — GPU tunnel may be down.");
      return;
    }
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

  const uploadForm = $("upload-form");
  if (uploadForm) {
    uploadForm.addEventListener("submit", async (event) => {
      event.preventDefault();
      showError("");
      if ($("results")) $("results").hidden = true;
      const form = new FormData();
      const files = $("photos").files;
      if (!files || !files.length) {
        showError("Select at least one photo");
        return;
      }
      for (let i = 0; i < files.length; i++) form.append("photos", files[i]);
      $("submit-btn").disabled = true;
      $("progress").hidden = false;
      $("status").textContent = "Uploading...";
      pollStartedAt = 0;
      const { ok, body } = await api("/api/jobs", { method: "POST", body: form }, 1);
      if (!ok) {
        finish();
        showError(body.message || "Upload failed (network or auth).");
        if (body.auth_required && $("auth-card")) $("auth-card").scrollIntoView({ behavior: "smooth" });
        else if (body.payment_required && $("billing")) $("billing").scrollIntoView({ behavior: "smooth" });
        return;
      }
      renderEntitlement(body.entitlement || {});
      poll(body.job_id);
    });
  }

  async function boot() {
    const fb = window.MeasulorFirebaseAuth;
    let restored = false;
    if (fb) {
      try {
        const info = await fb.init(api);
        restored = !!(info && info.restored);
      } catch (_) {}
    }
    if (fb && restored && fb.lockEnabled() && !fb.isUnlocked()) {
      showLock(true);
      if ($("lock-fingerprint")) $("lock-fingerprint").hidden = !fb.webauthnEnabled();
      const last = fb.lastUser();
      if (last && $("lock-status")) {
        $("lock-status").textContent =
          "Welcome back" + (last.phone ? " (" + last.phone + ")" : "") + ". Unlock with PIN or fingerprint.";
      }
    } else {
      showLock(false);
    }
    initPayments().catch(() => {});
    if (!(fb && restored && fb.lockEnabled() && !fb.isUnlocked())) {
      loadMe().catch(() => {});
    }
    api("/api/depth-engine/health", { timeoutMs: 8000 }, 0).then(({ body }) => {
      if (body && body.configured && body.ok === false) {
        console.warn("Depth engine offline:", body.message || body);
      }
    }).catch(() => {});
  }
  boot();

  let activeJob = null;
  try { activeJob = localStorage.getItem(JOB_KEY); } catch (_) {}
  if (activeJob) poll(activeJob);
})();
