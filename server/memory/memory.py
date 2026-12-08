import json
from pathlib import Path


class Memory:

    @property
    def file(self) -> Path:
        if getattr(self, "_custom_file", None) is not None:
            return self._custom_file  # type: ignore[return-value]
        from server.utils.paths import get_memory_dir
        return get_memory_dir() / "memory.json"

    @file.setter
    def file(self, val: Path | str | None) -> None:
        self._custom_file = Path(val) if val is not None else None

    def __init__(self, filename: Path | str | None = None):
        self._custom_file = Path(filename) if filename is not None else None
        if self._custom_file is not None and not self._custom_file.exists():
            self._custom_file.parent.mkdir(parents=True, exist_ok=True)
            self._custom_file.write_text("{}", encoding="utf-8")

    def load(self):

        try:
            if not self.file.exists():
                return {}
            text = self.file.read_text(encoding="utf-8").strip()

            if not text:
                return {}

            return json.loads(text)

        except (json.JSONDecodeError, FileNotFoundError, OSError):
            return {}

    def save(self, data):

        self.file.parent.mkdir(parents=True, exist_ok=True)
        tmp_file = self.file.with_suffix(".tmp")
        tmp_file.write_text(
            json.dumps(data, indent=4, ensure_ascii=False),
            encoding="utf-8"
        )
        tmp_file.replace(self.file)

    def get(self, key, default=None):

        data = self.load()
        return data.get(key, default)

    def set(self, key, value):

        data = self.load()
        data[key] = value
        self.save(data)

    def delete(self, key):

        data = self.load()

        if key in data:
            del data[key]
            self.save(data)
            return True
        return False

    def clear(self):

        self.save({})

    def all(self):

        return self.load()

