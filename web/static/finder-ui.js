// ایجنت‌های یابنده: اگر خاموش باشند، کنترل‌های جستجو/الگو در رابط پیشرفته غیرفعال و یک یادداشت نمایش داده می‌شود.
(async () => {
  try {
    const r = await fetch("/api/meta");
    const meta = await r.json();
    if (meta.finder_agents_enabled) return;
    const note = meta.finder_notice || "ایجنت‌های یابنده فعلاً خاموش‌اند.";
    const panel = document.getElementById("handout-panel");
    if (panel) {
      const box = document.createElement("p");
      box.className = "hint";
      box.id = "finder-off-note";
      box.setAttribute("role", "status");
      box.style.cssText = "padding:10px 14px;background:#fff7e6;border:1px solid #f0c36d;border-radius:4px;";
      box.textContent = "خاموش: " + note;
      panel.insertBefore(box, panel.children[1] || null);
      panel.querySelectorAll("button, select, input, textarea").forEach((e) => { e.disabled = true; });
      panel.querySelectorAll(".step, .lede").forEach((e) => { e.style.display = "none"; });
    }
    for (const id of ["use-pattern-pack", "style-mine"]) {
      const c = document.getElementById(id);
      if (c) {
        c.checked = false;
        c.disabled = true;
        const label = c.closest("label");
        if (label) { label.style.display = "none"; }
      }
    }
    const hint = document.getElementById("style-mine-hint");
    if (hint) hint.style.display = "none";
    const packRow = document.getElementById("use-pattern-pack");
    if (packRow && packRow.closest(".check-row")) {
      const n = document.createElement("p");
      n.className = "hint";
      n.textContent = "جستجوی وب و الگوهای وب خاموش است؛ تولید فقط از متن سند انجام می‌شود.";
      packRow.closest(".check-row").appendChild(n);
    }
  } catch (e) { /* نمایش یادداشت اختیاری است */ }
})();
