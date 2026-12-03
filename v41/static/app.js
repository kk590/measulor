const $ = (id) => document.getElementById(id);
const ANGLES = [0, 45, 90, 135, 180, 225, 270, 315];

function laplacianVariance(canvas) {
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  const { width, height } = canvas;
  const img = ctx.getImageData(0, 0, width, height).data;
  const step = 2;
  let sum = 0;
  let sum2 = 0;
  let n = 0;
  const grayAt = (x, y) => {
    const i = (y * width + x) * 4;
    return img[i] * 0.299 + img[i + 1] * 0.587 + img[i + 2] * 0.114;
  };
  for (let y = 1; y < height - 1; y += step) {
    for (let x = 1; x < width - 1; x += step) {
      const v = grayAt(x, y - 1) + grayAt(x - 1, y) + grayAt(x + 1, y) + grayAt(x, y + 1) - 4 * grayAt(x, y);
      sum += v;
      sum2 += v * v;
      n += 1;
    }
  }
  const mean = sum / n;
  return sum2 / n - mean * mean;
}

function seek(video, time) {
  return new Promise((resolve) => {
    const onSeek = () => { video.removeEventListener("seeked", onSeek); resolve(); };
    video.addEventListener("seeked", onSeek);
    video.currentTime = Math.min(Math.max(time, 0), Math.max(video.duration - 0.05, 0));
  });
}

async function grab(video, canvas, time) {
  await seek(video, time);
  const ctx = canvas.getContext("2d");
  ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
  return { score: laplacianVariance(canvas), blob: await new Promise((r) => canvas.toBlob(r, "image/jpeg", 0.82)) };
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
  const scale = 480 / video.videoWidth;
  canvas.width = 480;
  canvas.height = Math.max(1, Math.round(video.videoHeight * scale));
  const duration = video.duration || 10;
  const times = ANGLES.map((deg) => (deg / 360) * duration * 0.9 + 0.2);
  for (let i = 1; i <= 7; i++) times.push(duration * (0.08 + i * 0.03));
  const kept = [];
  for (const time of times) {
    let best = null;
    for (const offset of [0, 0.12, -0.12, 0.25]) {
      const shot = await grab(video, canvas, time + offset);
      if (!best || shot.score > best.score) best = shot;
    }
    if (best && best.score > 100 && best.blob) kept.push(best);
    if (kept.length >= 15) break;
  }
  URL.revokeObjectURL(url);
  if (kept.length < 8) throw new Error("Not enough sharp frames. Hold the phone steady and turn slowly in good light.");
  return kept.slice(0, 15);
}

async function refreshList() {
  const res = await fetch("/measurements");
  const body = await res.json();
  const list = $("list");
  const rows = (body.customers || []).slice(0, 12);
  list.replaceChildren();
  list.className = "";
  if (!rows.length) {
    list.className = "sub";
    list.textContent = "No customers yet";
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
    const data = new FormData($("form"));
    data.delete("video");
    frames.forEach((frame, i) => data.append("frames", frame.blob, "frame-" + i + ".jpg"));
    $("status").textContent = "Making a depth cloud... about 5 seconds.";
    const res = await fetch("/upload", { method: "POST", body: data });
    const body = await res.json();
    if (!res.ok || body.ok === false) {
      const detail = typeof body.detail === "string" ? body.detail : "";
      throw new Error(body.message || detail || "Upload failed");
    }
    showResult(body.customer);
    $("status").textContent = "";
    refreshList();
  } catch (err) {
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
