import asyncio

import numpy as np
from fastembed import TextEmbedding


class Embedder:
    """Local multilingual model: English questions match Portuguese pages, no extra API key."""

    def __init__(self, model_name: str, cache_dir: str):
        self.name = model_name
        # More threads only burn CPU: measured throughput is the same with 2 and 4.
        self._model = TextEmbedding(model_name, cache_dir=cache_dir, threads=2)

    def embed(self, texts: list[str]) -> list[np.ndarray]:
        vectors = self._model.embed(texts, batch_size=64)
        return [v / np.linalg.norm(v) for v in vectors]

    async def embed_query(self, text: str) -> np.ndarray:
        return (await asyncio.to_thread(self.embed, [text]))[0]
