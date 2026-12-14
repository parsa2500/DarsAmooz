(() => {
  const $ = (id) => document.getElementById(id);
  const BOOLS = ["fallback_enabled", "fallback_on_rate_limit", "fallback_on_bad_json", "patterns_enabled", "history_enabled", "bank_delete_enabled", "finder_agents_enabled"];
  const NUMS = ["model_timeout_seconds", "total_timeout_seconds", "temperature", "top_p", "history_count"];
  let state = null;

  function msg(id, text) { $(id).textContent = text || ""; $(id).classList.toggle("hidden", !text); }

  function render(d) {
    state = d;
    const v = d.values;
    $("primary_model").value = v.primary_model || "";
    $("fallback_models").value = (v.fallback_models || []).join("\n");
    BOOLS.forEach((k) => { $(k).checked = !!v[k]; });
    NUMS.forEach((k) => { $(k).value = v[k]; });
    const sel = $("exam_style");
    sel.innerHTML = "";
    (d.exam_styles || []).forEach((s) => sel.appendChild(new Option(s.label_fa, s.id)));
    sel.value = v.exam_style;
    const box = $("question_types");
    box.innerHTML = "";
    (d.question_types || []).forEach((t) => {
      const lab = document.createElement("label");
      lab.className = "check";
      const cb = document.createElement("input");
      cb.type = "checkbox"; cb.value = t.id; cb.checked = (v.question_types || []).includes(t.id);
      lab.append(cb, document.createTextNode(" " + t.label_fa));
      box.appendChild(lab);
    });
    document.querySelectorAll("[data-env]").forEach((el) => {
      const k = el.dataset.env;
      el.textContent = d.env_names && d.env_names[k] ? "(" + d.env_names[k] + ")" : "";
    });
    document.querySelectorAll("[data-over]").forEach((el) => {
      el.textContent = (d.overridden || []).includes(el.dataset.over) ? "— تغییر داده‌شده در صفحهٔ تنظیمات" : "";
    });
    if (d.provider !== undefined) {
      $("provider-line").textContent = "ارائه‌دهنده: " + d.provider + (d.has_api_key ? " (کلید API در .env هست)" : " — کلید API در .env تنظیم نشده") +
        " · زنجیرهٔ فعلی: " + (d.models_chain || []).join(" ← ");
    } else {
      $("provider-line").textContent = "زنجیرهٔ فعلی: " + (d.models_chain || []).join(" ← ");
    }
    if (d.patterns) {
      const p = d.patterns;
      $("patterns-line").textContent = p.files.length + " فایل · " + p.total_patterns + " الگو · " + p.total_sources + " منبع · " + p.directory;
      const tb = document.querySelector("#patterns-table tbody");
      tb.innerHTML = "";
      p.files.forEach((f) => {
        const tr = document.createElement("tr");
        [f.id, f.title_fa, (f.exam_styles || []).join("، "), f.patterns, f.sources].forEach((x) => {
          const td = document.createElement("td"); td.textContent = String(x); tr.appendChild(td);
        });
        tb.appendChild(tr);
      });
    }
    $("path-line").textContent = "فایل تنظیمات: " + d.settings_path;
  }

  async function load() {
    const r = await fetch("/api/settings");
    if (!r.ok) { msg("error", "خواندن تنظیمات ناموفق بود."); return; }
    render(await r.json());
  }

  function collect() {
    const out = {
      primary_model: $("primary_model").value.trim(),
      fallback_models: $("fallback_models").value.split(/\n|,/).map((s) => s.trim()).filter(Boolean),
      exam_style: $("exam_style").value,
      question_types: [...document.querySelectorAll("#question_types input:checked")].map((c) => c.value),
    };
    BOOLS.forEach((k) => { out[k] = $(k).checked; });
    NUMS.forEach((k) => { out[k] = Number($(k).value); });
    return out;
  }

  async function save(ev) {
    ev.preventDefault();
    msg("error", ""); msg("ok", "");
    const r = await fetch("/api/settings", { method: "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(collect()) });
    const d = await r.json().catch(() => null);
    if (!r.ok) { msg("error", (d && typeof d.detail === "string") ? d.detail : "ذخیره ناموفق بود."); return; }
    const patterns = state && state.patterns;
    render({ ...d, patterns, provider: state && state.provider, has_api_key: state && state.has_api_key });
    msg("ok", "تنظیمات ذخیره شد. از تولید بعدی اعمال می‌شود.");
  }

  async function reset() {
    if (!window.confirm("همهٔ تغییرهای این صفحه پاک شود و مقدارهای .env برگردد؟")) return;
    const r = await fetch("/api/settings/reset", { method: "POST" });
    const d = await r.json();
    render({ ...d, patterns: state && state.patterns, provider: state && state.provider, has_api_key: state && state.has_api_key });
    msg("ok", "به مقدارهای .env برگشت.");
  }

  async function freeModels() {
    msg("error", "");
    const r = await fetch("/api/settings/free-models");
    const d = await r.json().catch(() => null);
    if (!r.ok) { msg("error", (d && d.detail) || "دریافت فهرست ناموفق بود."); return; }
    const box = $("free-box");
    const dl = $("free-models");
    box.innerHTML = ""; dl.innerHTML = "";
    d.models.forEach((m) => {
      dl.appendChild(new Option(m.id, m.id));
      const row = document.createElement("div");
      const b = document.createElement("button");
      b.type = "button"; b.textContent = "+ افزودن";
      b.addEventListener("click", () => {
        const cur = $("fallback_models").value.split(/\n/).map((s) => s.trim()).filter(Boolean);
        if (!cur.includes(m.id)) cur.push(m.id);
        $("fallback_models").value = cur.join("\n");
      });
      row.append(b, document.createTextNode(m.id + (m.json_mode ? "  [JSON]" : "") + "  ctx=" + m.context_length));
      box.appendChild(row);
    });
    box.classList.remove("hidden");
    msg("ok", d.count + " مدل رایگان در OpenRouter پیدا شد.");
  }

  $("settings-form").addEventListener("submit", save);
  $("btn-reset").addEventListener("click", reset);
  $("btn-free").addEventListener("click", freeModels);
  $("btn-default-fb").addEventListener("click", () => {
    if (state) $("fallback_models").value = (state.default_fallback_models || []).join("\n");
  });
  load();
})();
