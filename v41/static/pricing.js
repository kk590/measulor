const $ = (id) => document.getElementById(id);
let interval = "month";
let tiers = [];
let picked = null;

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
  button.textContent = which === "year" ? "Subscribe yearly" : "Subscribe monthly";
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
  $("checkout").hidden = false;
}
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
