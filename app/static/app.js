// Magnifying glass: follows drag, touch and arrow keys.
document.querySelectorAll("[data-lens]").forEach((lens) => {
  let x = Number(lens.dataset.x), y = Number(lens.dataset.y), dragging = false;
  lens.style.setProperty("--z", lens.dataset.zoom);
  const clamp = (v) => Math.min(0.95, Math.max(0.05, v));
  const draw = () => {
    lens.style.setProperty("--x", `${x * 100}%`);
    lens.style.setProperty("--y", `${y * 100}%`);
  };
  const follow = (event) => {
    const box = lens.getBoundingClientRect();
    x = clamp((event.clientX - box.left) / box.width);
    y = clamp((event.clientY - box.top) / box.height);
    draw();
  };
  lens.addEventListener("pointerdown", (e) => { dragging = true; lens.setPointerCapture(e.pointerId); follow(e); });
  lens.addEventListener("pointermove", (e) => { if (dragging || e.pointerType === "mouse") follow(e); });
  lens.addEventListener("pointerup", () => { dragging = false; });
  lens.addEventListener("pointercancel", () => { dragging = false; });
  lens.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [-0.05, 0], ArrowRight: [0.05, 0], ArrowUp: [0, -0.05], ArrowDown: [0, 0.05] }[e.key];
    if (!step) return;
    e.preventDefault();
    x = clamp(x + step[0]);
    y = clamp(y + step[1]);
    draw();
  });
  draw();
});

// Switch between the lens, the encrypted view and the decrypted view.
document.querySelectorAll("[data-views] button").forEach((button) => {
  button.addEventListener("click", () => {
    document.querySelector(".scan").dataset.show = button.dataset.view;
    button.parentElement.querySelectorAll("button").forEach((b) => b.setAttribute("aria-pressed", b === button));
  });
});

// Show the chosen file name, including files dropped onto the box.
document.querySelectorAll("[data-drop]").forEach((drop) => {
  const input = drop.querySelector("input[type=file]");
  const label = drop.querySelector("[data-filename]");
  input.addEventListener("change", () => { label.textContent = input.files[0]?.name || "Choose or drop a scan"; });
  ["dragenter", "dragover"].forEach((n) => drop.addEventListener(n, () => drop.classList.add("over-it")));
  ["dragleave", "drop"].forEach((n) => drop.addEventListener(n, () => drop.classList.remove("over-it")));
});

document.querySelectorAll("form[data-confirm]").forEach((form) => {
  form.addEventListener("submit", (e) => { if (!confirm(form.dataset.confirm)) e.preventDefault(); });
});

document.querySelectorAll("form[data-busy]").forEach((form) => {
  form.addEventListener("submit", () => {
    const button = form.querySelector("button");
    button.disabled = true;
    button.textContent = form.dataset.busy;
  });
});
