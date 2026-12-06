const $ = (id) => document.getElementById(id);
let interval = "month";
let tiers = [];
let picked = null;

function render() {
  const root = $("tiers");
  root.replaceChildren();
  tiers.forEach((tier) => {
    const card = document.createElement("article");
    card.className = "card" + (tier.highlighted ? " hot" : "");
    const name = document.createElement("div");
    name.className = "name";
    name.textContent = tier.name;
    const price = document.createElement("p");
    price.className = "price";
    price.textContent = tier.prices[interval];
    const unit = document.createElement("span");
    unit.textContent = interval === "year" ? " / year" : " / month";
    price.appendChild(unit);
    const desc = document.createElement("p");
    desc.className = "sub";
    desc.textContent = tier.description;
    const list = document.createElement("ul");
    tier.features.forEach((feature) => {
      const li = document.createElement("li");
      li.textContent = feature;
      list.appendChild(li);
    });
    const button = document.createElement("button");
    button.type = "button";
    button.className = "buy";
    button.textContent = "Subscribe";
    button.addEventListener("click", () => openCheckout(tier));
    card.append(name, price, desc, list, button);
    root.appendChild(card);
  });
}

function openCheckout(tier) {
  picked = tier;
  $("checkout-title").textContent = tier.name;
  $("checkout-price").textContent = tier.prices[interval] + (interval === "year" ? " / year" : " / month");
  $("checkout").hidden = false;
}

function setIntervalMode(next) {
  interval = next;
  $("month").classList.toggle("on", next === "month");
  $("year").classList.toggle("on", next === "year");
  render();
}

$("month").addEventListener("click", () => setIntervalMode("month"));
$("year").addEventListener("click", () => setIntervalMode("year"));
$("close").addEventListener("click", () => { $("checkout").hidden = true; });
$("sheet").addEventListener("submit", (event) => {
  event.preventDefault();
  const email = $("email").value;
  const params = new URLSearchParams({
    mock: "1",
    tier: picked.name,
    interval: interval,
    email: email,
  });
  if (new URLSearchParams(location.search).get("next") === "result") params.set("next", "result");
  window.location.href = "/welcome?" + params.toString();
});

if (new URLSearchParams(location.search).get("next") === "result") {
  const note = document.createElement("p");
  note.className = "sub";
  note.textContent = "Your measurement is ready. Choose a plan to open the cutting sheet.";
  $("tiers").before(note);
}

fetch("/api/mock-pricing")
  .then((res) => res.json())
  .then((body) => {
    tiers = body.tiers || [];
    if (body.country) $("where").textContent = "Mock prices · " + body.country;
    render();
  })
  .catch(() => {
    $("tiers").textContent = "Could not load plans.";
  });
