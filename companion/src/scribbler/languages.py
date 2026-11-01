"""Table languages: what Whisper listens for, and what the notes are written in.

Config (companion):
    whisper.languages  ["el", "en"]   the table's languages, main first; [] = detect automatically
    whisper.mixed      true           people switch languages within a sentence
    notes.language     ""             language of the notes; "" = the table's main language
"""
from __future__ import annotations

# code -> (English name, native name). Whisper knows ~100 languages; these are the common ones.
LANGUAGES: dict[str, tuple[str, str]] = {
    "en": ("English", "English"), "el": ("Greek", "Ελληνικά"), "de": ("German", "Deutsch"),
    "fr": ("French", "Français"), "es": ("Spanish", "Español"), "it": ("Italian", "Italiano"),
    "pt": ("Portuguese", "Português"), "nl": ("Dutch", "Nederlands"), "pl": ("Polish", "Polski"),
    "ru": ("Russian", "Русский"), "uk": ("Ukrainian", "Українська"), "tr": ("Turkish", "Türkçe"),
    "sv": ("Swedish", "Svenska"), "no": ("Norwegian", "Norsk"), "da": ("Danish", "Dansk"),
    "fi": ("Finnish", "Suomi"), "cs": ("Czech", "Čeština"), "sk": ("Slovak", "Slovenčina"),
    "ro": ("Romanian", "Română"), "hu": ("Hungarian", "Magyar"), "bg": ("Bulgarian", "Български"),
    "sr": ("Serbian", "Српски"), "hr": ("Croatian", "Hrvatski"), "sl": ("Slovenian", "Slovenščina"),
    "he": ("Hebrew", "עברית"), "ar": ("Arabic", "العربية"), "fa": ("Persian", "فارسی"),
    "hi": ("Hindi", "हिन्दी"), "ja": ("Japanese", "日本語"), "ko": ("Korean", "한국어"),
    "zh": ("Chinese", "中文"), "vi": ("Vietnamese", "Tiếng Việt"), "id": ("Indonesian", "Bahasa Indonesia"),
    "ca": ("Catalan", "Català"), "eu": ("Basque", "Euskara"), "gl": ("Galician", "Galego"),
    "lt": ("Lithuanian", "Lietuvių"), "lv": ("Latvian", "Latviešu"), "et": ("Estonian", "Eesti"),
}

# How a table in this language talks when it mixes in English game terms. Whisper copies the style
# of its prompt, so this keeps "initiative" and "perception check" in Latin letters inside Greek speech.
MIXED_STYLE: dict[str, str] = {
    "el": "Εντάξει, ρίξτε initiative. Ο Bram κάνει ένα perception check και φέρνει δεκαεπτά. Έχεις advantage στο attack.",
    "de": "Okay, würfelt Initiative. Bram macht einen Perception Check und hat eine Siebzehn. Du hast Advantage.",
    "fr": "D'accord, lancez l'initiative. Bram fait un perception check et obtient dix-sept. Tu as l'advantage.",
    "es": "Vale, tirad iniciativa. Bram hace un perception check y saca diecisiete. Tienes advantage.",
    "it": "Ok, tirate iniziativa. Bram fa un perception check e fa diciassette. Hai advantage sull'attacco.",
    "pt": "Ok, rolem iniciativa. O Bram faz um perception check e tira dezessete. Você tem advantage.",
    "nl": "Oké, gooi initiative. Bram doet een perception check en gooit zeventien. Je hebt advantage.",
    "pl": "Dobra, rzućcie na inicjatywę. Bram robi perception check i wyrzuca siedemnaście. Masz advantage.",
    "ru": "Так, киньте initiative. Брам делает perception check и выкидывает семнадцать. У тебя advantage.",
}


def table_languages(whisper_cfg: dict) -> list[str]:
    langs = [c for c in (whisper_cfg.get("languages") or []) if c]
    if not langs and whisper_cfg.get("language"):  # older single-language setting
        langs = [whisper_cfg["language"]]
    return langs


def whisper_options(whisper_cfg: dict) -> dict:
    """Arguments for faster-whisper's transcribe(): language, multilingual, initial_prompt."""
    langs = table_languages(whisper_cfg)
    if len(langs) == 1:
        return {"language": langs[0], "multilingual": False, "initial_prompt": None}
    if len(langs) > 1:
        # Detect the language for every 30-second window rather than once per batch.
        style = MIXED_STYLE.get(langs[0]) if whisper_cfg.get("mixed", True) and "en" in langs else None
        return {"language": None, "multilingual": True, "initial_prompt": style}
    return {"language": None, "multilingual": False, "initial_prompt": None}


def language_name(code: str) -> str:
    return LANGUAGES.get(code, (code, code))[0]


def notes_language(config) -> str:
    """The language the notes are written in, as a name the LLM understands, or "" to follow the session."""
    chosen = config.get("notes", "language", default="") or ""
    if chosen:
        return language_name(chosen)
    langs = table_languages(config.get("whisper") or {})
    return language_name(langs[0]) if langs else ""


def notes_language_rule(name: str) -> str:
    if not name:
        return ("Language: write the notes in the language most of the session was spoken in. Keep quotes "
                "verbatim in the language they were said.")
    return (f"Language: write every field in {name}, whatever language the table spoke. Keep quotes verbatim in "
            f"the language they were said. Keep names exactly as the known entities and glossary spell them, and "
            f"keep game terms (Perception, initiative, saving throw) the way the table says them.")
