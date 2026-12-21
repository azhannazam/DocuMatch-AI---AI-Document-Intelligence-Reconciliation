import threading
import time
from pathlib import Path
from typing import Any

from app.clients.ollama import OllamaClient
from app.config import Settings
from app.pipelines.ocr import PageReader
from app.services.engines import LimitedModel, build_engines

WAIT = 5.0


class SlowModel:
    model = "slow:1b"

    def __init__(self) -> None:
        self.entered = threading.Semaphore(0)
        self.proceed = threading.Event()
        self.lock = threading.Lock()
        self.running = self.most = 0

    def chat(self, system: str, user: str, schema: dict[str, Any], *, num_ctx: int) -> str:
        with self.lock:
            self.running += 1
            self.most = max(self.most, self.running)
        self.entered.release()
        assert self.proceed.wait(WAIT)
        with self.lock:
            self.running -= 1
        return f"{system} {user} {schema} {num_ctx}"


def test_only_so_many_questions_at_a_time() -> None:
    slow = SlowModel()
    limited = LimitedModel(slow, 2)
    assert limited.model == "slow:1b"
    answers: list[str] = []
    threads = [
        threading.Thread(target=lambda: answers.append(limited.chat("s", "u", {}, num_ctx=1)))
        for _ in range(5)
    ]
    for thread in threads:
        thread.start()
    assert slow.entered.acquire(timeout=WAIT)
    assert slow.entered.acquire(timeout=WAIT)
    slow.proceed.set()
    for thread in threads:
        thread.join(WAIT)
    assert answers == ["s u {} 1"] * 5
    assert slow.most <= 2


def test_a_failed_question_makes_room_for_the_next() -> None:
    class Broken:
        model = "broken"

        def chat(self, system: str, user: str, schema: dict[str, Any], *, num_ctx: int) -> str:
            raise OSError

    limited = LimitedModel(Broken(), 1)
    for _ in range(3):
        try:
            limited.chat("", "", {}, num_ctx=1)
        except OSError:
            continue


def test_the_settings_reach_the_engines(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, _env_file=None)
    ollama = OllamaClient(settings.ollama_base_url, settings.ollama_model)
    started = time.perf_counter()
    engines = build_engines(settings, ollama)
    ollama.close()
    assert time.perf_counter() - started < WAIT, "models are loaded when they are needed"
    assert isinstance(engines.reader, PageReader)
    assert engines.ask_llm is not None
