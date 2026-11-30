const themeRoot = document.documentElement;
let selectedTheme = matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
try {
  const savedTheme = localStorage.getItem("seldon-theme");
  if (savedTheme === "light" || savedTheme === "dark") selectedTheme = savedTheme;
} catch {}
themeRoot.dataset.theme = selectedTheme;

document.addEventListener("DOMContentLoaded", () => {
  const button = document.getElementById("theme");
  function updateButton() {
    button.textContent = selectedTheme === "dark" ? "Light" : "Dark";
    button.setAttribute("aria-label", "Switch to " + button.textContent.toLowerCase() + " theme");
  }
  updateButton();
  button.addEventListener("click", () => {
    selectedTheme = selectedTheme === "dark" ? "light" : "dark";
    themeRoot.dataset.theme = selectedTheme;
    try { localStorage.setItem("seldon-theme", selectedTheme); } catch {}
    updateButton();
  });
  const header = document.querySelector("body > header");
  const now = document.getElementById("nowText");
  if (!header || !now) return;
  const pin = document.createElement("div");
  pin.className = "pinned-status";
  pin.hidden = true;
  const status = pin.appendChild(document.createElement("span"));
  const show = pin.appendChild(document.createElement("button"));
  show.textContent = "Show top bar";
  document.body.append(pin);
  const sync = () => { status.textContent = now.textContent; };
  new MutationObserver(sync).observe(now, {childList: true, subtree: true});
  sync();
  function setHidden(hidden) {
    document.body.classList.toggle("header-away", hidden);
    pin.hidden = !hidden;
    themeRoot.style.setProperty("--header-offset", (hidden ? pin : header).offsetHeight + "px");
  }
  show.onclick = () => { setHidden(false); button.focus({preventScroll: true}); };
  header.addEventListener("focusin", () => setHidden(false));
  let last = scrollY;
  addEventListener("scroll", () => {
    const y = scrollY, delta = y - last;
    if (y < header.offsetHeight || delta < -4) setHidden(false);
    else if (delta > 4 && !header.contains(document.activeElement)) setHidden(true);
    last = y;
  }, {passive: true});
  setHidden(false);
});
