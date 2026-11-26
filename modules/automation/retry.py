"""Politique de retry bornée pour les dépendances externes."""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import TypeVar


T = TypeVar("T")


def retry_call(operation: Callable[[], T], *, max_retries: int = 2,
               base_delay_seconds: float = 1.0,
               retry_on: tuple[type[BaseException], ...] = (Exception,),
               on_retry: Callable[[int, BaseException], None] | None = None) -> T:
    """Exécute au plus ``1 + max_retries`` tentatives avec backoff borné."""
    if max_retries < 0:
        raise ValueError("max_retries doit être positif")
    for attempt in range(max_retries + 1):
        try:
            return operation()
        except retry_on as exc:
            if attempt >= max_retries:
                raise
            if on_retry:
                on_retry(attempt + 1, exc)
            time.sleep(min(base_delay_seconds * (2 ** attempt), 8.0))
    raise RuntimeError("chemin de retry inattendu")
