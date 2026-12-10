const $ = (id) => document.getElementById(id);
const ANGLES = [0, 45, 90, 135, 180, 225, 270, 315];

function isAdminPage() {
  return location.pathname.replace(/\/+$/, "") === "/admin";
}

function subjectSharpness(canvas) {
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const { width, height } = canvas;
  const img = ctx.getImageData(0, 0, width, height).data;
  const x0 = Math.floor(width * 0.2);
  const x1 = Math.ceil(width * 0.8);
  const step = 2;
  let sum = 0;
  let sum2 = 0;
  let n = 0;
  const grayAt = (x, y) => {
    const i = (y * width + x) * 4;
    return img[i] * 0.299 + img[i + 1] * 0.587 + img[i + 2] * 0.114;
  };
  for (let y = 1; y < height - 1; y += step) {
    for (let x = x0; x < x1; x += step) {
      const v = grayAt(x, y - 1) + grayAt(x - 1, y) + grayAt(x + 1, y) + grayAt(x, y + 1) - 4 * grayAt(x, y);
      if (Math.abs(v) < 8) continue;
      sum += v;
      sum2 += v * v;
      n += 1;
    }
  }
  if (n < 30) return 0;
  const mean = sum / n;
  return sum2 / n - mean * mean;
}

function seek(video, time) {
  const target = Math.min(Math.max(time, 0), Math.max((video.duration || 1) - 0.05, 0));
  if (Math.abs((video.currentTime || 0) - target) < 0.04) return Promise.resolve();
  return new Promise((resolve) => {
    const done = () => {
      video.removeEventListener("seeked", done);
      resolve();
    };
    video.addEventListener("seeked", done);
    video.currentTime = target;
  });
}

async function grab(video, canvas, time) {
  await seek(video, time);
  const ctx = canvas.getContext("2d");
  ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
  return { score: subjectSharpness(canvas), blob: await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.82)) };
}

async function keyframes(file) {
  const url = URL.createObjectURL(file);
  const video = document.createElement("video");
  video.src = url;
  video.muted = true;
  video.playsInline = true;
  await new Promise((resolve, reject) => {
    video.onloadedmetadata = resolve;
    video.onerror = () => reject(new Error("Could not read that video"));
  });
  const canvas = document.createElement("canvas");
  const sourceWidth = video.videoWidth || 480;
  const sourceHeight = video.videoHeight || 854;
  const scale = 480 / sourceWidth;
  canvas.width = 480;
  canvas.height = Math.max(1, Math.round(sourceHeight * scale));
  const duration = video.duration || 10;
  const times = ANGLES.map((deg) => (deg / 360) * Math.max(duration - 0.3, 0.2));
  for (let i = 1; i <= 7; i++) times.push(duration * (i / 8));
  const kept = [];
  for (const time of times) {
    let best = null;
    for (const offset of [0, 0.08, -0.08]) {
      const shot = await grab(video, canvas, time + offset);
      if (shot.blob && (!best || shot.score > best.score)) best = shot;
    }
    if (best && best.blob) kept.push(best);
    if (kept.length >= 15) break;
  }
  URL.revokeObjectURL(url);
  if (!kept.length) throw new Error("Could not read frames from that video.");
  return kept.slice(0, 15);
}

async function showScanCount() {
  const pill = $("scan-count");
  if (isAdminPage() || !pill) return;
  try {
    const res = await fetch("/scans");
    const body = await res.json();
    const n = Number(body.scans) || 0;
    $("scan-num").textContent = String(n);
    $("scan-label").textContent = n === 1 ? "scan" : "scans";
    pill.hidden = false;
  } catch (err) {
    pill.hidden = true;
  }
}

async function refreshList() {
  if (isAdminPage()) {
    const list = $("list");
    list.className = "sub";
    list.textContent = "Demo only. The saved customer list is not used on this page.";
    return;
  }
  const id = localStorage.getItem("measulor-shop-id") || "";
  const res = await fetch("/measurements?shop_id=" + encodeURIComponent(id));
  const body = await res.json();
  renderShop(body.shop);
  const list = $("list");
  const rows = (body.customers || []).slice(0, 12);
  list.replaceChildren();
  list.className = "";
  if (body.locked || !rows.length) {
    list.className = "sub";
    list.textContent = body.message || (rows.length ? "" : "No customers yet");
    return;
  }
  rows.forEach((row) => {
    const div = document.createElement("div");
    div.className = "person";
    const title = document.createElement("strong");
    title.textContent = row.name || "Customer";
    const tag = document.createElement("span");
    tag.className = "tag";
    tag.textContent = (row.result && row.result.mode) === "depth" ? "depth" : "fallback";
    title.appendChild(tag);
    const meta = document.createElement("span");
    meta.textContent = [row.cloth_type, row.height_cm ? row.height_cm + " cm" : ""].filter(Boolean).join(" · ");
    div.append(title, meta);
    list.appendChild(div);
  });
}

function renderShop(shop) {
  if (!shop) {
    $("plan-card").hidden = true;
    $("support-card").hidden = true;
    $("seats-card").hidden = true;
    $("onboarding-card").hidden = true;
    return;
  }
  $("plan-card").hidden = false;
  $("plan-title").textContent = shop.plan;
  $("plan-usage").textContent = shop.scan_limit == null
    ? "Unlimited scans on this plan."
    : shop.scans_used + " of " + shop.scan_limit + " scans used this month.";
  $("support-card").hidden = !shop.priority_support;
  $("seats-card").hidden = shop.seat_limit < 3;
  $("onboarding-card").hidden = !shop.onboarding;
  const seats = $("seat-list");
  if (seats) {
    seats.replaceChildren();
    (shop.seats || []).forEach((email) => {
      const row = document.createElement("div");
      row.className = "person";
      row.textContent = email;
      if (email !== shop.email) {
        const button = document.createElement("button");
        button.type = "button";
        button.className = "ghost";
        button.textContent = "Remove";
        button.addEventListener("click", () => changeSeat(email, true));
        row.appendChild(button);
      }
      seats.appendChild(row);
    });
  }
  if (shop.onboarding_request && shop.onboarding_request.phone) {
    $("onboarding-note").textContent = "Call requested for " + shop.onboarding_request.phone + ".";
  }
}

async function postForm(url, fields) {
  const data = new FormData();
  Object.keys(fields).forEach((key) => data.append(key, fields[key]));
  const res = await fetch(url, { method: "POST", body: data });
  const body = await res.json();
  if (!res.ok || body.ok === false) throw new Error(body.message || "Request failed");
  return body;
}

async function changeSeat(email, remove) {
  $("seat-note").textContent = "";
  try {
    const body = await postForm("/api/seats", {
      shop_id: localStorage.getItem("measulor-shop-id") || "",
      email: email,
      remove: remove ? "1" : "",
    });
    renderShop(body.shop);
  } catch (err) {
    $("seat-note").textContent = err.message;
  }
}

$("support-send").addEventListener("click", async () => {
  $("support-note").textContent = "";
  try {
    const body = await postForm("/api/support", {
      shop_id: localStorage.getItem("measulor-shop-id") || "",
      message: $("support-text").value,
    });
    $("support-text").value = "";
    $("support-note").textContent = body.message;
  } catch (err) {
    $("support-note").textContent = err.message;
  }
});

$("seat-add").addEventListener("click", () => {
  if (!$("seat-email").value.trim()) {
    $("seat-note").textContent = "Enter an email.";
    return;
  }
  changeSeat($("seat-email").value.trim(), false);
});

$("onboarding-send").addEventListener("click", async () => {
  $("onboarding-note").textContent = "";
  try {
    const body = await postForm("/api/onboarding", {
      shop_id: localStorage.getItem("measulor-shop-id") || "",
      phone: $("onboarding-phone").value,
    });
    $("onboarding-note").textContent = body.message;
  } catch (err) {
    $("onboarding-note").textContent = err.message;
  }
});

function showResult(customer) {
  const result = customer.result || {};
  const measured = (result.measurements || {});
  const raw = measured.raw || {};
  const final = measured.final || {};
  const keys = ["chest", "waist", "hip", "shoulder", "sleeve", "neck", "pant_length"];
  $("rows").replaceChildren();
  keys.forEach((key) => {
    const tr = document.createElement("tr");
    const labels = { chest: "Chest", waist: "Waist", hip: "Hip", shoulder: "Shoulder", sleeve: "Sleeve", neck: "Neck", pant_length: "Pant length" };
    [labels[key] || key, raw[key] ?? "–", final[key] ?? "–"].forEach((text, i) => {
      const td = document.createElement("td");
      td.textContent = i === 0 ? text : (text === "–" ? text : text + " cm");
      tr.appendChild(td);
    });
    $("rows").appendChild(tr);
  });
  $("note").textContent = result.note || "Fallback Mode - Approximate";
  const canvas = document.getElementById("view");
  const pts = result.preview || [];
  if (canvas && pts.length && window.THREE) {
    canvas.style.display = "block";
    const renderer = new THREE.WebGLRenderer({ canvas, alpha: true });
    renderer.setSize(canvas.clientWidth || 360, 220, false);
    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(45, 360/220, 0.1, 5000);
    const geo = new THREE.BufferGeometry();
    const arr = new Float32Array(pts.length * 3);
    pts.forEach((p, i) => { arr[i*3]=p[0]; arr[i*3+1]=p[1]; arr[i*3+2]=p[2]; });
    geo.setAttribute("position", new THREE.BufferAttribute(arr, 3));
    geo.computeBoundingBox();
    const mid = new THREE.Vector3();
    geo.boundingBox.getCenter(mid);
    const cloud = new THREE.Points(geo, new THREE.PointsMaterial({ color: 0x22d3ee, size: 1.5 }));
    cloud.position.sub(mid);
    scene.add(cloud);
    camera.position.set(0, 0, 280);
    let a = 0;
    (function spin() {
      a += 0.01;
      cloud.rotation.y = a;
      renderer.render(scene, camera);
      requestAnimationFrame(spin);
    })();
  }
  $("result").hidden = false;
}

let recordedFile = null;
let cameraStream = null;

function mimeType() {
  const types = ["video/webm;codecs=vp8", "video/webm", "video/mp4"];
  if (!window.MediaRecorder) return "";
  return types.find((type) => MediaRecorder.isTypeSupported(type)) || "";
}

async function openCamera() {
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
    throw new Error("This phone has no in-page camera. Use the upload button.");
  }
  if (cameraStream) return;
  cameraStream = await navigator.mediaDevices.getUserMedia({
    audio: false,
    video: { facingMode: { ideal: "environment" }, width: { ideal: 1280 }, height: { ideal: 720 } },
  });
  const live = $("live");
  const stage = $("stage");
  live.srcObject = cameraStream;
  stage.hidden = false;
  $("align-text").textContent = "Align head to feet inside the box";
  $("turn-text").textContent = "Stand about 2 metres away";
  await live.play();
}

function stopCamera() {
  if (!cameraStream) return;
  cameraStream.getTracks().forEach((track) => track.stop());
  cameraStream = null;
  const live = $("live");
  live.srcObject = null;
  $("stage").classList.remove("turning");
}

$("open-cam").addEventListener("click", async () => {
  $("error").textContent = "";
  try {
    await openCamera();
    $("rec-label").textContent = "Fit the whole body in the box, then record.";
  } catch (err) {
    $("error").textContent = err.message || "Camera permission was blocked";
  }
});

$("record").addEventListener("click", async () => {
  $("error").textContent = "";
  $("record").disabled = true;
  try {
    await openCamera();
    const mime = mimeType();
    const recorder = new MediaRecorder(cameraStream, mime ? { mimeType: mime } : undefined);
    const chunks = [];
    recorder.ondataavailable = (event) => { if (event.data && event.data.size) chunks.push(event.data); };
    const stopped = new Promise((resolve) => { recorder.onstop = resolve; });
    recorder.start();
    $("stage").classList.add("turning");
    const cues = [
      "Face the camera. Stay inside the box.",
      "Start turning slowly to your left.",
      "Keep turning. Show the side.",
      "Keep turning.",
      "Show the back. Stay inside the box.",
      "Keep turning.",
      "Show the other side.",
      "Keep turning slowly.",
      "Almost back to the front.",
      "Face the camera again.",
    ];
    for (let second = 10; second > 0; second -= 1) {
      const cue = cues[10 - second];
      $("align-text").textContent = "Stay inside the box";
      $("turn-text").textContent = second + "s · " + cue;
      $("rec-label").textContent = cue;
      await new Promise((resolve) => setTimeout(resolve, 1000));
    }
    recorder.stop();
    await stopped;
    const type = recorder.mimeType || mime || "video/webm";
    const ext = type.includes("mp4") ? "mp4" : "webm";
    recordedFile = new File([new Blob(chunks, { type })], "measulor-turn." + ext, { type });
    $("file-title").textContent = "10 second take ready";
    $("rec-label").textContent = "Take saved on this phone. Tap Get measurements.";
    stopCamera();
  } catch (err) {
    $("error").textContent = err.message || "Could not record";
  } finally {
    $("record").disabled = false;
  }
});

$("video").addEventListener("change", () => {
  const file = $("video").files && $("video").files[0];
  recordedFile = file || recordedFile;
  $("file-title").textContent = file ? file.name : "Or upload a video instead";
});

const SAMPLES = [
  { label: "Dress turn", file: "/static/samples/woman-turn.mp4", name: "woman-turn.mp4" },
  { label: "Suit turn", file: "/static/samples/man-turn.mp4", name: "man-turn.mp4" },
  { label: "Street walk", file: "/static/samples/walk.mp4", name: "walk.mp4" },
  { label: "Studio pose", file: "/static/samples/dance.mp4", name: "dance.mp4" },
];
SAMPLES.forEach((sample) => {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = sample.label;
  button.addEventListener("click", async () => {
    $("error").textContent = "";
    $("status").textContent = "Loading " + sample.label + "...";
    try {
      const res = await fetch(sample.file);
      if (!res.ok) throw new Error("Sample clip missing");
      const blob = await res.blob();
      recordedFile = new File([blob], sample.name, { type: blob.type || "video/mp4" });
      $("file-title").textContent = sample.label + " ready";
      $("status").textContent = "Sample loaded. Fill the form, then get measurements.";
    } catch (err) {
      $("error").textContent = err.message || "Could not load the sample";
      $("status").textContent = "";
    }
  });
  $("samples").appendChild(button);
});

function demoCustomer() {
  const cloth = ($("form").elements.cloth_type && $("form").elements.cloth_type.value) || "shirt";
  const sheets = {
    shirt: { chest: [96, 100], waist: [84, 88], hip: [98, 102], shoulder: [44, 46], sleeve: [62, 64], neck: [38, 40], pant_length: [102, 104] },
    blouse: { chest: [86, 88], waist: [72, 74], hip: [94, 96], shoulder: [36, 37], sleeve: [22, 23], neck: [34, 35], pant_length: [98, 100] },
    sherwani: { chest: [100, 106], waist: [90, 96], hip: [104, 108], shoulder: [46, 48], sleeve: [64, 66], neck: [40, 42], pant_length: [104, 106] },
    suit: { chest: [98, 104], waist: [86, 92], hip: [100, 104], shoulder: [45, 47], sleeve: [63, 65], neck: [39, 41], pant_length: [104, 106] },
    pant: { chest: [96, 96], waist: [82, 84], hip: [100, 102], shoulder: [44, 44], sleeve: [62, 62], neck: [38, 38], pant_length: [100, 102] },
  };
  const sheet = sheets[cloth] || sheets.shirt;
  const raw = {};
  const final = {};
  Object.keys(sheet).forEach((key) => {
    raw[key] = sheet[key][0];
    final[key] = sheet[key][1];
  });
  return {
    result: {
      note: "Demo sheet for the client. These sizes are an example, not read from the clip.",
      measurements: { raw: raw, final: final },
      preview: [],
    },
  };
}

$("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("error").textContent = "";
  $("go").disabled = true;
  try {
    const file = recordedFile || ($("video").files && $("video").files[0]);
    if (!file) throw new Error("Record 10 seconds, or upload a video.");
    $("status").textContent = "Picking 15 sharp frames on this phone...";
    const frames = await keyframes(file);
    $("thumbs").replaceChildren();
    frames.forEach((frame) => {
      const img = document.createElement("img");
      img.src = URL.createObjectURL(frame.blob);
      $("thumbs").appendChild(img);
    });
    if (isAdminPage()) {
      $("status").textContent = "Preparing the demo sheet...";
      await new Promise((resolve) => setTimeout(resolve, 700));
      showResult(demoCustomer());
      $("status").textContent = "";
      return;
    }
    const data = new FormData($("form"));
    data.delete("video");
    frames.forEach((frame, i) => data.append("frames", frame.blob, "frame-" + i + ".jpg"));
    data.append("shop_id", localStorage.getItem("measulor-shop-id") || "");
    $("status").textContent = "Making a depth cloud... about 5 seconds.";
    const res = await fetch("/upload", { method: "POST", body: data });
    const body = await res.json();
    if (!res.ok || body.ok === false) {
      const detail = typeof body.detail === "string" ? body.detail : "";
      const message = body.message || detail || "Upload failed";
      if (body.redirect === "/pricing" || message === "Choose a plan before measuring.") {
        localStorage.removeItem("measulor-shop-id");
        sessionStorage.removeItem("measulor-plan");
        window.location.href = "/pricing";
        return;
      }
      throw new Error(message);
    }
    sessionStorage.setItem("measulor-pending", JSON.stringify(body.customer));
    if (sessionStorage.getItem("measulor-plan")) {
      showResult(body.customer);
      $("status").textContent = "";
      refreshList();
      showScanCount();
    } else {
      window.location.href = "/pricing?next=result";
    }
  } catch (err) {
    if (isAdminPage()) {
      showResult(demoCustomer());
      $("status").textContent = "";
      return;
    }
    $("error").textContent = err.message || "Something went wrong";
    $("status").textContent = "";
  } finally {
    $("go").disabled = false;
  }
});

$("again").addEventListener("click", () => {
  $("result").hidden = true;
  $("form").reset();
  $("thumbs").replaceChildren();
});

refreshList();
showScanCount();

if (isAdminPage() && $("owner-card")) {
  $("owner-card").hidden = false;
  $("owner-go").addEventListener("click", async () => {
    $("owner-error").textContent = "";
    try {
      const body = await postForm("/api/admin", {
        email: $("owner-email").value,
        code: $("owner-code").value,
      });
      localStorage.setItem("measulor-shop-id", body.shop.shop_id);
      sessionStorage.setItem("measulor-plan", "Admin");
      location.href = "/admin";
    } catch (err) {
      $("owner-error").textContent = err.message;
    }
  });
}

const pendingRaw = sessionStorage.getItem("measulor-pending");
if (!isAdminPage() && new URLSearchParams(location.search).get("result") === "1" && pendingRaw && sessionStorage.getItem("measulor-plan")) {
  try {
    showResult(JSON.parse(pendingRaw));
    history.replaceState(null, "", location.pathname === "/admin" ? "/admin" : "/");
  } catch (err) {
    $("error").textContent = "The measurement could not be opened. Run it again.";
  }
}
