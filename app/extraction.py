import io
import logging
import re
import subprocess
import time
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from zipfile import ZipFile

import fitz
from docx import Document
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from PIL import Image, ImageOps
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

log = logging.getLogger(__name__)


@dataclass
class Passage:
    location: int
    text: str
    heading: str = ''


class OCR:
    def __init__(self, language):
        self.language = language
        self.attempts = 0
        self.deadline = None
        self.failed = False

    def recognize(self, png):
        if self.deadline is None:
            self.deadline = time.monotonic() + 120
        remaining = self.deadline - time.monotonic()
        if self.attempts >= 50 or remaining <= 0:
            self.failed = True
            return ''
        self.attempts += 1
        try:
            result = subprocess.run(
                ['tesseract', 'stdin', 'stdout', '-l', self.language],
                input=png, capture_output=True, timeout=min(30, remaining), check=True,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            log.warning('OCR could not complete: %s', type(exc).__name__)
            self.failed = True
            return ''
        return result.stdout.decode('utf-8', errors='replace').strip()

    def office_image(self, content):
        try:
            with Image.open(io.BytesIO(content)) as source:
                if source.width < 200 or source.height < 100:
                    return ''
                if source.width * source.height > 25_000_000:
                    self.failed = True
                    return ''
                image = ImageOps.exif_transpose(source).convert('L')
                image.thumbnail((2400, 2400))
                png = io.BytesIO()
                image.save(png, format='PNG')
        except (OSError, ValueError, Image.DecompressionBombError):
            self.failed = True
            return ''
        return self.recognize(png.getvalue())

    def warning(self):
        if self.failed:
            return 'Some image text could not be processed by OCR'
        return None


def split_sections(lines, location):
    """Each line is its text and whether it introduces a new section."""
    heading = ''
    body = []
    for text, starts_section in lines:
        if starts_section:
            if body or heading:
                yield Passage(location, '\n'.join(body), heading)
            heading, body = text, []
        else:
            body.append(text)
    if body or heading:
        yield Passage(location, '\n'.join(body), heading)


def pdf_lines(page):
    blocks = page.get_text('dict', sort=True, flags=fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES)
    lines = []
    sizes = Counter()
    for block in blocks['blocks']:
        for line in block.get('lines', []):
            spans = line['spans']
            text = ''.join(span['text'] for span in spans).strip()
            if not text:
                continue
            size = max(round(span['size'], 1) for span in spans)
            bold = all(span['flags'] & fitz.TEXT_FONT_BOLD for span in spans if span['text'].strip())
            lines.append((text, size, bold))
            sizes[size] += len(text)
    body_size = sizes.most_common(1)[0][0] if sizes else 0
    return [(text, len(text) <= 150 and (size >= body_size * 1.2 or (bold and len(text) <= 100)))
            for text, size, bold in lines]


def ocr_page(page, ocr):
    # Bound the raster size even for unusually large PDF pages.
    scale = min(2.5, 2400 / max(1, page.rect.width, page.rect.height))
    image = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csGRAY)
    return ocr.recognize(image.tobytes('png'))


def extract_pdf(content, limit, ocr):
    passages = []
    blank = 0
    with fitz.open(stream=content, filetype='pdf') as pdf:
        if pdf.needs_pass:
            raise ValueError('Password-protected PDF is not supported')
        check_count(len(pdf), limit, 'pages')
        for number, page in enumerate(pdf, 1):
            lines = pdf_lines(page)
            if lines:
                passages.extend(split_sections(lines, number))
            elif page.get_image_info():
                text = ocr_page(page, ocr)
                if text:
                    passages.append(Passage(number, text))
                else:
                    blank += 1
            else:
                blank += 1
        if not passages:
            if ocr.failed:
                raise ValueError('No extractable text; PDF OCR failed or Tesseract is unavailable')
            raise ValueError('No extractable text; this PDF may require OCR')
        warning = None
        if blank:
            warning = 'Some PDF pages contain no extractable text'
            if ocr.failed:
                warning += '; OCR failed or Tesseract is unavailable'
        return passages, len(pdf), warning


def check_count(count, limit, label):
    if count > limit:
        raise ValueError(f'Document exceeds the limit of {limit} {label}')


def check_office_package(content, required_part):
    with ZipFile(io.BytesIO(content)) as archive:
        entries = archive.infolist()
        if len(entries) > 5000 or sum(entry.file_size for entry in entries) > 100 * 1024 * 1024:
            raise ValueError('Expanded Office document is too large')
        if required_part not in archive.namelist():
            raise ValueError('File contents do not match its Office extension')


def extract_docx(content, limit, ocr):
    check_office_package(content, 'word/document.xml')
    document = Document(io.BytesIO(content))
    lines = []
    for item in document.iter_inner_content():
        if isinstance(item, Paragraph):
            text = item.text.strip()
            if text:
                style = item.style.name if item.style else ''
                outline = item._element.xpath('./w:pPr/w:outlineLvl')
                lines.append((text, style in ('Title', 'Subtitle') or style.startswith('Heading ') or bool(outline)))
            for blip in item._element.xpath('.//a:blip'):
                image = item.part.related_parts.get(blip.get(qn('r:embed')))
                if image is not None:
                    recognized = ocr.office_image(image.blob)
                    if recognized:
                        lines.append((recognized, False))
        else:
            for row in item.rows:
                values = ' | '.join(cell.text.strip() for cell in row.cells).strip(' |')
                if values:
                    lines.append((values, False))
    passages = list(split_sections(lines, 1))
    check_count(len(passages), limit, 'sections')
    if not passages:
        raise ValueError('No extractable text in DOCX' + ('; check OCR availability' if ocr.failed else ''))
    for number, passage in enumerate(passages, 1):
        passage.location = number
    return passages, len(passages), ocr.warning()


def slide_text(shapes, title_id, ocr):
    for shape in shapes:
        if shape.shape_id == title_id:
            continue
        if shape.shape_type == MSO_SHAPE_TYPE.GROUP:
            yield from slide_text(shape.shapes, None, ocr)
        elif shape.has_text_frame:
            yield shape.text
        elif shape.has_table:
            yield from (' | '.join(cell.text for cell in row.cells) for row in shape.table.rows)
        elif shape.shape_type == MSO_SHAPE_TYPE.PICTURE:
            yield ocr.office_image(shape.image.blob)


def extract_pptx(content, limit, ocr):
    check_office_package(content, 'ppt/presentation.xml')
    slides = Presentation(io.BytesIO(content)).slides
    check_count(len(slides), limit, 'slides')
    passages = []
    for number, slide in enumerate(slides, 1):
        title = slide.shapes.title
        heading = title.text.strip() if title is not None else ''
        body = '\n'.join(text.strip() for text in slide_text(
            slide.shapes, title.shape_id if title is not None else None, ocr
        ) if text.strip())
        if heading or body:
            passages.append(Passage(number, body, heading))
    if not passages:
        raise ValueError('No extractable text in PPTX' + ('; check OCR availability' if ocr.failed else ''))
    warning = ocr.warning() or ('Some slides contain no extractable text' if len(passages) < len(slides) else None)
    return passages, len(slides), warning


def extract(extension, content, config):
    try:
        limit = config['max_document_pages']
        ocr = OCR(config['ocr_language'])
        if extension == '.pdf':
            return extract_pdf(content, limit, ocr)
        if extension == '.docx':
            return extract_docx(content, limit, ocr)
        return extract_pptx(content, limit, ocr)
    except ValueError:
        raise
    except (MemoryError, RecursionError):
        raise ValueError('Document is too complex to process') from None
    except Exception as exc:
        raise ValueError(f'Invalid or unreadable {extension[1:].upper()}') from exc


def chunk_passage(passage, size, overlap):
    # Reserve space for the heading on each continuation and leave room for body text.
    heading = ' '.join(passage.heading.split())
    if not passage.text:
        if heading:
            yield from chunk_passage(Passage(passage.location, heading), size, overlap)
        return
    prefix = f'{heading[:size // 3]}\n' if heading and size >= 6 else ''
    capacity = size - len(prefix)
    overlap = min(overlap, capacity // 2) if prefix else overlap
    text = passage.text.strip()
    start = 0
    boundaries = [match.end() for match in re.finditer(r'\s+', text)]
    while start < len(text):
        end = min(start + capacity, len(text))
        if end < len(text):
            boundary = bisect_right(boundaries, end) - 1
            if boundary >= 0 and boundaries[boundary] > start + max(capacity // 2, overlap):
                end = boundaries[boundary]
        chunk = text[start:end].strip()
        if chunk:
            yield prefix + chunk
        if end == len(text):
            break
        start = end - overlap
        # Begin an overlap at a word boundary where that still retains context.
        boundary = bisect_right(boundaries, start - 1)
        if boundary < len(boundaries) and boundaries[boundary] < end:
            start = boundaries[boundary]
