from app.domain.interfaces import DocumentParser


class ParserRegistry:
    """Picks a parser by file extension. Add a parser here to support a new format."""

    def __init__(self, parsers: list[DocumentParser]) -> None:
        self._parsers = parsers

    def for_filename(self, filename: str) -> DocumentParser | None:
        lower = filename.lower()
        for parser in self._parsers:
            if lower.endswith(parser.extensions):
                return parser
        return None

    @property
    def supported_extensions(self) -> list[str]:
        return [ext for p in self._parsers for ext in p.extensions]
