import csv
import io

from app.parsing.encoding import decode_bytes

TRUE_VALUES = {"1", "نعم", "yes", "true", "✓", "✔", "x"}


class CsvParser:
    """Turns each CSV row into one self-describing chunk: 'header: value | ...'."""

    extensions = (".csv",)
    unit = "صف"

    def parse(self, data: bytes) -> list[str]:
        text = decode_bytes(data)
        first_line = text.split("\n", 1)[0]
        delimiter = max(",;\t", key=first_line.count)
        rows = [
            [cell.strip() for cell in row]
            for row in csv.reader(io.StringIO(text), delimiter=delimiter)
        ]
        rows = [r for r in rows if any(r)]
        if len(rows) < 2:
            return []

        width = max(len(r) for r in rows)
        header = rows[0] + [""] * (width - len(rows[0]))
        header = [h or f"عمود {i + 1}" for i, h in enumerate(header)]
        body = rows[1:]
        flag_cols = self._flag_columns(body, width)

        chunks = []
        for r in body:
            parts = []
            for i in range(min(len(r), width)):
                if not r[i]:
                    continue
                value = "نعم" if i in flag_cols else r[i]
                parts.append(f"{header[i]}: {value}")
            if parts:
                chunks.append(" | ".join(parts))
        return chunks

    @staticmethod
    def _flag_columns(body: list[list[str]], width: int) -> set[int]:
        flags = set()
        for i in range(width):
            vals = [r[i] for r in body if i < len(r) and r[i]]
            if vals and all(v.lower() in TRUE_VALUES for v in vals):
                flags.add(i)
        return flags
