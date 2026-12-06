from pathlib import Path

from darsamooz.config import Settings
from darsamooz.ingest import (
    clean_bidi,
    export_prefix_for,
    ingest_document_pdf,
    make_document_slug,
    read_book_meta,
    split_chapters,
    split_chapters_generic,
)


def test_clean_bidi_removes_marks():
    s = "فصل\u200f ۱"
    assert "\u200f" not in clean_bidi(s)


def test_split_chapters_from_synthetic():
    # Simulate post-TOC chapter markers
    parts = ["TOC فصل : 1آغاز " * 100]
    for n in range(1, 6):
        parts.append(f"\fفصل {n}\nمحتوای فصل {n} " + ("متن " * 200))
    text = "".join(parts)
    chs = split_chapters(text)
    assert len(chs) == 5
    assert all(len(c.text) > 50 for c in chs)


def test_split_chapters_generic_fallback_single():
    text = "این یک سند آزمایشی بدون نشانه فصل است. " * 40
    chs = split_chapters_generic(text, fallback_title="جزوه من")
    assert len(chs) == 1
    assert chs[0].number == 1
    assert chs[0].title == "جزوه من"
    assert "سند آزمایشی" in chs[0].text


def test_split_chapters_generic_with_markers():
    parts = ["مقدمه کوتاه\n"]
    for n in range(1, 4):
        parts.append(f"\fفصل {n}: عنوان {n}\nمتن فصل {n} " + ("پاراگراف " * 80))
    text = "".join(parts)
    chs = split_chapters_generic(text, fallback_title="X")
    assert len(chs) == 3
    assert chs[0].title.startswith("عنوان")
    assert all(len(c.text) > 40 for c in chs)


def test_make_document_slug_stable():
    a = make_document_slug("My Book (v2).pdf")
    b = make_document_slug("My Book (v2).pdf")
    assert a == b
    assert a.startswith("doc-")
    assert " " not in a


def test_export_prefix_for_uploaded():
    assert export_prefix_for("physics10-riazi-110209", 2) == "phys10-ch2"
    assert export_prefix_for("doc-notes-abcd1234", 1) == "doc-notes-abcd1234-ch1"


def test_ingest_document_pdf_with_mocked_extract(tmp_path, monkeypatch):
    settings = Settings(
        data_dir=tmp_path / "data",
        textbooks_dir=tmp_path / "data" / "textbooks",
        uploads_dir=tmp_path / "data" / "uploads",
        extracted_dir=tmp_path / "data" / "extracted",
        exports_dir=tmp_path / "data" / "exports",
        manifests_dir=tmp_path / "data" / "manifests",
    )
    settings.extracted_dir.mkdir(parents=True)

    pdf = tmp_path / "sample.pdf"
    pdf.write_bytes(b"%PDF-1.4 fake")

    body = "فصل ۱: اندازه‌گیری\n" + ("متن علمی " * 120) + "\nفصل ۲: نیرو\n" + ("متن علمی " * 120)

    def fake_extract(path, out_txt=None):
        if out_txt:
            Path(out_txt).parent.mkdir(parents=True, exist_ok=True)
            Path(out_txt).write_text(body, encoding="utf-8")
        return body

    monkeypatch.setattr("darsamooz.ingest.extract_pdf_text", fake_extract)

    chapters, counts = ingest_document_pdf(
        pdf,
        "doc-sample-test1234",
        title="نمونه",
        settings=settings,
    )
    assert len(chapters) == 2
    assert counts[1] >= 1
    meta = read_book_meta("doc-sample-test1234", settings)
    assert meta is not None
    assert meta["kind"] == "uploaded"
    assert len(meta["chapters"]) == 2
    assert (settings.extracted_dir / "doc-sample-test1234-ch1.txt").is_file()


def _evolve_like_text() -> str:
    toc = "Contents\nUnit 1 Family\nUnit 2 Work\nUnit 3 Food\n"
    u1 = "Unit 1 Family\nAnna lives in a small town with her parents. " + ("She gets up early every day. " * 40)
    u2 = "Unit 2 Work\nTom works in an office in the city. " + ("He starts work at nine. " * 40)
    u3 = "Unit 3 Food\nI like pizza but I don't like spicy food. " + ("We cook dinner at home. " * 40)
    return toc + "\f" + u1 + "\f" + u2 + "\f" + u3


def test_split_units_skips_toc_and_keeps_bodies():
    from darsamooz.ingest import split_units

    chs = split_units(_evolve_like_text(), fallback_title="Evolve 2")
    assert [c.number for c in chs] == [1, 2, 3]
    assert "Family" in chs[0].title
    assert "Work" in chs[1].title
    assert "Food" in chs[2].title
    assert "Anna lives in a small town" in chs[0].text
    assert "Tom works in an office" in chs[1].text
    assert "Tom works in an office" not in chs[0].text
    assert "I like pizza" in chs[2].text
    assert all(len(c.text) > 80 for c in chs)


def test_split_document_english_uses_units():
    from darsamooz.ingest import split_document

    chs = split_document(_evolve_like_text(), fallback_title="Evolve 2", language="en")
    assert len(chs) == 3
    assert chs[0].number == 1


def test_add_book_writes_language_and_level(tmp_path, monkeypatch):
    from darsamooz.config import Settings
    from darsamooz.ingest import PHYSICS10_SLUG, add_book, read_book_meta

    settings = Settings(
        data_dir=tmp_path / "data",
        textbooks_dir=tmp_path / "data" / "textbooks",
        uploads_dir=tmp_path / "data" / "uploads",
        extracted_dir=tmp_path / "data" / "extracted",
        exports_dir=tmp_path / "data" / "exports",
        manifests_dir=tmp_path / "data" / "manifests",
    )
    settings.extracted_dir.mkdir(parents=True)
    settings.textbooks_dir.mkdir(parents=True)

    src = tmp_path / "evolve2.pdf"
    src.write_bytes(b"%PDF-1.4 fake")
    body = _evolve_like_text()

    def fake_extract(path, out_txt=None):
        if out_txt:
            Path(out_txt).parent.mkdir(parents=True, exist_ok=True)
            Path(out_txt).write_text(body, encoding="utf-8")
        return body

    monkeypatch.setattr("darsamooz.ingest.extract_pdf_text", fake_extract)

    chapters = add_book(
        src,
        slug="evolve2",
        title="Evolve 2",
        language="en",
        level="A2",
        settings=settings,
    )
    assert len(chapters) == 3
    assert (settings.textbooks_dir / "evolve2.pdf").is_file()
    meta = read_book_meta("evolve2", settings)
    assert meta["language"] == "en"
    assert meta["level"] == "A2"
    assert meta["title"] == "Evolve 2"
    assert meta["kind"] == "book"
    assert len(meta["chapters"]) == 3

    try:
        add_book(src, slug=PHYSICS10_SLUG, title="X", settings=settings)
        assert False, "reserved slug should fail"
    except ValueError:
        pass


def test_add_book_rejects_image_only_pdf(tmp_path, monkeypatch):
    from darsamooz.config import Settings
    from darsamooz.ingest import add_book

    settings = Settings(
        data_dir=tmp_path / 'data',
        textbooks_dir=tmp_path / 'data' / 'textbooks',
        uploads_dir=tmp_path / 'data' / 'uploads',
        extracted_dir=tmp_path / 'data' / 'extracted',
        exports_dir=tmp_path / 'data' / 'exports',
        manifests_dir=tmp_path / 'data' / 'manifests',
    )
    settings.extracted_dir.mkdir(parents=True)
    settings.textbooks_dir.mkdir(parents=True)
    src = tmp_path / 'scan.pdf'
    src.write_bytes(b'%PDF-1.4 fake')

    def fake_extract(path, out_txt=None):
        body = ('\f' * 40) + 'www.example.com\n'
        if out_txt:
            Path(out_txt).parent.mkdir(parents=True, exist_ok=True)
            Path(out_txt).write_text(body, encoding='utf-8')
        return body

    monkeypatch.setattr('darsamooz.ingest.extract_pdf_text', fake_extract)
    try:
        add_book(src, slug='scannedbook', title='Scan', language='en', level='A2', settings=settings)
        raise AssertionError('expected ValueError')
    except ValueError as exc:
        assert 'اسکن' in str(exc) or 'متن' in str(exc)


def test_split_english_chapters_skips_toc_and_answer_keys():
    from darsamooz.ingest import split_document, split_english_chapters

    toc = (
        "Contents\n"
        "Chapter 1: Reception, Respect, and Relationships.............. 7\n"
        "Chapter 2: Requests and Responses........................... 59\n"
        "Chapter 3: Permission, Prohibitions, and Obligations....... 113\n"
    )
    ch1_toc = "Chapter 1: Table of Contents\nIntroduction ............... 9\n"
    ch1 = (
        "Chapter 1: Reception, Respect, and Relationships\n"
        "Roshan talks to Kerry and Gilles in different ways. "
        + ("They greet each other politely. " * 40)
        + "Chapter 2. Which characters have information and opinions about the topic?\n"
        + ("Friends often change how they speak. " * 20)
    )
    ch2 = "Chapter 2: Requests and Responses\nLeela asks Nick for help at the desk. " + ("He answers clearly. " * 50)
    ch3 = "Chapter 3: Permission, Prohibitions, and Obligations\nYou must not park here. " + ("Signs tell people what to do. " * 50)
    appendix = (
        "Appendix 1: Answer Keys\n"
        "Chapter 1: Answer Key\n1. b\n"
        "Chapter 2: Answer Key\n2. a\n"
        "Chapter 3: Answer Key\n3. c\n"
    )
    text = toc + "\f" + ch1_toc + "\f" + ch1 + "\f" + ch2 + "\f" + ch3 + "\f" + appendix
    chs = split_english_chapters(text, fallback_title="In the Community")
    assert [c.number for c in chs] == [1, 2, 3]
    assert "Reception" in chs[0].title
    assert "Requests" in chs[1].title
    assert "Permission" in chs[2].title
    assert "Roshan talks to Kerry" in chs[0].text
    assert "Leela asks Nick" in chs[1].text
    assert "Leela asks Nick" not in chs[0].text
    assert "Answer Key" not in chs[2].text
    via_doc = split_document(text, fallback_title="In the Community", language="en")
    assert [c.number for c in via_doc] == [1, 2, 3]


def test_split_lessons_on_lesson_headings():
    from darsamooz.ingest import split_lessons

    toc = "Contents\nLesson 1 Daily life\nLesson 2 At work\n"
    u1 = "Lesson 1 Daily life\nAnna gets up at seven o'clock. " + ("She walks to school. " * 40)
    u2 = "Lesson 2 At work\nTom works in an office. " + ("He starts at nine. " * 40)
    chs = split_lessons(toc + "\f" + u1 + "\f" + u2, fallback_title="Course")
    assert [c.number for c in chs] == [1, 2]
    assert "Daily life" in chs[0].title
    assert "Anna gets up" in chs[0].text
    assert "Tom works" in chs[1].text
    assert "Tom works" not in chs[0].text
