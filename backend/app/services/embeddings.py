import logging
import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential

from app.config import get_settings

logger = logging.getLogger(__name__)


class ProviderConfigError(RuntimeError):
    """Raised when an AI provider is misconfigured or missing credentials."""


class UpstreamProviderError(RuntimeError):
    """Raised when an upstream embedding/LLM API fails after retries."""


class _RetryableHTTPError(Exception):
    pass


def _is_retryable_status(status_code: int) -> bool:
    return status_code in {429, 500, 502, 503, 504}


@retry(
    retry=retry_if_exception_type((_RetryableHTTPError, httpx.TimeoutException, httpx.TransportError)),
    wait=wait_exponential(multiplier=1, min=1, max=16),
    stop=stop_after_attempt(4),
    reraise=True,
)
async def _post_with_retry(
    client: httpx.AsyncClient,
    url: str,
    headers: dict[str, str],
    json_body: dict,
) -> dict:
    resp = await client.post(url, headers=headers, json=json_body)
    if _is_retryable_status(resp.status_code):
        raise _RetryableHTTPError(f"HTTP {resp.status_code}: {resp.text[:300]}")
    if resp.status_code >= 400:
        raise UpstreamProviderError(f"Embedding API error {resp.status_code}: {resp.text[:400]}")
    return resp.json()


async def embed_texts(texts: list[str]) -> list[list[float]]:
    """Generate embeddings for a list of texts using the configured provider."""
    if not texts:
        return []

    settings = get_settings()
    provider = settings.EMBEDDING_PROVIDER
    expected_dim = settings.EMBEDDING_DIMENSIONS

    all_embeddings: list[list[float]] = []
    batch_size = 64

    async with httpx.AsyncClient(timeout=60.0) as client:
        for i in range(0, len(texts), batch_size):
            batch = texts[i : i + batch_size]

            if provider == "openai":
                if not settings.OPENAI_API_KEY or settings.OPENAI_API_KEY.startswith("sk-your-"):
                    raise ProviderConfigError(
                        "OPENAI_API_KEY is not configured. Set it in .env or switch EMBEDDING_PROVIDER=ollama."
                    )
                data = await _post_with_retry(
                    client,
                    "https://api.openai.com/v1/embeddings",
                    headers={
                        "Authorization": f"Bearer {settings.OPENAI_API_KEY}",
                        "Content-Type": "application/json",
                    },
                    json_body={
                        "model": settings.OPENAI_EMBEDDING_MODEL,
                        "input": batch,
                    },
                )
                # Ensure order matches input index
                items = sorted(data["data"], key=lambda x: x["index"])
                vectors = [item["embedding"] for item in items]

            elif provider == "gemini":
                if not settings.GEMINI_API_KEY or settings.GEMINI_API_KEY.startswith("AIza-your"):
                    raise ProviderConfigError(
                        "GEMINI_API_KEY is not configured. Set it in .env."
                    )
                model_name = settings.GEMINI_EMBEDDING_MODEL
                url = (
                    f"https://generativelanguage.googleapis.com/v1beta/models/"
                    f"{model_name}:batchEmbedContents?key={settings.GEMINI_API_KEY}"
                )
                data = await _post_with_retry(
                    client,
                    url,
                    headers={"Content-Type": "application/json"},
                    json_body={
                        "requests": [
                            {
                                "model": f"models/{model_name}",
                                "content": {"parts": [{"text": text}]},
                                "outputDimensionality": expected_dim,
                            }
                            for text in batch
                        ]
                    },
                )
                vectors = [item["values"] for item in data.get("embeddings", [])]
                if len(vectors) != len(batch):
                    raise UpstreamProviderError(
                        f"Gemini returned {len(vectors)} embeddings for {len(batch)} inputs."
                    )

            elif provider == "ollama":
                url = f"{settings.OLLAMA_BASE_URL.rstrip('/')}/api/embed"
                data = await _post_with_retry(
                    client,
                    url,
                    headers={"Content-Type": "application/json"},
                    json_body={
                        "model": settings.OLLAMA_EMBEDDING_MODEL,
                        "input": batch,
                    },
                )
                vectors = data.get("embeddings", [])
                if len(vectors) != len(batch):
                    raise UpstreamProviderError(
                        f"Ollama returned {len(vectors)} embeddings for {len(batch)} inputs."
                    )
            else:
                raise ProviderConfigError(f"Unknown EMBEDDING_PROVIDER: {provider}")

            for vec in vectors:
                if len(vec) != expected_dim:
                    raise ProviderConfigError(
                        f"Embedding dimension mismatch: got {len(vec)}, expected {expected_dim} "
                        f"(update EMBEDDING_DIMENSIONS in .env and recreate schema if you changed models)."
                    )
                all_embeddings.append(vec)

    return all_embeddings
