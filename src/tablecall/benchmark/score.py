"""What the recorded guest says, and how many words of it were heard wrong."""

from __future__ import annotations

import re
import wave
from dataclasses import dataclass
from importlib.resources import files

_DIGITS = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]


@dataclass(frozen=True)
class Sentence:
    file: str
    # Every spelling that counts as right: "half past seven" and "7:30" are both fine.
    words: tuple[str, ...]

    def sound(self) -> bytes:
        """16-bit mono sound at 16,000 samples a second."""
        path = files("tablecall.benchmark").joinpath("guest", self.file)
        with path.open("rb") as stream, wave.open(stream) as file:
            return file.readframes(file.getnframes())


SENTENCES = (
    Sentence("1.wav", ("I would like to book a table", "I'd like to book a table")),
    Sentence("2.wav", ("Next Saturday, please",)),
    Sentence("3.wav", ("Half past seven in the evening", "7:30 in the evening")),
    Sentence("4.wav", ("Four people. And is there parking?",)),
    Sentence("5.wav", ("My name is Nimal Perera",)),
    Sentence("6.wav", ("Zero seven seven, one two three, four five six seven",)),
    Sentence("7.wav", ("No allergies, thank you",)),
)


def plain(text: str) -> list[str]:
    """Words without capitals and punctuation. Digits next to each other become one number."""
    words = re.sub(r"[^\w\s]", " ", text.lower().replace("'", "")).split()
    words = [str(_DIGITS.index(word)) if word in _DIGITS else word for word in words]
    return re.sub(r"(?<=\d) (?=\d)", "", " ".join(words)).split()


def word_errors(sentence: Sentence, heard: str) -> float:
    """Words that are wrong, missing or too many, as a share of the words that were said."""
    said = [plain(spelling) for spelling in sentence.words]
    return min(_changes(words, plain(heard)) / len(words) for words in said)


def _changes(said: list[str], heard: list[str]) -> int:
    """The fewest words to replace, add or remove to turn one into the other."""
    row = list(range(len(heard) + 1))
    for i, word in enumerate(said, 1):
        before, row[0] = row[0], i
        for j, other in enumerate(heard, 1):
            before, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, before + (word != other))
    return row[-1]
