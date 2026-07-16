from __future__ import annotations

import contextlib
import hashlib
import io
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import median
from typing import Iterable

import fitz


NUMBERED_HEADING_RE = re.compile(r"^(?P<num>\d+(?:\.\d+){0,5})(?P<sep>[\.)]?)\s+(?P<title>\S.+)$")
APPENDIX_RE = re.compile(r"^(appendix|chapter|section)\s+([A-Z0-9]+)\b", re.IGNORECASE)
BULLET_RE = re.compile(r"^(?:[•●▪◦\-–—]|\([a-zA-Z0-9]+\))\s+")
NUMBERED_LIST_RE = re.compile(r"^\d+[\.)]\s+")
CAPTION_RE = re.compile(r"^(figure|fig\.|table)\s+\d+", re.IGNORECASE)


@dataclass(slots=True)
class ExtractedLine:
    text: str
    page_no: int
    y0: float = 0.0
    y1: float = 0.0
    page_height: float = 1000.0
    font_size: float = 10.0
    bold: bool = False
    source: str = "pdf-text"


@dataclass(slots=True)
class ParsedNode:
    temp_id: str
    parent_temp_id: str | None
    heading: str
    normalized_heading: str
    level: int
    body_text: str
    content_hash: str
    path_key: str
    occurrence_index: int
    position: int
    page_start: int | None
    page_end: int | None
    extraction_method: str

    @property
    def full_text(self) -> str:
        return f"{self.heading}\n{self.body_text}".strip()


@dataclass(slots=True)
class ParseResult:
    nodes: list[ParsedNode]
    report: dict = field(default_factory=dict)


def normalize_whitespace(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def normalize_heading(value: str) -> str:
    value = NUMBERED_HEADING_RE.sub(lambda m: m.group("title"), value.strip())
    value = re.sub(r"[^a-z0-9]+", " ", value.lower())
    return normalize_whitespace(value)


def hash_content(heading: str, body_text: str) -> str:
    canonical = f"{normalize_whitespace(heading)}\n{normalize_whitespace(body_text)}"
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class CT200Parser:
    """Hybrid PDF text/OCR parser tuned for technical manuals.

    It deliberately emits warnings for uncertain hierarchy decisions instead of silently
    pretending the extraction is perfect.
    """

    def __init__(self, *, ocr_enabled: bool = True, ocr_min_text_chars: int = 80):
        self.ocr_enabled = ocr_enabled
        self.ocr_min_text_chars = ocr_min_text_chars

    def parse_pdf(self, pdf_bytes: bytes) -> ParseResult:
        document = fitz.open(stream=pdf_bytes, filetype="pdf")
        lines: list[ExtractedLine] = []
        warnings: list[str] = []
        page_methods: dict[int, str] = {}
        image_count = 0

        for page_index, page in enumerate(document):
            page_no = page_index + 1
            image_count += len(page.get_images(full=True))
            page_lines = self._extract_pdf_lines(page, page_no)
            text_chars = sum(len(line.text) for line in page_lines)
            if text_chars < self.ocr_min_text_chars and self.ocr_enabled:
                ocr_lines, ocr_warning = self._extract_ocr_lines(page, page_no)
                if ocr_lines:
                    page_lines = ocr_lines
                    page_methods[page_no] = "ocr"
                else:
                    page_methods[page_no] = "pdf-text-low-confidence"
                    if ocr_warning:
                        warnings.append(ocr_warning)
            else:
                page_methods[page_no] = "pdf-text"
            lines.extend(page_lines)

        filtered, removed_headers = self._remove_repeated_headers_and_footers(lines, len(document))
        result = self.parse_lines(filtered)
        result.report.update(
            {
                "page_count": len(document),
                "input_line_count": len(lines),
                "retained_line_count": len(filtered),
                "removed_repeated_header_footer_lines": removed_headers,
                "page_extraction_methods": page_methods,
                "embedded_image_count": image_count,
                "warnings": [*warnings, *result.report.get("warnings", [])],
            }
        )
        return result

    def parse_lines(self, lines: Iterable[ExtractedLine]) -> ParseResult:
        source_lines = [line for line in lines if normalize_whitespace(line.text)]
        if not source_lines:
            return ParseResult(nodes=[], report={"warnings": ["No extractable text was found."], "coverage_ratio": 0.0})

        source_lines = self._merge_wrapped_headings(source_lines)
        font_sizes = [line.font_size for line in source_lines if len(line.text) > 35 and not line.bold]
        body_font = median(font_sizes) if font_sizes else median([line.font_size for line in source_lines])

        nodes_raw: list[dict] = []
        stack: list[dict] = []
        sibling_counts: dict[str | None, Counter[str]] = defaultdict(Counter)
        warnings: list[str] = []
        consumed_body_lines = 0
        front_matter: list[ExtractedLine] = []

        for line in source_lines:
            candidate = self._classify_heading(line, body_font)
            if candidate is None:
                if stack:
                    stack[-1]["body_lines"].append(line)
                    stack[-1]["page_end"] = line.page_no
                    consumed_body_lines += 1
                else:
                    front_matter.append(line)
                continue

            heading, proposed_level = candidate
            if stack and proposed_level > stack[-1]["level"] + 1:
                warnings.append(
                    f"Hierarchy jump at page {line.page_no}: '{heading}' was level {proposed_level}; "
                    f"normalized to level {stack[-1]['level'] + 1}."
                )
                proposed_level = stack[-1]["level"] + 1

            while stack and stack[-1]["level"] >= proposed_level:
                stack.pop()

            parent = stack[-1] if stack else None
            parent_temp_id = parent["temp_id"] if parent else None
            normalized = normalize_heading(heading)
            sibling_counts[parent_temp_id][normalized] += 1
            occurrence = sibling_counts[parent_temp_id][normalized]
            parent_path = parent["path_key"] if parent else ""
            path_component = f"{normalized}#{occurrence}"
            path_key = f"{parent_path}/{path_component}".strip("/")

            node = {
                "temp_id": f"n{len(nodes_raw) + 1}",
                "parent_temp_id": parent_temp_id,
                "heading": heading,
                "normalized_heading": normalized,
                "level": proposed_level,
                "body_lines": [],
                "path_key": path_key,
                "occurrence_index": occurrence,
                "position": len(nodes_raw) + 1,
                "page_start": line.page_no,
                "page_end": line.page_no,
                "extraction_method": line.source,
            }
            nodes_raw.append(node)
            stack.append(node)

        if front_matter:
            # Preserve text before the first recognized heading instead of dropping it.
            first = nodes_raw[0] if nodes_raw else None
            heading = "Document Front Matter"
            node = {
                "temp_id": "front-matter",
                "parent_temp_id": None,
                "heading": heading,
                "normalized_heading": normalize_heading(heading),
                "level": 1,
                "body_lines": front_matter,
                "path_key": "document front matter#1",
                "occurrence_index": 1,
                "position": 0,
                "page_start": front_matter[0].page_no,
                "page_end": front_matter[-1].page_no,
                "extraction_method": front_matter[0].source,
            }
            nodes_raw.insert(0, node)
            if first and first["level"] > 1:
                first["parent_temp_id"] = node["temp_id"]

        parsed: list[ParsedNode] = []
        for node in nodes_raw:
            body = self._assemble_body(node["body_lines"])
            parsed.append(
                ParsedNode(
                    temp_id=node["temp_id"],
                    parent_temp_id=node["parent_temp_id"],
                    heading=node["heading"],
                    normalized_heading=node["normalized_heading"],
                    level=node["level"],
                    body_text=body,
                    content_hash=hash_content(node["heading"], body),
                    path_key=node["path_key"],
                    occurrence_index=node["occurrence_index"],
                    position=node["position"],
                    page_start=node["page_start"],
                    page_end=node["page_end"],
                    extraction_method=node["extraction_method"],
                )
            )

        duplicate_count = sum(1 for counter in sibling_counts.values() for count in counter.values() if count > 1)
        suspicious_empty = [node.heading for node in parsed if not node.body_text and node.level > 1]
        if duplicate_count:
            warnings.append(f"Detected {duplicate_count} duplicate sibling heading group(s); occurrence indexes keep them distinct.")
        if suspicious_empty:
            warnings.append(f"Detected {len(suspicious_empty)} empty subsection(s); inspect hierarchy manually.")

        coverage = consumed_body_lines / max(1, len(source_lines))
        return ParseResult(
            nodes=parsed,
            report={
                "node_count": len(parsed),
                "body_font_estimate": round(body_font, 2),
                "coverage_ratio": round(coverage, 4),
                "warnings": warnings,
            },
        )

    def _extract_pdf_lines(self, page: fitz.Page, page_no: int) -> list[ExtractedLine]:
        page_dict = page.get_text("dict", sort=True)
        output: list[ExtractedLine] = []
        table_regions: list[tuple[float, float, float, float]] = []
        table_lines: list[ExtractedLine] = []
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                discovered = page.find_tables()
            for table in discovered.tables:
                table_regions.append(tuple(table.bbox))
                rows = table.extract()
                row_height = max(1.0, (table.bbox[3] - table.bbox[1]) / max(1, len(rows)))
                for row_index, row in enumerate(rows):
                    cells = [normalize_whitespace(cell or "") for cell in row]
                    if not any(cells):
                        continue
                    table_lines.append(
                        ExtractedLine(
                            text=" | ".join(cells),
                            page_no=page_no,
                            y0=table.bbox[1] + row_index * row_height,
                            y1=table.bbox[1] + (row_index + 1) * row_height,
                            page_height=page.rect.height,
                            font_size=8.0,
                            bold=row_index == 0,
                            source="pdf-table",
                        )
                    )
        except Exception:
            # Table detection is best-effort; ordinary text extraction remains available.
            table_regions = []
            table_lines = []
        for block in page_dict.get("blocks", []):
            if block.get("type") != 0:
                continue
            for raw_line in block.get("lines", []):
                spans = sorted(raw_line.get("spans", []), key=lambda span: span["bbox"][0])
                if not spans:
                    continue
                parts: list[str] = []
                previous_x1: float | None = None
                for span in spans:
                    text = span.get("text", "")
                    if not text:
                        continue
                    x0, _, x1, _ = span["bbox"]
                    if previous_x1 is not None:
                        gap = x0 - previous_x1
                        parts.append(" | " if gap > 42 else " ")
                    parts.append(text)
                    previous_x1 = x1
                text = normalize_whitespace("".join(parts).replace(" |  | ", " | "))
                if not text:
                    continue
                x0, y0, x1, y1 = raw_line["bbox"]
                center_x, center_y = (x0 + x1) / 2, (y0 + y1) / 2
                if any(tx0 <= center_x <= tx1 and ty0 <= center_y <= ty1 for tx0, ty0, tx1, ty1 in table_regions):
                    continue
                max_size = max(float(span.get("size", 10.0)) for span in spans)
                bold = any("bold" in span.get("font", "").lower() or int(span.get("flags", 0)) & 16 for span in spans)
                output.append(
                    ExtractedLine(
                        text=text,
                        page_no=page_no,
                        y0=y0,
                        y1=y1,
                        page_height=page.rect.height,
                        font_size=max_size,
                        bold=bold,
                        source="pdf-text",
                    )
                )
        output.extend(table_lines)
        try:
            for image_index, image in enumerate(page.get_image_info(xrefs=True), start=1):
                bbox = image.get("bbox")
                if not bbox:
                    continue
                x0, y0, x1, y1 = bbox
                output.append(
                    ExtractedLine(
                        text=f"[IMAGE page={page_no} index={image_index} xref={image.get('xref', 0)}]",
                        page_no=page_no,
                        y0=float(y0),
                        y1=float(y1),
                        page_height=page.rect.height,
                        font_size=8.0,
                        bold=False,
                        source="pdf-image",
                    )
                )
        except Exception:
            pass
        output.sort(key=lambda line: (line.y0, line.y1, line.text))
        return output

    def _extract_ocr_lines(self, page: fitz.Page, page_no: int) -> tuple[list[ExtractedLine], str | None]:
        try:
            import pytesseract
            from PIL import Image
        except ImportError:
            return [], f"Page {page_no} needed OCR, but pytesseract/Pillow are not installed."

        try:
            pix = page.get_pixmap(dpi=220, alpha=False)
            image = Image.open(io.BytesIO(pix.tobytes("png")))
            data = pytesseract.image_to_data(image, output_type=pytesseract.Output.DICT)
            grouped: dict[tuple[int, int, int], list[tuple[int, str, float, float, float, float]]] = defaultdict(list)
            count = len(data.get("text", []))
            for index in range(count):
                text = normalize_whitespace(data["text"][index])
                confidence = float(data["conf"][index]) if str(data["conf"][index]).strip() not in {"", "-1"} else -1
                if not text or confidence < 25:
                    continue
                key = (data["block_num"][index], data["par_num"][index], data["line_num"][index])
                grouped[key].append(
                    (
                        data["left"][index],
                        text,
                        data["top"][index],
                        data["top"][index] + data["height"][index],
                        data["width"][index],
                        confidence,
                    )
                )
            lines: list[ExtractedLine] = []
            for words in grouped.values():
                words.sort(key=lambda item: item[0])
                text = " ".join(item[1] for item in words)
                y0 = min(item[2] for item in words)
                y1 = max(item[3] for item in words)
                height = max(1.0, y1 - y0)
                inferred_size = max(8.0, min(24.0, height * 0.72))
                lines.append(
                    ExtractedLine(
                        text=text,
                        page_no=page_no,
                        y0=y0,
                        y1=y1,
                        page_height=float(image.height),
                        font_size=inferred_size,
                        bold=False,
                        source="ocr",
                    )
                )
            lines.sort(key=lambda line: (line.y0, line.text))
            return lines, None
        except Exception as exc:  # OCR is optional; extraction must expose failure.
            return [], f"OCR failed on page {page_no}: {exc}"

    def _remove_repeated_headers_and_footers(
        self, lines: list[ExtractedLine], page_count: int
    ) -> tuple[list[ExtractedLine], int]:
        if page_count < 2:
            return lines, 0
        edge_occurrences: Counter[str] = Counter()
        edge_pages: dict[str, set[int]] = defaultdict(set)
        for line in lines:
            in_header = line.y0 <= line.page_height * 0.12
            in_footer = line.y1 >= line.page_height * 0.90
            normalized = normalize_heading(line.text)
            if (in_header or in_footer) and normalized and len(normalized) <= 100:
                edge_occurrences[normalized] += 1
                edge_pages[normalized].add(line.page_no)
        threshold = max(2, int(page_count * 0.5 + 0.5))
        repeated = {text for text, pages in edge_pages.items() if len(pages) >= threshold}
        if not repeated:
            return lines, 0
        kept: list[ExtractedLine] = []
        removed = 0
        for line in lines:
            normalized = normalize_heading(line.text)
            at_edge = line.y0 <= line.page_height * 0.12 or line.y1 >= line.page_height * 0.90
            variable_page_number = bool(
                line.y1 >= line.page_height * 0.90
                and re.fullmatch(r"(?:page\s+)?\d+(?:\s+of\s+\d+)?", normalize_whitespace(line.text), re.IGNORECASE)
            )
            if at_edge and (normalized in repeated or variable_page_number):
                removed += 1
            else:
                kept.append(line)
        return kept, removed

    def _classify_heading(self, line: ExtractedLine, body_font: float) -> tuple[str, int] | None:
        text = normalize_whitespace(line.text)
        if not text or len(text) > 180 or BULLET_RE.match(text) or line.source in {"pdf-table", "pdf-image"}:
            return None
        numbered = NUMBERED_HEADING_RE.match(text)
        if numbered:
            number = numbered.group("num")
            separator = numbered.group("sep")
            title = numbered.group("title")
            # "1. Do X." is normally a list item; "1 Introduction" is normally a heading.
            if separator and "." not in number and title.endswith((".", ";")) and not (line.bold or line.font_size >= body_font * 1.08):
                return None
            if "." not in number and not (line.bold or line.font_size >= body_font * 1.08 or (not separator and len(text) <= 80)):
                return None
            return text, number.count(".") + 1
        if APPENDIX_RE.match(text):
            return text, 1
        if NUMBERED_LIST_RE.match(text):
            return None
        if CAPTION_RE.match(text):
            return None
        short = len(text) <= 95
        ends_sentence = text.endswith((".", ";", ":", "?", "!"))
        font_heading = line.font_size >= body_font * 1.20
        bold_heading = line.bold and short and not ends_sentence
        all_caps_heading = short and text.isupper() and len(text.split()) <= 10
        title_case_heading = short and not ends_sentence and sum(word[:1].isupper() for word in text.split()) >= max(2, len(text.split()) - 1)
        if font_heading or bold_heading or all_caps_heading or (line.font_size >= body_font * 1.1 and title_case_heading):
            return text, 1
        return None

    def _merge_wrapped_headings(self, lines: list[ExtractedLine]) -> list[ExtractedLine]:
        output: list[ExtractedLine] = []
        index = 0
        while index < len(lines):
            current = lines[index]
            if index + 1 < len(lines):
                nxt = lines[index + 1]
                numbered = NUMBERED_HEADING_RE.match(current.text)
                same_page = current.page_no == nxt.page_no
                close = -6.0 <= nxt.y0 - current.y1 <= max(12.0, current.font_size * 1.2)
                same_style = abs(current.font_size - nxt.font_size) <= 1.2 and current.bold == nxt.bold
                continuation_shape = len(current.text) < 100 and len(nxt.text) < 90 and not current.text.endswith((".", ";", ":"))
                next_not_structural = not NUMBERED_HEADING_RE.match(nxt.text) and not BULLET_RE.match(nxt.text)
                large_title_wrap = current.font_size >= 15 and nxt.font_size >= 15
                if (numbered or large_title_wrap) and same_page and close and same_style and continuation_shape and next_not_structural:
                    output.append(
                        ExtractedLine(
                            text=f"{current.text} {nxt.text}",
                            page_no=current.page_no,
                            y0=current.y0,
                            y1=nxt.y1,
                            page_height=current.page_height,
                            font_size=max(current.font_size, nxt.font_size),
                            bold=current.bold or nxt.bold,
                            source=current.source,
                        )
                    )
                    index += 2
                    continue
            output.append(current)
            index += 1
        return output

    def _assemble_body(self, lines: list[ExtractedLine]) -> str:
        if not lines:
            return ""
        paragraphs: list[str] = []
        current = ""
        previous_page = lines[0].page_no
        for line in lines:
            text = normalize_whitespace(line.text)
            if not text:
                continue
            special = BULLET_RE.match(text) or NUMBERED_LIST_RE.match(text) or " | " in text or CAPTION_RE.match(text) or text.startswith("[IMAGE ")
            if special:
                if current:
                    paragraphs.append(current.strip())
                    current = ""
                paragraphs.append(text)
            elif current.endswith("-") and text[:1].islower():
                current = current[:-1] + text
            elif line.page_no != previous_page or current.endswith((".", "?", "!", ":")):
                if current:
                    paragraphs.append(current.strip())
                current = text
            else:
                current = f"{current} {text}".strip()
            previous_page = line.page_no
        if current:
            paragraphs.append(current.strip())
        return "\n".join(paragraphs)
