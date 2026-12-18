import json
import sqlite3
import sys
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from pathlib import Path
from time import sleep
from uuid import uuid4

import requests

# Замініть адресу на адресу журналу з вашого API.
URL = "http://localhost:5000/records"

class StorageError(Exception):
    pass

class TemporaryError(StorageError):
    pass

class Repository(ABC):
    @abstractmethod
    def get_all(self):
        pass

    @abstractmethod
    def save(self, record):
        pass

class HttpRepository(Repository):
    def __init__(self, url):
        self.url = url.rstrip("/")

    def _request(self, method, url, **kwargs):
        try:
            response = requests.request(method, url, timeout=5, **kwargs)
            if response.status_code in (408, 500, 502, 503, 504):
                raise TemporaryError(f"HTTP {response.status_code}")
            response.raise_for_status()
            return response
        except (requests.Timeout, requests.ConnectionError) as error:
            raise TemporaryError("Немає зв'язку із сервером") from error
        except requests.RequestException as error:
            raise StorageError(str(error)) from error

    def get_all(self):
        try:
            rows = self._request("GET", self.url).json()
            if not isinstance(rows, list) or not all(
                isinstance(row, dict) and "id" in row for row in rows
            ):
                raise StorageError("Очікується список записів з id")
            return rows
        except ValueError as error:
            raise StorageError("Некоректний JSON") from error

    def save(self, record):
        self._request("PUT", f"{self.url}/{record['id']}", json=record)


class RetryRepository(Repository):
    def __init__(self, repo):
        self.repo = repo

    def _retry(self, operation, *args):
        for attempt in range(3):
            try:
                return operation(*args)
            except TemporaryError:
                if attempt == 2:
                    raise
                sleep(1)

    def get_all(self):
        return self._retry(self.repo.get_all)

    def save(self, record):
        self._retry(self.repo.save, record)


class OfflineRepository(Repository):
    def __init__(self, repo, db):
        self.repo = repo
        self.db = db
        db.execute("""CREATE TABLE IF NOT EXISTS records (
            id TEXT PRIMARY KEY, data TEXT, pending INTEGER
        )""")

    def save(self, record):
        # Спочатку зберігаємо запис на диску.
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO records VALUES (?, ?, 1)",
                            (record["id"], json.dumps(record)))
        self.sync()

    def sync(self):
        rows = self.db.execute(
            "SELECT id, data FROM records WHERE pending=1 ORDER BY rowid"
        ).fetchall()
        for key, data in rows:
            try:
                self.repo.save(json.loads(data))
            except TemporaryError:
                print("Сервер недоступний. Записи залишились у черзі.")
                return
            # Лише після підтвердження сервера знімаємо позначку.
            with self.db:
                self.db.execute("UPDATE records SET pending=0 WHERE id=?", (key,))

    def get_all(self):
        try:
            rows = self.repo.get_all()
        except TemporaryError:
            print("Офлайн. Показано локальні дані.")
        else:
            with self.db:
                self.db.execute("DELETE FROM records WHERE pending=0")
                self.db.executemany(
                    "INSERT OR IGNORE INTO records VALUES (?, ?, 0)",
                    [(row["id"], json.dumps(row)) for row in rows]
                )
        return [json.loads(data) for (data,) in self.db.execute("SELECT data FROM records")]


def log_temperature(repo: Repository, temperature):
    repo.save({
        "id": str(uuid4()),
        "temperature": temperature,
        "time": datetime.now(timezone.utc).isoformat()
    })


if __name__ == "__main__":
    db = sqlite3.connect(Path(__file__).with_suffix(".db"))
    repo = OfflineRepository(RetryRepository(HttpRepository(URL)), db)
    try:
        if len(sys.argv) > 1:
            log_temperature(repo, float(sys.argv[1].replace(",", ".")))
        else:
            repo.sync()
            for record in repo.get_all():
                print(record)
    except (StorageError, ValueError, sqlite3.Error) as error:
        sys.exit(str(error))
    finally:
        db.close()