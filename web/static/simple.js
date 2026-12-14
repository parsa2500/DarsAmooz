(() => {
  const $ = (id) => document.getElementById(id);
  const LETTERS_FA = ["الف", "ب", "ج", "د"];
  const LETTERS_EN = ["A", "B", "C", "D"];
  const DIFF = { easy: "آسان", medium: "متوسط", hard: "سخت" };
  let meta = null;

  function show(el, on) { el.classList.toggle("hidden", !on); }
  function setError(msg) { $("error").textContent = msg || ""; show($("error"), !!msg); }
  function mode() { return document.querySelector('input[name="mode"]:checked').value; }

  function selectedSource() {
    return (meta && meta.sources || []).find((s) => s.book_slug === $("source").value) || null;
  }

  function applySourceDefaults() {
    const src = selectedSource();
    if (src && (src.language === "en" || src.language === "fa")) {
      $("language").value = src.language;
    } else {
      $("language").value = "auto";
    }
    const lvl = src && src.level ? String(src.level).toUpperCase() : "";
    $("level").value = ["A1", "A2", "B1", "B2", "C1", "C2"].includes(lvl) ? lvl : "";
  }

  function fillChapters() {
    const src = selectedSource();
    const sel = $("chapter");
    sel.innerHTML = "";
    const all = document.createElement("option");
    all.value = "0";
    all.textContent = "کل سند";
    if (src && (src.chapters || []).length !== 1) sel.appendChild(all);
    (src ? src.chapters : []).forEach((c) => {
      const o = document.createElement("option");
      o.value = String(c.number);
      o.textContent = `${c.number}. ${c.title}`;
      sel.appendChild(o);
    });
    if (src && src.chapters.length) sel.value = String(src.chapters[0].number);
    applySourceDefaults();
  }

  async function loadMeta() {
    try {
      const r = await fetch("/api/meta");
      meta = await r.json();
    } catch (e) {
      setError("اتصال به سرور برقرار نیست.");
      return;
    }
    const sel = $("source");
    sel.innerHTML = "";
    (meta.sources || []).forEach((s) => {
      const o = document.createElement("option");
      o.value = s.book_slug;
      const bits = [s.title];
      if (s.level) bits.push(s.level);
      o.textContent = bits.join(" — ");
      sel.appendChild(o);
    });
    sel.value = meta.default_book_slug;
    fillChapters();
    const app = meta.app_settings || {};
    const chain = app.models_chain || [];
    $("model-line").textContent = meta.has_api_key
      ? `مدل: ${meta.provider} / ${chain[0] || meta.model || "—"}` +
        (chain.length > 1 ? ` (+${chain.length - 1} جایگزین، مهلت هر مدل ${app.model_timeout_seconds} ثانیه)` : "")
      : "کلید API در .env تنظیم نشده است";
    if (app.history_enabled === false) $("use_history").checked = false;
  }

  function renderResult(data) {
    const s = data.summary;
    const lang = s.language || "fa";
    const letters = lang === "en" ? LETTERS_EN : LETTERS_FA;
    $("summary").textContent =
      `درخواست: ${s.requested} | پذیرفته: ${s.accepted} | ردشده در بررسی محلی: ${s.dropped} | ` +
      `درخواست به مدل: ${s.llm_calls} | مدلی که جواب داد: ${s.provider}/${s.model_used || s.model}` +
      (s.exam_style ? ` | سبک: ${s.exam_style}` : "") +
      (s.history_used ? ` | سؤال قبلی در پرامپت: ${s.history_used}` : "") +
      (s.patterns_used && s.patterns_used.length ? ` | الگوها: ${[...new Set(s.patterns_used)].length}` : "") +
      (s.language ? ` | زبان: ${s.language}` : "") +
      (s.level ? ` | سطح: ${s.level}` : "") +
      (s.errors && s.errors.length ? ` | هشدار: ${s.errors.join(" ")}` : "");
    const fb = $("fallback");
    const fbm = s.fallback_messages || [];
    fb.textContent = fbm.length ? "⚠ مدل جایگزین استفاده شد: " + fbm.join(" ") : "";
    show(fb, fbm.length > 0);
    const dl = $("downloads");
    dl.innerHTML = "";
    [["json", "JSON"], ["csv", "CSV"], ["md", "Markdown"]].forEach(([k, label]) => {
      const a = document.createElement("a");
      a.href = data.downloads[k];
      a.textContent = `دانلود ${label}`;
      dl.appendChild(a);
    });
    const list = $("qlist");
    list.innerHTML = "";
    list.classList.toggle("ltr", lang === "en");
    data.questions.forEach((q) => {
      const li = document.createElement("li");
      const stem = document.createElement("p");
      stem.className = "qstem";
      stem.textContent = q.stem;
      const ul = document.createElement("ul");
      ul.className = "opts";
      q.options.forEach((o, i) => {
        const oi = document.createElement("li");
        const letter = q.correct_letter && i === q.correct_index ? q.correct_letter : letters[i];
        oi.textContent = `${letters[i]}) ${o}`;
        if (i === q.correct_index) oi.className = "ok";
        ul.appendChild(oi);
      });
      const ex = document.createElement("div");
      ex.className = "qmeta";
      const mark = q.correct_letter || letters[q.correct_index];
      const pat = (q.tags || []).find((t) => t.startsWith("exam_pattern:"));
      ex.textContent = `پاسخ: ${mark} — ${q.explanation} (${DIFF[q.difficulty] || q.difficulty})` + (pat ? ` · الگو: ${pat.split(":")[1]}` : "");
      const quote = document.createElement("div");
      quote.className = "quote";
      quote.textContent = `نقل از متن: «${q.source_quote}»`;
      li.append(stem, ul, ex, quote);
      list.appendChild(li);
    });
    show($("results"), true);
  }

  async function submit(ev) {
    ev.preventDefault();
    setError("");
    show($("results"), false);
    const fd = new FormData();
    const m = mode();
    if (m === "existing") {
      fd.append("book_slug", $("source").value);
      fd.append("chapter", $("chapter").value || "0");
    } else if (m === "upload") {
      const f = $("file").files[0];
      if (!f) return setError("اول یک فایل انتخاب کنید.");
      fd.append("file", f);
    } else {
      if (!$("text").value.trim()) return setError("متنی وارد نشده است.");
      fd.append("text", $("text").value);
    }
    fd.append("count", $("count").value || "5");
    fd.append("difficulty", $("difficulty").value);
    fd.append("language", $("language").value || "auto");
    if ($("level").value) fd.append("level", $("level").value);
    if ($("exam_style").value) fd.append("exam_style", $("exam_style").value);
    fd.append("use_history", $("use_history").checked ? "true" : "false");
    show($("fallback"), false);
    $("go").disabled = true;
    $("status").textContent = "در حال ساخت تست… (۱ تا ۲ درخواست؛ اگر مدل اصلی دیر جواب دهد، مدل جایگزین امتحان می‌شود)";
    show($("status"), true);
    try {
      const r = await fetch("/api/simple/generate", { method: "POST", body: fd });
      let data = null;
      try { data = await r.json(); } catch (e) { /* not JSON */ }
      if (!r.ok) {
        const d = data && data.detail;
        const msg = typeof d === "string" ? d : Array.isArray(d) ? "ورودی نامعتبر است." : `خطای سرور (HTTP ${r.status})`;
        setError(msg);
        return;
      }
      renderResult(data);
    } catch (e) {
      setError("اتصال به سرور قطع شد. مطمئن شوید برنامه در حال اجراست.");
    } finally {
      $("go").disabled = false;
      show($("status"), false);
    }
  }

  document.querySelectorAll('input[name="mode"]').forEach((r) =>
    r.addEventListener("change", () => {
      ["existing", "upload", "text"].forEach((k) => show($("mode-" + k), mode() === k));
    })
  );
  $("source").addEventListener("change", fillChapters);
  $("simple-form").addEventListener("submit", submit);
  loadMeta();
})();
