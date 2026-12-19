"""The assistant's memory: a tree of folders with files the user can open, edit and delete.

A Markdown note holds one subject. Other text files, such as a script or a table, may lie beside
the notes and are found too. `index.md` lists the whole tree and is rewritten after each change.
`journal/` holds one file per day and `reminders/` the notes with a time. What is deleted or
replaced goes to `.trash/`. Nothing in the folder is ever run. The layout and the word
stems follow the user's own daedalus-cli and daedalus projects (MIT).
"""

import math
import re
import threading
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

JOURNAL = "journal"
REMINDERS = "reminders"
TRASH = ".trash"
INBOX = "inbox"
INDEX = "index.md"
NOTE = ".md"
TEXT_FILES = frozenset(
    (
        NOTE,
        *[
            ".txt",
            ".csv",
            ".json",
            ".yaml",
            ".yml",
            ".toml",
            ".html",
            ".css",
            ".js",
            ".ts",
            ".py",
            ".ps1",
            ".sh",
            ".sql",
            ".xml",
        ],
    )
)
LARGEST_FILE = 1_000_000
SUMMARY = 110
HEAD = re.compile(r"\A---\n(.*?)\n---\n+", re.DOTALL)
WORD = re.compile(r"[^\W_]+")
UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
RESERVED = re.compile(r"(?:con|prn|aux|nul|com\d|lpt\d)", re.IGNORECASE)
SECRET = re.compile(
    r"(?:парол\w*|пин-?код\w*|password|pin code|api key)\s*(?:(?:от|для|for|to)\s+[^\s:=]+)?\s*"
    r"(?:is|это|[:=—-])?\s*\S*\d|\b(?:sk|ghp|gho|xox[bp])[-_][\w-]{12,}",
    re.IGNORECASE,
)
STEM = 5
SHORTEST_WORD = 3
NAME_LENGTH = 80
FOLDER_DEPTH = 3
TITLE_WEIGHT = 3.0
SNIPPET = 400
STOPWORDS = frozenset(
    [
        "the",
        "and",
        "for",
        "with",
        "that",
        "this",
        "from",
        "what",
        "which",
        "who",
        "where",
        "when",
        "how",
        "was",
        "were",
        "have",
        "has",
        "had",
        "you",
        "your",
        "about",
        "tell",
        "remind",
        "remember",
        "please",
        "did",
        "does",
        "это",
        "как",
        "что",
        "чтобы",
        "для",
        "при",
        "над",
        "под",
        "или",
        "его",
        "она",
        "они",
        "оно",
        "был",
        "была",
        "были",
        "будет",
        "есть",
        "все",
        "всё",
        "так",
        "там",
        "тут",
        "уже",
        "ещё",
        "еще",
        "только",
        "также",
        "если",
        "когда",
        "где",
        "кто",
        "чем",
        "мне",
        "меня",
        "мой",
        "моя",
        "мои",
        "мою",
        "ты",
        "тебя",
        "про",
        "напомни",
        "запомни",
        "расскажи",
        "скажи",
        "найди",
        "пожалуйста",
        "говорил",
        "говорила",
        "записывал",
        "помнишь",
    ]
)


class MemoryRefused(ValueError):
    """The note was not written. The text says why, in words for the user."""


@dataclass(frozen=True)
class Note:
    path: str
    title: str
    text: str
    updated: str
    due: str = ""


@dataclass(frozen=True)
class Hit:
    note: Note
    score: float
    snippet: str


def stems(text: str) -> list[str]:
    """Five letters fold most Russian and English endings together."""
    words = WORD.findall(text.lower().replace("ё", "е"))
    return [w[:STEM] for w in words if len(w) >= SHORTEST_WORD and w not in STOPWORDS]


def clean_name(name: str) -> str:
    name = " ".join(UNSAFE.sub(" ", name).split())[:NAME_LENGTH].strip(" .")
    if not name or RESERVED.fullmatch(name):
        raise MemoryRefused("У заметки нет подходящего названия.")
    return name


class Memory:
    def __init__(self, root: Path) -> None:
        self.root = root
        self._lock = threading.RLock()
        self._cache: dict[Path, tuple[int, int, Note]] = {}

    def notes(self) -> Iterator[Note]:
        """Every text file of the tree but the index and the trash."""
        for path in sorted(self.root.rglob("*")):
            inside = path.relative_to(self.root)
            if path.suffix.lower() in TEXT_FILES and TRASH not in inside.parts:
                note = None if inside.as_posix() == INDEX else self._load(path)
                if note is not None:
                    yield note

    def search(self, query: str, limit: int = 5) -> list[Hit]:
        wanted = set(stems(query))
        if not wanted:
            return []
        with self._lock:
            notes = [
                (note, Counter(stems(note.text)), set(stems(note.path))) for note in self.notes()
            ]
        seen = Counter(stem for _, body, title in notes for stem in {*body, *title} & wanted)
        hits = []
        for note, body, title in notes:
            score = sum(
                math.log(1 + len(notes) / seen[stem])
                * (min(body[stem], 3) / 2 + TITLE_WEIGHT * (stem in title))
                for stem in wanted
                if stem in body or stem in title
            )
            if score:
                hits.append(Hit(note, score, snippet(note.text, wanted)))
        hits.sort(key=lambda hit: (hit.score, hit.note.updated), reverse=True)
        return hits[:limit]

    def read(self, path: str) -> Note:
        note = self._load(self._inside(path))
        if note is None:
            raise MemoryRefused(f"Заметки «{path}» нет.")
        return note

    def remember(self, folder: str, title: str, text: str, *, due: str = "") -> Note:
        """Keeps the text. A subject that has a note already gets a new paragraph in it."""
        if SECRET.search(text):
            raise MemoryRefused("Пароли и ключи я не храню: заметки лежат открытым текстом.")
        if not text.strip():
            raise MemoryRefused("Нечего записывать.")
        parts = [clean_name(part) for part in re.split(r"[/\\]", folder) if part.strip(" .")]
        target = "/".join([*(parts[:FOLDER_DEPTH] or [INBOX]), f"{clean_name(title)}.md"])
        with self._lock:
            path = self._inside(target)
            old = self._load(path)
            now = datetime.now().astimezone()
            created = now.isoformat(timespec="minutes")
            body = text.strip()
            if old is not None:
                body = f"{old.text}\n\n{now:%Y-%m-%d}: {body}"
            head = [f"title: {clean_name(title)}", f"updated: {created}"]
            if due:
                head.append(f"due: {due}")
            self._write(path, "---\n{}\n---\n\n{}\n".format("\n".join(head), body))
            self._write_index()
            return self.read(target)

    def put_file(self, path: str, text: str) -> Note:
        """Writes a whole text file, such as a script. The version before it goes to the trash."""
        if SECRET.search(text):
            raise MemoryRefused("Пароли и ключи я не храню: заметки лежат открытым текстом.")
        target = "/".join(clean_name(part) for part in re.split(r"[/\\]", path) if part.strip(" ."))
        if target.split("/")[0] in (INDEX, JOURNAL, REMINDERS):
            raise MemoryRefused("Этот файл ведётся автоматически.")
        with self._lock:
            place = self._inside(target)
            if place.exists():
                self._discard(place)
            self._write(place, f"{text.rstrip()}\n")
            self._write_index()
            return self.read(target)

    def forget(self, path: str) -> Note:
        with self._lock:
            note = self.read(path)
            self._discard(self._inside(path))
            self._write_index()
            return note

    def log(self, text: str) -> None:
        """One line in today's journal, without secrets."""
        now = datetime.now()
        line = f"- {now:%H:%M} {SECRET.sub('[скрыто]', ' '.join(text.split()))}\n"
        with self._lock:
            path = self.root / JOURNAL / f"{now:%Y-%m-%d}.md"
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8", newline="\n") as file:
                file.write(line)

    def due(self, now: datetime) -> list[Note]:
        """Reminders whose time has come."""
        folder = self.root / REMINDERS
        found = []
        for path in sorted(folder.glob("*.md")):
            note = self._load(path)
            if note is None or not note.due:
                continue
            try:
                at = datetime.fromisoformat(note.due)
            except ValueError:
                continue
            if at.astimezone() <= now.astimezone():
                found.append(note)
        return found

    def day(self, date: datetime, limit: int) -> list[str]:
        """The last lines of one day's journal."""
        path = self.root / JOURNAL / f"{date:%Y-%m-%d}.md"
        return path.read_text("utf-8").splitlines()[-limit:] if path.exists() else []

    def index(self, limit: int = 40) -> list[str]:
        """The newest notes by path, so the assistant reuses folders and titles."""
        notes = [n for n in self.notes() if not n.path.startswith(f"{JOURNAL}/")]
        notes.sort(key=lambda note: note.updated, reverse=True)
        return [note.path for note in notes[:limit]]

    def _discard(self, path: Path) -> None:
        target = self.root / TRASH / f"{datetime.now():%Y%m%d-%H%M%S-%f} {path.name}"
        target.parent.mkdir(parents=True, exist_ok=True)
        path.replace(target)

    def _write_index(self) -> None:
        """The tree on one page, for the user as much as for the assistant."""
        lines = ["# Память", "", "Этот файл обновляется сам. Остальные можно править как угодно."]
        folder = None
        for note in sorted(self.notes(), key=lambda n: (n.path.rpartition("/")[0], n.path)):
            where = note.path.rpartition("/")[0]
            if where.startswith(JOURNAL):
                continue
            if where != folder:
                lines += ["", f"## {where or '.'}", ""]
                folder = where
            first = next((line for line in note.text.splitlines() if line.strip()), "")
            lines.append(f"- [{note.title}](<{note.path}>): {first[:SUMMARY]}")
        self._write(self.root / INDEX, "\n".join(lines) + "\n")

    def _inside(self, path: str) -> Path:
        target = (self.root / path).resolve()
        if target.suffix.lower() not in TEXT_FILES or not target.is_relative_to(
            self.root.resolve()
        ):
            raise MemoryRefused("Этот файл лежит вне папки памяти.")
        return target

    def _load(self, path: Path) -> Note | None:
        try:
            stat = path.stat()
            if not path.is_file() or stat.st_size > LARGEST_FILE:
                return None
            kept = self._cache.get(path)
            if kept and kept[:2] == (stat.st_mtime_ns, stat.st_size):
                return kept[2]
            raw = path.read_text("utf-8-sig", errors="replace").replace("\r\n", "\n")
        except FileNotFoundError:
            return None
        head = HEAD.match(raw)
        fields = dict(
            line.split(": ", 1)
            for line in (head.group(1) if head else "").split("\n")
            if ": " in line
        )
        updated = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="minutes")
        note = Note(
            path.resolve().relative_to(self.root.resolve()).as_posix(),
            fields.get("title", path.stem if path.suffix == NOTE else path.name),
            raw[head.end() :].strip() if head else raw.strip(),
            updated,
            fields.get("due", ""),
        )
        self._cache[path] = (stat.st_mtime_ns, stat.st_size, note)
        return note

    @staticmethod
    def _write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_suffix(".tmp")
        draft.write_text(text, "utf-8", newline="\n")
        draft.replace(path)


def snippet(text: str, wanted: set[str]) -> str:
    """The lines that hold the words, or the start of the note when only its title does."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    found = [line for line in lines if wanted & set(stems(line))]
    return " / ".join(found or lines)[:SNIPPET]
