from datetime import datetime


class Logger:

    def __init__(self, log_path):
        self.log_path = log_path
        self.log_entries = []

    def save_log(self):
        with open(self.log_path, "w", encoding="utf-8") as log_file:
            for entry in self.log_entries:
                log_file.write(entry + "\n")
        print(f"Logs saved to {self.log_path}")
        self.info(f"Logs saved to {self.log_path}")

    def info(self, message):
        entry = self._format_message("INFO", message)
        self.log_entries.append(entry)
        print(entry)

    def debug(self, message):
        entry = self._format_message("DEBUG", message)
        self.log_entries.append(entry)
        print(entry)

    def warning(self, message):
        entry = self._format_message("WARNING", message)
        self.log_entries.append(entry)
        print(entry)

    def error(self, message):
        entry = self._format_message("ERROR", message)
        self.log_entries.append(entry)
        print(entry)

    def critical(self, message):
        entry = self._format_message("CRITICAL", message)
        self.log_entries.append(entry)
        print(entry)

    def _format_message(self, level, message):
        return f"[{self._get_timestamp()}] [{level}] {message}"

    @staticmethod
    def _get_timestamp():
        return datetime.now().strftime("%Y-%m-%d %H:%M:%S")
