"""The ONE place that knows about languages. `--language xx` changes script, callouts, subtitles, digits, fonts and voice."""
from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Language:
    code: str
    name: str
    voice: str                       # Edge-TTS neural voice
    script: str                      # regex character class that proves the text is in this writing system
    digits: str = "0123456789"
    indian_grouping: bool = False    # 12,34,567 instead of 1,234,567
    rtl: bool = False
    banned_openers: tuple = ()

    def matches(self, text: str) -> bool:
        return bool(re.search(self.script, text or ""))

    def digits_of(self, value) -> str:
        return "".join(self.digits[int(c)] if c in "0123456789" else c for c in str(value))

    def number(self, value: float) -> str:
        s = str(int(round(abs(value))))
        if len(s) > 3:
            head, parts, size = s[:-3], [s[-3:]], 2 if self.indian_grouping else 3
            while head:
                parts.insert(0, head[-size:])
                head = head[:-size]
            s = ",".join(parts)
        return ("-" if value < 0 else "") + self.digits_of(s)


LATIN, DEVA, ARAB = "[A-Za-zÀ-ÿ]", "[\u0900-\u097F]", "[\u0600-\u06FF]"
_HELLO_EN = ("hello", "hi ", "welcome", "in this video", "today we")

LANGUAGES = {x.code: x for x in (
    Language("bn", "Bangla", "bn-BD-PradeepNeural", "[\u0980-\u09FF]", "০১২৩৪৫৬৭৮৯", True,
             banned_openers=("হ্যালো", "আসসালামু", "নমস্কার", "আজকের ভিডিও", "আজ আমরা", "বন্ধুরা")),
    Language("en", "English", "en-US-ChristopherNeural", LATIN, banned_openers=_HELLO_EN),
    Language("hi", "Hindi", "hi-IN-MadhurNeural", DEVA, indian_grouping=True, banned_openers=("नमस्ते", "हैलो", "आज के वीडियो", "आज हम", "दोस्तों")),
    Language("mr", "Marathi", "mr-IN-ManoharNeural", DEVA, "०१२३४५६७८९", True),
    Language("ta", "Tamil", "ta-IN-ValluvarNeural", "[\u0B80-\u0BFF]", indian_grouping=True),
    Language("te", "Telugu", "te-IN-MohanNeural", "[\u0C00-\u0C7F]", indian_grouping=True),
    Language("ur", "Urdu", "ur-PK-AsadNeural", ARAB, rtl=True),
    Language("ar", "Arabic", "ar-SA-HamedNeural", ARAB, "٠١٢٣٤٥٦٧٨٩", rtl=True),
    Language("es", "Spanish", "es-MX-JorgeNeural", LATIN, banned_openers=("hola", "bienvenidos", "en este video", "hoy vamos")),
    Language("fr", "French", "fr-FR-HenriNeural", LATIN, banned_openers=("bonjour", "salut", "bienvenue", "dans cette vidéo")),
    Language("de", "German", "de-DE-ConradNeural", LATIN, banned_openers=("hallo", "willkommen", "in diesem video")),
    Language("pt", "Portuguese", "pt-BR-AntonioNeural", LATIN, banned_openers=("olá", "oi ", "bem-vindos", "neste vídeo")),
    Language("id", "Indonesian", "id-ID-ArdiNeural", LATIN, banned_openers=("halo", "selamat datang", "di video ini")),
    Language("tr", "Turkish", "tr-TR-AhmetNeural", "[A-Za-zÇĞİÖŞÜçğıöşü]", banned_openers=("merhaba", "bu videoda")),
    Language("ru", "Russian", "ru-RU-DmitryNeural", "[\u0400-\u04FF]", banned_openers=("привет", "здравствуйте", "в этом видео")),
)}
DEFAULT = "bn"


def get(code: str | None) -> Language:
    """'bn', 'en-US', 'HI' ... -> Language. An unknown code is an error, never a silent fallback to another language."""
    key = (code or DEFAULT).strip().lower().replace("_", "-").split("-")[0] or DEFAULT
    if key not in LANGUAGES:
        raise ValueError(f"unsupported language '{code}'; supported: {', '.join(LANGUAGES)}")
    return LANGUAGES[key]
