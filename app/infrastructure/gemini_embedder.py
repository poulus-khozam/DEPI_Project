from langchain_google_genai import GoogleGenerativeAIEmbeddings


class GeminiEmbedder:
    """Embedder adapter over Google's Gemini embedding model."""

    def __init__(self, model: str) -> None:
        self._embeddings = GoogleGenerativeAIEmbeddings(model=model)

    def embed_query(self, text: str) -> list[float]:
        return self._embeddings.embed_query(text)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return self._embeddings.embed_documents(texts)
