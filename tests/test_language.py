from thumbnail_search.language import (
    annotate_detected_english,
    detect_channel_language,
    detect_row_language,
    detect_text_language,
    is_english_channel,
    is_english_row,
    is_explicit_english,
    is_favorite_channel,
    is_short_or_ambiguous,
    normalize_language_tag,
)


def test_explicit_language_tags():
    assert is_explicit_english("en") is True
    assert is_explicit_english("EN-US") is True
    assert is_explicit_english("en-gb") is True
    assert is_explicit_english("ru") is False
    assert is_explicit_english("fr") is False
    assert is_explicit_english(None) is None
    assert is_explicit_english("") is None
    assert normalize_language_tag("pt-BR") == "pt"


def test_non_latin_scripts_detected_as_non_english():
    assert detect_text_language("Matura to bzdura i dlaczego egzamin jest ważny") in {None, "pl"}
    assert detect_text_language("Как установить Android на телефон правильно") == "ru"
    assert detect_text_language("شرح تطبيق اندرويد باشا للمبتدئين") == "ar"
    assert detect_text_language("スマホの設定方法を徹底解説します") == "ja"
    assert detect_text_language("휴대폰 설정하는 방법 완벽 가이드") == "ko"
    assert detect_text_language("यह वीडियो हिंदी में है और बहुत महत्वपूर्ण है") == "hi"


def test_null_language_english_vs_latin_non_english():
    english = {
        "title": "How I built a YouTube thumbnail search engine with embeddings",
        "ocr_text": "SEARCH ENGINE TUTORIAL",
        "language": None,
        "channel": "Ben Again",
    }
    french = {
        "title": "Comment préparer une délicieuse tarte aux pommes maison facilement",
        "ocr_text": "RECETTE FACILE",
        "language": None,
        "channel": "Cuisine Facile",
    }
    assert is_english_row(english) is True
    assert detect_row_language(english) == "en"
    assert is_english_row(french) is False
    assert detect_row_language(french) == "fr"


def test_short_title_falls_back_to_channel_majority():
    assert is_short_or_ambiguous("Vlog 12") is True
    assert is_short_or_ambiguous("Update") is True
    channel_rows = [
        {
            "title": "Jak zdać maturę z matematyki bez stresu i z dobrym wynikiem",
            "ocr_text": "MATURA",
            "language": None,
            "channel": "MaturaToBzdura",
        },
        {
            "title": "Najczęstsze błędy na egzaminie ustnym i jak ich unikać skutecznie",
            "ocr_text": "",
            "language": None,
            "channel": "MaturaToBzdura",
        },
        {
            "title": "Vlog 12",
            "ocr_text": "",
            "language": None,
            "channel": "MaturaToBzdura",
        },
    ]
    channel_lang = detect_channel_language(channel_rows)
    assert channel_lang == "pl"
    assert is_english_channel(channel_rows) is False
    short = channel_rows[2]
    assert detect_row_language(short, channel_language=channel_lang) == "pl"
    assert is_english_row(short, channel_language=channel_lang) is False


def test_null_language_english_channel_majority_keeps_short_titles():
    channel_rows = [
        {
            "title": "Building a better search ranking system for YouTube thumbnails",
            "ocr_text": "RANKING",
            "language": None,
            "channel": "Ben Again",
        },
        {
            "title": "Why embedding models matter for image search quality today",
            "ocr_text": "",
            "language": None,
            "channel": "Ben Again",
        },
        {
            "title": "Update",
            "ocr_text": "",
            "language": None,
            "channel": "Ben Again",
        },
    ]
    channel_lang = detect_channel_language(channel_rows)
    assert channel_lang == "en"
    assert is_english_row(channel_rows[2], channel_language=channel_lang) is True


def test_annotate_sets_en_when_confident():
    row = {
        "title": "How to train a vision model for thumbnail ranking and search",
        "ocr_text": "VISION MODEL",
        "language": None,
        "channel": "Dev Channel",
    }
    annotated = annotate_detected_english(row)
    assert annotated["language"] == "en"


def test_favorite_channel_helper():
    assert is_favorite_channel(channel_id="UCfav", favorite_ids={"UCfav"}) is True
    assert is_favorite_channel(
        channel_id="UCdev",
        channel_name="Someone Else",
        channel_handle="@itsdevanna",
        favorite_handles={"itsdevanna"},
    ) is True
    assert is_favorite_channel(
        channel_id="UCother",
        channel_name="DevAnna",
        channel_handle="@someoneelse",
        favorite_ids={"UCdev"},
        favorite_handles={"itsdevanna"},
        favorite_names={"devanna", "DevAnna"},
    ) is False
    assert is_favorite_channel(channel_id="UCx", channel_name="Mark Rober", favorite_names={"mark rober"}) is False
    assert is_favorite_channel(channel_id="UCx", channel_name="Other", favorite_ids=set(), favorite_names=set()) is False
