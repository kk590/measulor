(() => {
  const $ = (id) => document.getElementById(id);
  const video = $("cam");
  const overlay = $("overlay");
  const ctx = overlay.getContext("2d");
  let stream = null;
  let timer = null;
  let busy = false;
  let last = { ready: false };
  let blob = null;

  function setChips(data) {
    const light = $("chip-light");
    const crop = $("chip-crop");
    const ready = $("chip-ready");
    light.textContent = data.shady ? "Shady light" : "Light OK";
    light.className = "chip-status " + (data.shady ? "bad" : "good");
    crop.textContent = data.cropped ? "Cropped" : "Full body";
    crop.className = "chip-status " + (data.cropped ? "bad" : "good");
    ready.textContent = data.ready ? "Ready to capture" : "Adjust the shot";
    ready.className = "chip-status " + (data.ready ? "good" : "good");
    if (!data.ready) ready.className = "chip-status bad";
    $("tips").textContent = (data.instructions || []).join(" ");
    $("snap").disabled = false;
    $("snap").textContent = data.ready ? "Capture" : "Capture anyway";
  }

  function drawGuide() {
    const w = overlay.width;
    const h = overlay.height;
    ctx.clearRect(0, 0, w, h);
    ctx.strokeStyle = last.ready ? "#34d399" : "#fbbf24";
    ctx.lineWidth = 3;
    ctx.strokeRect(w * 0.22, h * 0.06, w * 0.56, h * 0.88);
    ctx.fillStyle = ctx.strokeStyle;
    ctx.font = "14px sans-serif";
    ctx.fillText(last.ready ? "Hold still" : "Fit head to feet in the box", 16, 28);
  }

  async function tick() {
    if (busy || !video.videoWidth) return;
    busy = true;
    const c = document.createElement("canvas");
    c.width = 480;
    c.height = Math.max(1, Math.round(video.videoHeight * (480 / video.videoWidth)));
    c.getContext("2d").drawImage(video, 0, 0, c.width, c.height);
    try {
      const res = await fetch("/api/camera/check", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        credentials: "same-origin",
        body: JSON.stringify({ image: c.toDataURL("image/jpeg", 0.7) }),
      });
      const body = await res.json();
      if (res.ok && body.success) {
        last = body;
        setChips(body);
      }
    } catch (_) {
      $("tips").textContent = "Camera check server is unreachable. You can still capture.";
    } finally {
      busy = false;
      drawGuide();
    }
  }

  async function start() {
    $("cam-error").hidden = true;
    try {
      stream = await navigator.mediaDevices.getUserMedia({
        audio: false,
        video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
      });
    } catch (err) {
      $("cam-error").hidden = false;
      $("cam-error").textContent =
        "Camera blocked. Open the site on HTTPS, allow the camera, and try again. " +
        (err && err.message ? err.message : "");
      return;
    }
    video.srcObject = stream;
    await video.play();
    const fit = () => {
      overlay.width = video.clientWidth || 640;
      overlay.height = video.clientHeight || 480;
      drawGuide();
    };
    video.onloadedmetadata = fit;
    fit();
    clearInterval(timer);
    timer = setInterval(tick, 1000);
  }

  $("snap").addEventListener("click", () => {
    if (!video.videoWidth) return;
    const c = document.createElement("canvas");
    c.width = video.videoWidth;
    c.height = video.videoHeight;
    c.getContext("2d").drawImage(video, 0, 0);
    c.toBlob((b) => {
      blob = b;
      $("review").src = URL.createObjectURL(b);
      $("review-wrap").hidden = false;
      $("measure").disabled = false;
    }, "image/jpeg", 0.92);
  });

  $("download").addEventListener("click", () => {
    if (!blob) return;
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "measulor-capture.jpg";
    a.click();
  });

  async function poll(jobId) {
    const res = await fetch("/api/jobs/" + jobId, { credentials: "same-origin" });
    const body = await res.json();
    if (!res.ok) {
      $("result").textContent = body.message || "Lost the job";
      return;
    }
    const job = body.job;
    if (job.status === "failed") {
      $("result").textContent = job.error || "Measurement failed";
      $("measure").disabled = false;
      return;
    }
    if (job.status === "completed") {
      const rows = Object.entries(job.result.measurements || {})
        .map(([k, m]) => k.replace(/_/g, " ") + ": " + m.value_cm + " cm (" + m.method + ")")
        .join("\n");
      $("result").textContent = "Confidence: " + job.result.confidence + "\n" + rows;
      $("measure").disabled = false;
      return;
    }
    $("result").textContent = "Working: " + (job.stage || job.status);
    setTimeout(() => poll(jobId), 1200);
  }

  $("measure").addEventListener("click", async () => {
    if (!blob) return;
    $("measure").disabled = true;
    $("result").textContent = "Uploading…";
    const form = new FormData();
    form.append("photos", blob, "capture.jpg");
    const res = await fetch("/api/jobs", { method: "POST", body: form, credentials: "same-origin" });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      $("result").textContent = body.message || "Upload failed";
      $("measure").disabled = false;
      return;
    }
    poll(body.job_id);
  });

  $("start").addEventListener("click", start);
  window.addEventListener("pagehide", () => {
    clearInterval(timer);
    if (stream) stream.getTracks().forEach((t) => t.stop());
  });
})();
