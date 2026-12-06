from darsamooz.language import (
    detect_language,
    normalize_language,
    normalize_level,
    resolve_language,
)


def test_detect_persian_even_with_si_units():
    text = (
        "چگالی یک ماده برابر با جرم واحد حجم آن ماده است و یکای آن در SI کیلوگرم بر متر مکعب است. "
        "برای اندازه‌گیری چگالی یک جسم جامد جرم آن را با ترازو اندازه می‌گیریم. "
    ) * 8
    assert detect_language(text) == "fa"
    assert resolve_language("auto", text) == "fa"


def test_detect_english():
    text = (
        "Anna lives in a small town with her parents. She usually gets up at seven o'clock "
        "and has breakfast with her family. Then she walks to school. "
    ) * 8
    assert detect_language(text) == "en"
    assert resolve_language("auto", text) == "en"


def test_normalize_language_and_level():
    assert normalize_language("English") == "en"
    assert normalize_language("فارسی") == "fa"
    assert normalize_language("weird") == "auto"
    assert normalize_level("a2") == "A2"
    assert normalize_level("CEFR-B1") == "B1"
    assert normalize_level("") is None
    assert normalize_level(None) is None
    try:
        normalize_level("Z9")
        assert False, "expected ValueError"
    except ValueError:
        pass
