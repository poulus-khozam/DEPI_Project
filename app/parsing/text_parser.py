from app.parsing.chunker import TextChunker
from app.parsing.encoding import decode_bytes


class TextParser:
    extensions = (".txt", ".md")
    unit = "مقطع"

    def __init__(self, chunker: TextChunker) -> None:
        self._chunker = chunker

    def parse(self, data: bytes) -> list[str]:
        text = decode_bytes(data)
        return self._chunker.split(text) if text.strip() else []
