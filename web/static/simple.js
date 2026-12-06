(() => {
  const $ = (id) => document.getElementById(id);
  const LETTERS = ["الف", "ب", "ج", "د"];
  const DIFF = { easy: "آسان", medium: "متوسط", hard: "سخت" };
  let meta = null;

  function show(el, on) { el.classList.toggle("hidden", !on); }
  function setError(msg) { $("error").textContent = msg || ""; show($("error"), !!msg); }
  function mode() { return document.querySelector('input[name="mode"]:checked').value; }

  function fillChapters() {
    const src = (meta.sources || []).find((s) => s.book_slug === $("source").value);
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
      o.textContent = s.title;
      sel.appendChild(o);
    });
    sel.value = meta.default_book_slug;
    fillChapters();
    $("model-line").textContent = meta.has_api_key
      ? `مدل: ${meta.provider} / ${meta.model || "—"}`
      : "کلید API در .env تنظیم نشده است";
  }

  function renderResult(data) {
    const s = data.summary;
    $("summary").textContent =
      `درخواست: ${s.requested} | پذیرفته: ${s.accepted} | ردشده در بررسی محلی: ${s.dropped} | ` +
      `درخواست به مدل: ${s.llm_calls} | مدل: ${s.provider}/${s.model}` +
      (s.errors && s.errors.length ? ` | هشدار: ${s.errors.join(" ")}` : "");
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
    data.questions.forEach((q) => {
      const li = document.createElement("li");
      const stem = document.createElement("p");
      stem.className = "qstem";
      stem.textContent = q.stem;
      const ul = document.createElement("ul");
      ul.className = "opts";
      q.options.forEach((o, i) => {
        const oi = document.createElement("li");
        oi.textContent = `${LETTERS[i]}) ${o}`;
        if (i === q.correct_index) oi.className = "ok";
        ul.appendChild(oi);
      });
      const ex = document.createElement("div");
      ex.className = "qmeta";
      ex.textContent = `پاسخ: ${LETTERS[q.correct_index]} — ${q.explanation} (${DIFF[q.difficulty] || q.difficulty})`;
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
    $("go").disabled = true;
    $("status").textContent = "در حال ساخت تست… (۱ تا ۲ درخواست به مدل؛ ممکن است تا دو دقیقه طول بکشد)";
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