// Adds a "Show password" box to every form that asks for a password, so a rider can check
// what they typed. The pages work without this file.
(function () {
  "use strict";
  document.querySelectorAll("form").forEach(function (form, n) {
    var fields = form.querySelectorAll("input[type=password]");
    if (!fields.length) return;
    var box = document.createElement("input");
    box.type = "checkbox";
    box.id = "show-password-" + n;
    var label = document.createElement("label");
    label.className = "check show";
    label.htmlFor = box.id;
    var text = document.createElement("span");
    // the label in the page's language: set on <body> by the server (pages.py layout)
    var d = document.body.dataset;
    text.textContent = fields.length > 1 ? (d.showPasswords || "Show passwords") : (d.showPassword || "Show password");
    label.appendChild(box);
    label.appendChild(text);
    var last = fields[fields.length - 1];
    var after = last.nextElementSibling;        // keep a field's hint and error right under it
    while (after && after.tagName === "P") { last = after; after = after.nextElementSibling; }
    last.insertAdjacentElement("afterend", label);
    box.addEventListener("change", function () {
      fields.forEach(function (f) { f.type = box.checked ? "text" : "password"; });
    });
    // never leave a password readable in a field that is being sent or restored by the browser
    form.addEventListener("submit", function () {
      fields.forEach(function (f) { f.type = "password"; });
    });
  });
})();

// Move the route marker and all five chart cursors to the same recorded sample.
document.querySelectorAll(".ride-charts").forEach(function (section) {
  const slider = section.querySelector("[data-times]");
  const times = slider.dataset.times.split(" ");
  const series = Array.from(section.querySelectorAll("[data-values]"), el => [el, el.dataset.values.split(" ")]);
  const plots = Array.from(section.querySelectorAll("svg"), svg => [svg.querySelector("circle"), svg.querySelector("polyline").points]);
  function update() {
    const i = slider.valueAsNumber;
    slider.setAttribute("aria-valuetext", times[i]);
    section.querySelector("output").textContent = times[i];
    for (const [el, values] of series) el.textContent = values[i];
    for (const [dot, points] of plots) {
      dot.setAttribute("cx", points[i].x);
      dot.setAttribute("cy", points[i].y);
    }
  }
  slider.addEventListener("input", update);
  update();
});
