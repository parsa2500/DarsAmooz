const $ = (id) => document.getElementById(id);
const FA_LETTERS = ["الف", "ب", "ج", "د"];
const EN_LETTERS = ["A", "B", "C", "D"];
const DIFF_FA = { easy: "آسان", medium: "متوسط", hard: "سخت" };
const REVIEW_FA = { pending: "در انتظار", approved: "تأیید", rejected: "رد", needs_review: "نیاز به بازبینی" };
let facets = { books: [], chapters: [] };
let deleteEnabled = false;

function filters() {
  const p = new URLSearchParams();
  if ($("f-book").value) p.set("book", $("f-book").value);
  if ($("f-chapter").value) p.set("chapter", $("f-chapter").value);
  if ($("f-from").value) p.set("date_from", $("f-from").value);
  if ($("f-to").value) p.set("date_to", $("f-to").value);
  if ($("f-run").value) p.set("run_id", $("f-run").value);
  return p;
}

function el(tag, cls, text) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text !== undefined && text !== null) e.textContent = String(text);
  return e;
}

function fillBooks() {
  const sel = $("f-book");
  const cur = sel.value;
  sel.innerHTML = "";
  sel.appendChild(new Option("همهٔ کتاب‌ها", ""));
  for (const b of facets.books) sel.appendChild(new Option((b.book_title || b.book_slug) + " (" + b.count + ")", b.book_slug));
  sel.value = cur;
}

function fillChapters() {
  const sel = $("f-chapter");
  const cur = sel.value;
  const book = $("f-book").value;
  sel.innerHTML = "";
  sel.appendChild(new Option("همهٔ فصل‌ها", ""));
  const seen = new Set();
  for (const c of facets.chapters) {
    if (book && c.book_slug !== book) continue;
    if (c.chapter === null || seen.has(c.chapter)) continue;
    seen.add(c.chapter);
    sel.appendChild(new Option("فصل " + c.chapter, String(c.chapter)));
  }
  if ([...sel.options].some((o) => o.value === cur)) sel.value = cur;
}

function renderItem(it) {
  const li = el("li");
  const en = it.language === "en";
  if (en) li.dir = "ltr";
  const head = el("div", "qhead");
  head.appendChild(el("p", "qstem", it.stem));
  const del = el("button", "btn-small btn-danger", "حذف");
  del.type = "button";
  del.addEventListener("click", async () => {
    if (!window.confirm("این سؤال از بانک حذف شود؟ این کار برگشت‌پذیر نیست.")) return;
    const r = await fetch("/api/bank/" + it.bank_id + "?confirm=true", { method: "DELETE" });
    if (!r.ok) { showError("حذف ناموفق بود."); return; }
    load();
  });
  if (deleteEnabled) head.appendChild(del);
  li.appendChild(head);
  const letters = en ? EN_LETTERS : FA_LETTERS;
  const ol = el("ul", "opts");
  (it.options || []).forEach((o, i) => {
    const x = el("li", i === it.correct_index ? "ok" : "", letters[i] + ") " + o);
    ol.appendChild(x);
  });
  li.appendChild(ol);
  if (it.explanation) li.appendChild(el("p", "qmeta", (en ? "Explanation: " : "توضیح: ") + it.explanation));
  const meta = el("p", "qmeta");
  const bits = [
    it.book_title || it.book_slug,
    "فصل " + it.chapter,
    it.level ? "سطح " + it.level : null,
    DIFF_FA[it.difficulty] || it.difficulty,
    "بازبینی: " + (REVIEW_FA[it.review_status] || it.review_status || "—"),
    it.model,
    ((it.tags || []).find((t) => t.startsWith("exam_pattern:")) || "").replace("exam_pattern:", "الگو: ") || null,
    (it.created_at || "").replace("T", " ").slice(0, 16),
  ].filter(Boolean);
  meta.textContent = bits.join(" · ");
  li.appendChild(meta);
  if (it.source_quote) li.appendChild(el("p", "quote", (en ? "Source: " : "نقل از متن: ") + it.source_quote));
  return li;
}

function showError(msg) {
  $("error").textContent = msg;
  $("error").classList.remove("hidden");
}

async function loadRuns() {
  const book = $("f-book").value;
  const r = await fetch("/api/bank/runs" + (book ? "?book=" + encodeURIComponent(book) : ""));
  if (!r.ok) return;
  const d = await r.json();
  const sel = $("f-run");
  const cur = sel.value;
  sel.innerHTML = "";
  sel.appendChild(new Option("همهٔ اجراها", ""));
  for (const run of d.runs) {
    const label = (run.created_at || "").replace("T", " ").slice(0, 16) + " · " + (run.book_title || run.book_slug) +
      (run.chapter ? " · فصل " + run.chapter : "") + " · " + run.count + " سؤال" + (run.model ? " · " + run.model : "");
    sel.appendChild(new Option(label, run.run_id));
  }
  if ([...sel.options].some((o) => o.value === cur)) sel.value = cur;
}

async function load() {
  $("error").classList.add("hidden");
  const p = filters();
  const r = await fetch("/api/bank?" + p.toString());
  if (!r.ok) { showError("خواندن بانک ناموفق بود."); return; }
  const d = await r.json();
  facets = d.facets || facets;
  deleteEnabled = !!d.delete_enabled;
  fillBooks();
  fillChapters();
  $("count-line").innerHTML = "";
  $("count-line").appendChild(el("span", "count", d.count + " سؤال"));
  $("count-line").appendChild(document.createTextNode(" با این فیلتر · کل بانک: " + d.total + " سؤال"));
  for (const ext of ["json", "csv", "md"]) $("dl-" + ext).href = d.downloads[ext];
  $("bank-path").textContent = "محل بانک: " + d.bank_path;
  const list = $("qlist");
  list.innerHTML = "";
  if (!d.items.length) list.appendChild(el("li", "hint", "سؤالی با این فیلتر پیدا نشد."));
  for (const it of d.items) list.appendChild(renderItem(it));
}

$("btn-filter").addEventListener("click", load);
$("f-book").addEventListener("change", () => { fillChapters(); $("f-run").value = ""; loadRuns().then(load); });
$("f-run").addEventListener("change", load);
$("btn-reset").addEventListener("click", () => {
  $("f-book").value = ""; $("f-chapter").value = ""; $("f-from").value = ""; $("f-to").value = ""; $("f-run").value = "";
  load();
});
loadRuns().then(load);
