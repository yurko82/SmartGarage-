import logging
from pathlib import Path


class Logger:

    def __init__(self, log_dir: Path | str | None = None):
        if log_dir is not None:
            resolved_dir = Path(log_dir)
        else:
            from server.utils.paths import get_logs_dir
            resolved_dir = get_logs_dir()

        resolved_dir.mkdir(parents=True, exist_ok=True)
        self.log_dir = resolved_dir
        self.log_file = resolved_dir / "smartgarage.log"

        logging.basicConfig(
            filename=str(self.log_file),
            level=logging.INFO,
            format="%(asctime)s | %(levelname)s | %(message)s"
        )

    def debug(self, message):
        logging.debug(message)

    def info(self, message):
        logging.info(message)
        print(message)

    def warning(self, message):
        logging.warning(message)
        print(message)

    def error(self, message):
        logging.error(message)
        print(message)
