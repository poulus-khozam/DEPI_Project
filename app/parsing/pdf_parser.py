import io

from pypdf import PdfReader

from app.parsing.chunker import TextChunker


class PdfParser:
    extensions = (".pdf",)
    unit = "مقطع"

    def __init__(self, chunker: TextChunker) -> None:
        self._chunker = chunker

    def parse(self, data: bytes) -> list[str]:
        reader = PdfReader(io.BytesIO(data))
        text = "\n".join((page.extract_text() or "") for page in reader.pages)
        return self._chunker.split(text) if text.strip() else []
