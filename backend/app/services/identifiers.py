"""Preserve source punctuation in identifiers, even across model token boundaries."""
import re


_DASHES = "‐‑‒–—−﹣－"
_FOLD = str.maketrans(_DASHES, "-" * len(_DASHES))
_SEPARATOR = re.compile(rf"([^\w{_DASHES}-]+)")


class SourceIdentifiers:
    """Only restore dash variants with a unique spelling in the retrieved text."""

    def __init__(self, chunks: list[dict]):
        spellings: dict[str, set[str]] = {}
        for chunk in chunks:
            for word in _SEPARATOR.split(chunk["content"])[::2]:
                key = word.translate(_FOLD)
                if "-" in key and any(map(str.isalpha, key)) and any(map(str.isdigit, key)):
                    spellings.setdefault(key, set()).add(word)

        self._codes = {key: next(iter(forms)) for key, forms in spellings.items() if len(forms) == 1}
        self._max_length = max(map(len, self._codes), default=0)
        self._pending = ""
        self._skip_word = False

    def flush(self) -> str:
        word, self._pending = self._pending, ""
        self._skip_word = False
        return self._codes.get(word.translate(_FOLD), word)

    def feed(self, text: str) -> str:
        if not self._codes:
            return text
        output = []
        for index, part in enumerate(_SEPARATOR.split(text)):
            if index % 2:  # A delimiter completes the preceding word.
                output.extend((self.flush(), part))
            elif self._skip_word or len(self._pending) + len(part) > self._max_length:
                # Bound buffering and never rewrite a suffix of a longer word.
                output.extend((self._pending, part))
                self._pending = ""
                self._skip_word = True
            else:
                self._pending += part
        return "".join(output)
