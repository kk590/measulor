const $ = (id) => document.getElementById(id);
let interval = "month";
let tiers = [];
let picked = null;
let currentPay = null;
let pollTimer = null;

function showLoader(title, sub) {
  $("loader").hidden = false;
  if (title) $("loader-title").textContent = title;
  if (sub) $("loader-sub").textContent = sub;
  $("pay-error").textContent = "";
  const btn = $("pay-check");
  if (btn) { btn.disabled = true; btn.textContent = "Checking…"; }
}

function hideLoader() {
  $("loader").hidden = true;
  const btn = $("pay-check");
  if (btn) { btn.disabled = false; btn.textContent = "I have paid — check status"; }
}

function showPendingLoader() {
  showLoader(
    "Still waiting for confirmation",
    "Payment is pending. Pay with UPI or hand over cash, then wait while admin marks it paid. This screen keeps checking."
  );
}

function priceLine(amount, unit, alt) {
  const price = document.createElement("p");
  price.className = alt ? "price alt" : "price";
  price.append(document.createTextNode(amount));
  const suffix = document.createElement("span");
  suffix.textContent = unit;
  price.appendChild(suffix);
  return price;
}

function subscribeButton(tier, which) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = which === "year" ? "buy alt" : "buy";
  button.textContent = which === "year" ? "Pay yearly" : "Pay monthly";
  button.addEventListener("click", () => openCheckout(tier, which));
  return button;
}

function render() {
  const root = $("tiers");
  root.replaceChildren();
  tiers.forEach((tier) => {
    const card = document.createElement("article");
    card.className = "card" + (tier.highlighted ? " hot" : "");
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = tier.name;
    const desc = document.createElement("p");
    desc.className = "sub";
    desc.textContent = tier.description;
    const list = document.createElement("ul");
    tier.features.forEach((feature) => {
      const li = document.createElement("li");
      li.textContent = feature;
      list.appendChild(li);
    });
    card.append(
      name,
      priceLine(tier.prices.month, " / month", false),
      priceLine(tier.prices.year, " / year", true),
      desc,
      list,
      subscribeButton(tier, "month"),
      subscribeButton(tier, "year"),
    );
    root.appendChild(card);
  });
}

function openCheckout(tier, which) {
  picked = tier;
  interval = which;
  $("checkout-title").textContent = tier.name;
  $("checkout-price").textContent = tier.prices[which] + (which === "year" ? " / year" : " / month");
  $("form-error").textContent = "";
  $("checkout").hidden = false;
}

$("close").addEventListener("click", () => { $("checkout").hidden = true; });
$("pay-close").addEventListener("click", () => {
  $("pay").hidden = true;
  hideLoader();
  if (pollTimer) clearInterval(pollTimer);
});

$("sheet").addEventListener("submit", async (event) => {
  event.preventDefault();
  $("form-error").textContent = "";
  const name = $("name").value.trim();
  const phone = $("phone").value.trim().replace(/\D/g, "");
  if (!phone || phone.length < 8) {
    $("form-error").textContent = "Enter a valid mobile number.";
    return;
  }
  if (!picked) return;
  try {
    const data = new FormData();
    data.append("email", phone + "@phone.measulor");
    data.append("name", name);
    data.append("phone", phone);
    data.append("tier", picked.name);
    data.append("interval", interval);
    const methodEl = document.querySelector('input[name="method"]:checked');
    data.append("method", methodEl ? methodEl.value : "upi");
    const res = await fetch("/api/payments/create", { method: "POST", body: data });
    const body = await res.json();
    if (!res.ok || body.ok === false) throw new Error(body.message || "Could not start payment");
    currentPay = body.payment;
    $("checkout").hidden = true;
    showPay(body);
    startPoll(body.payment.txn_id);
  } catch (err) {
    $("form-error").textContent = err.message || "Something went wrong";
  }
});

function showPay(body) {
  const pay = body.payment;
  const method = (pay.method || body.method || "upi").toLowerCase();
  const who = pay.phone || (pay.email || "").replace(/@phone\.measulor$/, "") || pay.email;
  $("pay-meta").textContent = pay.tier + " · " + pay.interval + " · " + who + " · " + method.toUpperCase();
  $("wait-ref").textContent = "TxnId " + pay.txn_id;
  $("pay-error").textContent = "";
  hideLoader();
  if (method === "cash") {
    $("pay-title").textContent = "Pay ₹" + pay.amount + " in cash";
    $("upi-box").hidden = true;
    $("cash-box").hidden = false;
    $("cash-note").textContent = "Reference: " + pay.upi_note + " · show this TxnId when you hand over cash.";
    $("waiting").innerHTML = "Cash pending. After the shop receives cash, they mark it paid in admin.<br><span id=\"wait-ref\">TxnId " + pay.txn_id + "</span>";
  } else {
    $("pay-title").textContent = "Pay ₹" + pay.amount + " via UPI";
    $("upi-box").hidden = false;
    $("cash-box").hidden = true;
    $("upi-string").textContent = body.qr_data || pay.upi_url;
    $("upi-note").textContent = "Note on payment: " + pay.upi_note;
    $("upi-open").href = pay.upi_url || "#";
    $("qr").src = "https://api.qrserver.com/v1/create-qr-code/?size=180x180&data=" + encodeURIComponent(pay.upi_url || body.qr_data || "");
    $("waiting").innerHTML = "Payment pending. After you pay, wait here — confirmation is manual.<br><span id=\"wait-ref\">TxnId " + pay.txn_id + "</span>";
  }
  $("pay").hidden = false;
}

async function checkStatus(txnId) {
  const res = await fetch("/api/payments/status?txn_id=" + encodeURIComponent(txnId));
  const body = await res.json();
  if (!res.ok || body.ok === false) throw new Error(body.message || "Status check failed");
  return body.payment;
}

async function activateAndGo(pay) {
  const data = new FormData();
  data.append("email", pay.email);
  data.append("tier", pay.tier);
  data.append("interval", pay.interval);
  data.append("txn_id", pay.txn_id);
  data.append("phone", pay.phone || "");
  data.append("name", pay.name || "");
  if (new URLSearchParams(location.search).get("next") === "result") data.append("count_pending", "1");
  const res = await fetch("/api/subscribe", { method: "POST", body: data });
  const body = await res.json();
  if (!res.ok || body.ok === false) throw new Error(body.message || "Could not activate plan");
  if (body.shop && body.shop.shop_id) localStorage.setItem("measulor-shop-id", body.shop.shop_id);
  sessionStorage.setItem("measulor-plan", pay.tier);
  const next = new URLSearchParams(location.search).get("next");
  window.location.href = next === "result" ? "/?result=1" : "/welcome?tier=" + encodeURIComponent(pay.tier);
}

$("pay-check").addEventListener("click", async () => {
  if (!currentPay) return;
  $("pay-error").textContent = "";
  showLoader("Checking payment…", "Looking up UPI or cash confirmation for this TxnId.");
  try {
    const pay = await checkStatus(currentPay.txn_id);
    currentPay = pay;
    if (String(pay.status).toUpperCase() === "PAID") {
      if (pollTimer) clearInterval(pollTimer);
      showLoader("Payment confirmed", "Activating your plan…");
      await activateAndGo(pay);
    } else {
      showPendingLoader();
      startPoll(currentPay.txn_id);
    }
  } catch (err) {
    hideLoader();
    $("pay-error").textContent = err.message;
  }
});

function startPoll(txnId) {
  if (pollTimer) clearInterval(pollTimer);
  pollTimer = setInterval(async () => {
    try {
      const pay = await checkStatus(txnId);
      currentPay = pay;
      if (String(pay.status).toUpperCase() === "PAID") {
        clearInterval(pollTimer);
        showLoader("Payment confirmed", "Activating your plan…");
        await activateAndGo(pay);
      } else if ($("loader") && !$("loader").hidden) {
        showPendingLoader();
      }
    } catch (_) {}
  }, 4000);
}

if (new URLSearchParams(location.search).get("next") === "result") {
  const note = document.createElement("p");
  note.className = "sub";
  note.textContent = "Your measurement is ready. Choose a plan and pay with UPI or cash to open the cutting sheet.";
  $("tiers").before(note);
}

fetch("/api/mock-pricing")
  .then((res) => res.json())
  .then((body) => {
    tiers = body.tiers || [];
    if (body.country) $("where").textContent = "UPI + cash · " + body.country;
    render();
  })
  .catch(() => {
    $("tiers").textContent = "Could not load plans.";
  });
