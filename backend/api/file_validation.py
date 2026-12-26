"""Server-side file-content validation for uploaded images, PDFs and DOCX files.

The project environment does not include Pillow, a PDF parser, or an OOXML
parser, so this module uses only the Python standard library. Image validation
checks container structure, dimensions, checksums and (for PNG) the compressed
pixel-stream shape. PDF validation performs bounded structural checks. DOCX
validation inspects the ZIP package and required XML parts without extracting
the archive to disk.
"""

import io
import re
import stat
import struct
import zipfile
import zlib
import xml.etree.ElementTree as ET


class InvalidFileContent(Exception):
    """Raised internally when uploaded content fails validation."""


MAX_IMAGE_DIMENSION = 8192
MAX_IMAGE_PIXELS = 20_000_000
MAX_PNG_DECODED_BYTES = 96 * 1024 * 1024

MAX_DOCX_ENTRIES = 512
MAX_DOCX_TOTAL_UNCOMPRESSED_BYTES = 50 * 1024 * 1024
MAX_DOCX_ENTRY_BYTES = 20 * 1024 * 1024
MAX_CONTENT_TYPES_BYTES = 1024 * 1024

PNG_SIGNATURE = b'\x89PNG\r\n\x1a\n'
JPEG_SOF_MARKERS = {
    0xC0, 0xC1, 0xC2, 0xC3,
    0xC5, 0xC6, 0xC7,
    0xC9, 0xCA, 0xCB,
    0xCD, 0xCE, 0xCF,
}

DOCX_MAIN_CONTENT_TYPE = (
    'application/vnd.openxmlformats-officedocument.'
    'wordprocessingml.document.main+xml'
)
DOCX_DOCUMENT_NAMESPACES = {
    'http://schemas.openxmlformats.org/wordprocessingml/2006/main',
    'http://purl.oclc.org/ooxml/wordprocessingml/main',
}

PDF_ACTIVE_CONTENT_PATTERNS = tuple(
    re.compile(pattern)
    for pattern in (
        rb'/JavaScript\b',
        rb'/JS\b',
        rb'/Launch\b',
        rb'/EmbeddedFile\b',
        rb'/RichMedia\b',
        rb'/XFA\b',
        rb'/OpenAction\b',
    )
)


def _validate_dimensions(width, height):
    if (
        width <= 0
        or height <= 0
        or width > MAX_IMAGE_DIMENSION
        or height > MAX_IMAGE_DIMENSION
        or width * height > MAX_IMAGE_PIXELS
    ):
        raise InvalidFileContent('Image dimensions exceed the allowed limit.')


def validate_image_content(data, extension):
    """Validate an image's actual container and extension agreement."""
    if not data:
        raise InvalidFileContent('Empty image file.')

    compressed_extension = extension.lower()
    if compressed_extension == '.png':
        expected_format = 'png'
    elif compressed_extension in ('.jpg', '.jpeg'):
        expected_format = 'jpeg'
    elif compressed_extension == '.webp':
        expected_format = 'webp'
    else:
        raise InvalidFileContent('Unsupported image extension.')

    detected_format = _detect_image_format(data)
    if detected_format is None or detected_format != expected_format:
        raise InvalidFileContent('Image content does not match extension.')

    if detected_format == 'png':
        _validate_png(data)
    elif detected_format == 'jpeg':
        _validate_jpeg(data)
    else:
        _validate_webp(data)


def _detect_image_format(data):
    if data.startswith(PNG_SIGNATURE):
        return 'png'
    if data.startswith(b'\xff\xd8\xff'):
        return 'jpeg'
    if (
        len(data) >= 12
        and data[:4] == b'RIFF'
        and data[8:12] == b'WEBP'
    ):
        return 'webp'
    return None


def _png_chunk(chunk_type, payload):
    crc = zlib.crc32(chunk_type)
    crc = zlib.crc32(payload, crc) & 0xFFFFFFFF
    return (
        struct.pack('>I', len(payload))
        + chunk_type
        + payload
        + struct.pack('>I', crc)
    )


def _validate_png(data):
    if not data.startswith(PNG_SIGNATURE):
        raise InvalidFileContent('Invalid PNG signature.')

    position = len(PNG_SIGNATURE)
    ihdr = None
    idat_parts = []
    idat_state = 0
    seen_plte = False
    seen_iend = False
    chunk_index = 0

    while position < len(data):
        if seen_iend:
            raise InvalidFileContent('Trailing data after PNG IEND.')
        if len(data) - position < 12:
            raise InvalidFileContent('Truncated PNG chunk.')

        length = struct.unpack('>I', data[position:position + 4])[0]
        if length > 0x7FFFFFFF:
            raise InvalidFileContent('Invalid PNG chunk length.')
        chunk_type = data[position + 4:position + 8]
        if len(chunk_type) != 4 or not all(
            65 <= byte <= 90 or 97 <= byte <= 122 for byte in chunk_type
        ):
            raise InvalidFileContent('Invalid PNG chunk type.')

        chunk_end = position + 12 + length
        if chunk_end > len(data):
            raise InvalidFileContent('Truncated PNG chunk payload.')

        payload = data[position + 8:position + 8 + length]
        stored_crc = struct.unpack(
            '>I', data[position + 8 + length:chunk_end]
        )[0]
        computed_crc = zlib.crc32(payload, zlib.crc32(chunk_type)) & 0xFFFFFFFF
        if stored_crc != computed_crc:
            raise InvalidFileContent('Invalid PNG chunk checksum.')

        if chunk_index == 0 and chunk_type != b'IHDR':
            raise InvalidFileContent('PNG must begin with IHDR.')

        if chunk_type == b'IHDR':
            if ihdr is not None or chunk_index != 0 or length != 13:
                raise InvalidFileContent('Invalid PNG IHDR chunk.')
            (
                width,
                height,
                bit_depth,
                color_type,
                compression,
                filter_method,
                interlace,
            ) = struct.unpack('>IIBBBBB', payload)
            _validate_dimensions(width, height)
            allowed_depths = {
                0: {1, 2, 4, 8, 16},
                2: {8, 16},
                3: {1, 2, 4, 8},
                4: {8, 16},
                6: {8, 16},
            }
            if (
                color_type not in allowed_depths
                or bit_depth not in allowed_depths[color_type]
                or compression != 0
                or filter_method != 0
                or interlace not in (0, 1)
            ):
                raise InvalidFileContent('Invalid PNG header fields.')
            ihdr = (
                width,
                height,
                bit_depth,
                color_type,
                interlace,
            )
        elif chunk_type == b'PLTE':
            if (
                ihdr is None
                or seen_plte
                or seen_iend
                or idat_state != 0
                or length == 0
                or length % 3 != 0
                or length > 768
            ):
                raise InvalidFileContent('Invalid PNG palette chunk.')
            seen_plte = True
        elif chunk_type == b'IDAT':
            if ihdr is None or idat_state == 2:
                raise InvalidFileContent('Invalid PNG image-data ordering.')
            if ihdr[3] == 3 and not seen_plte:
                raise InvalidFileContent('Indexed PNG is missing a palette.')
            idat_state = 1
            idat_parts.append(payload)
        elif chunk_type == b'IEND':
            if length != 0 or not idat_parts:
                raise InvalidFileContent('Invalid PNG IEND chunk.')
            if ihdr[3] == 3 and not seen_plte:
                raise InvalidFileContent('Indexed PNG is missing a palette.')
            seen_iend = True
        else:
            if chunk_type[0] & 0x20 == 0:
                raise InvalidFileContent('Unsupported critical PNG chunk.')
            if idat_state == 1:
                idat_state = 2

        position = chunk_end
        chunk_index += 1
        if seen_iend:
            if position != len(data):
                raise InvalidFileContent('Trailing data after PNG IEND.')
            break

    if ihdr is None or not idat_parts or not seen_iend:
        raise InvalidFileContent('Incomplete PNG file.')

    _validate_png_pixel_stream(b''.join(idat_parts), ihdr)


def _png_expected_decoded_bytes(width, height, bit_depth, color_type, interlace):
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    bits_per_pixel = channels * bit_depth

    def row_size(row_width):
        return (row_width * bits_per_pixel + 7) // 8

    if interlace == 0:
        return height * (1 + row_size(width))

    passes = (
        (0, 0, 8, 8),
        (4, 0, 8, 8),
        (0, 4, 4, 8),
        (2, 0, 4, 4),
        (0, 2, 2, 4),
        (1, 0, 2, 2),
        (0, 1, 1, 2),
    )
    total = 0
    for x_start, y_start, x_step, y_step in passes:
        if width <= x_start or height <= y_start:
            continue
        pass_width = (width - x_start + x_step - 1) // x_step
        pass_height = (height - y_start + y_step - 1) // y_step
        total += pass_height * (1 + row_size(pass_width))
    return total


def _validate_png_pixel_stream(compressed, ihdr):
    width, height, bit_depth, color_type, interlace = ihdr
    expected = _png_expected_decoded_bytes(
        width,
        height,
        bit_depth,
        color_type,
        interlace,
    )
    if expected <= 0 or expected > MAX_PNG_DECODED_BYTES:
        raise InvalidFileContent('PNG decoded image size exceeds the limit.')
    if not compressed:
        raise InvalidFileContent('PNG has no compressed image data.')

    try:
        decompressor = zlib.decompressobj()
        total = 0
        ended = False
        chunk_size = 65536
        output_limit = 1024 * 1024

        for offset in range(0, len(compressed), chunk_size):
            chunk = compressed[offset:offset + chunk_size]
            while chunk:
                before = len(chunk)
                output = decompressor.decompress(chunk, output_limit)
                total += len(output)
                if total > expected:
                    raise InvalidFileContent('PNG image data expands beyond its header.')
                chunk = decompressor.unconsumed_tail
                if decompressor.eof:
                    if (
                        decompressor.unused_data
                        or chunk
                        or offset + chunk_size < len(compressed)
                    ):
                        raise InvalidFileContent('Trailing PNG compressed data.')
                    ended = True
                    break
                if len(chunk) >= before and not output:
                    raise InvalidFileContent('PNG image data made no progress.')
            if ended:
                break

        if not ended:
            output = decompressor.flush()
            total += len(output)
            if total > expected:
                raise InvalidFileContent('PNG image data expands beyond its header.')
            if not decompressor.eof:
                raise InvalidFileContent('Truncated PNG compressed image data.')

        if total != expected:
            raise InvalidFileContent('PNG image data length does not match header.')
    except InvalidFileContent:
        raise
    except zlib.error:
        raise InvalidFileContent('Corrupted PNG compressed image data.') from None


def _validate_jpeg(data):
    if len(data) < 4 or not data.startswith(b'\xff\xd8\xff'):
        raise InvalidFileContent('Invalid JPEG signature.')

    position = 2
    saw_sof = False
    saw_sos = False

    while position < len(data):
        if data[position] != 0xFF:
            raise InvalidFileContent('Invalid JPEG marker.')
        while position < len(data) and data[position] == 0xFF:
            position += 1
        if position >= len(data):
            raise InvalidFileContent('Truncated JPEG marker.')

        marker = data[position]
        position += 1

        if marker == 0xD9:
            if position != len(data):
                raise InvalidFileContent('Trailing data after JPEG EOI.')
            if not saw_sof or not saw_sos:
                raise InvalidFileContent('JPEG is missing required image data.')
            return
        if marker in (0x00, 0xD8):
            raise InvalidFileContent('Invalid JPEG marker sequence.')
        if marker == 0x01:
            continue
        if 0xD0 <= marker <= 0xD7:
            raise InvalidFileContent('Unexpected JPEG restart marker.')

        if position + 2 > len(data):
            raise InvalidFileContent('Truncated JPEG segment length.')
        segment_length = int.from_bytes(data[position:position + 2], 'big')
        position += 2
        if segment_length < 2:
            raise InvalidFileContent('Invalid JPEG segment length.')
        segment_end = position + segment_length - 2
        if segment_end > len(data):
            raise InvalidFileContent('Truncated JPEG segment.')

        payload = data[position:segment_end]
        if marker in JPEG_SOF_MARKERS:
            if saw_sof or len(payload) < 6:
                raise InvalidFileContent('Invalid JPEG frame header.')
            precision = payload[0]
            height = int.from_bytes(payload[1:3], 'big')
            width = int.from_bytes(payload[3:5], 'big')
            components = payload[5]
            if precision not in (8, 12, 16):
                raise InvalidFileContent('Invalid JPEG sample precision.')
            _validate_dimensions(width, height)
            if components < 1 or components > 4:
                raise InvalidFileContent('Invalid JPEG component count.')
            if len(payload) != 6 + 3 * components:
                raise InvalidFileContent('Malformed JPEG frame header.')
            saw_sof = True
            position = segment_end
            continue

        if marker == 0xDA:
            if not saw_sof or not payload:
                raise InvalidFileContent('JPEG scan appears before frame header.')
            components = payload[0]
            if components < 1 or components > 4:
                raise InvalidFileContent('Invalid JPEG scan component count.')
            if len(payload) != 1 + 2 * components + 3:
                raise InvalidFileContent('Malformed JPEG scan header.')
            saw_sos = True
            position = segment_end
            while position < len(data):
                byte = data[position]
                if byte != 0xFF:
                    position += 1
                    continue
                if position + 1 >= len(data):
                    raise InvalidFileContent('Truncated JPEG scan data.')
                following = data[position + 1]
                if following == 0x00 or 0xD0 <= following <= 0xD7:
                    position += 2
                    continue
                if following == 0xFF:
                    position += 1
                    continue
                break
            if position >= len(data):
                raise InvalidFileContent('Truncated JPEG scan data.')
            continue

        position = segment_end

    raise InvalidFileContent('JPEG is missing an end-of-image marker.')


def _parse_webp_image_chunk(fourcc, payload):
    if fourcc == b'VP8 ':
        if len(payload) < 10:
            raise InvalidFileContent('Truncated WEBP lossy frame.')
        frame_tag = int.from_bytes(payload[0:3], 'little')
        if frame_tag & 1:
            raise InvalidFileContent('WEBP lossy frame is not a key frame.')
        if payload[3:6] != b'\x9d\x01\x2a':
            raise InvalidFileContent('Invalid WEBP lossy start code.')
        width = int.from_bytes(payload[6:8], 'little') & 0x3FFF
        height = int.from_bytes(payload[8:10], 'little') & 0x3FFF
        _validate_dimensions(width, height)
        return width, height

    if fourcc == b'VP8L':
        if len(payload) < 5 or payload[0] != 0x2F:
            raise InvalidFileContent('Invalid WEBP lossless header.')
        bits = int.from_bytes(payload[1:5], 'little')
        width = (bits & 0x3FFF) + 1
        height = ((bits >> 14) & 0x3FFF) + 1
        _validate_dimensions(width, height)
        return width, height

    raise InvalidFileContent('Unsupported WEBP image chunk.')


def _webp_nested_has_image(payload):
    position = 0
    found_image = False
    while position < len(payload):
        if len(payload) - position < 8:
            return False
        fourcc = payload[position:position + 4]
        size = int.from_bytes(payload[position + 4:position + 8], 'little')
        data_start = position + 8
        data_end = data_start + size
        if data_end > len(payload):
            return False
        if size & 1:
            if data_end >= len(payload) or payload[data_end] != 0:
                return False
            next_position = data_end + 1
        else:
            next_position = data_end
        if fourcc in (b'VP8 ', b'VP8L'):
            found_image = True
        elif fourcc != b'ALPH':
            return False
        position = next_position
    return found_image and position == len(payload)


def _validate_webp(data):
    if (
        len(data) < 12
        or data[:4] != b'RIFF'
        or data[8:12] != b'WEBP'
    ):
        raise InvalidFileContent('Invalid WEBP container.')

    riff_size = int.from_bytes(data[4:8], 'little')
    if riff_size + 8 != len(data):
        raise InvalidFileContent('WEBP container size mismatch.')

    position = 12
    chunks = []
    canvas = None
    vp8x_flags = 0
    top_level_image_chunks = 0
    animation_frames = 0

    while position < len(data):
        if len(data) - position < 8:
            raise InvalidFileContent('Truncated WEBP chunk header.')
        fourcc = data[position:position + 4]
        size = int.from_bytes(data[position + 4:position + 8], 'little')
        data_start = position + 8
        data_end = data_start + size
        if data_end > len(data):
            raise InvalidFileContent('Truncated WEBP chunk payload.')
        padded_end = data_end + (size & 1)
        if padded_end > len(data):
            raise InvalidFileContent('Missing WEBP chunk padding.')
        if size & 1 and data[data_end] != 0:
            raise InvalidFileContent('Invalid WEBP chunk padding.')
        payload = data[data_start:data_end]
        chunk_index = len(chunks)
        chunks.append(fourcc)

        if fourcc == b'VP8X':
            if chunk_index != 0 or size != 10:
                raise InvalidFileContent('Invalid WEBP extended header.')
            vp8x_flags = payload[0]
            if vp8x_flags & 0xC1:
                raise InvalidFileContent('Invalid WEBP extended header flags.')
            width = 1 + int.from_bytes(payload[4:7], 'little')
            height = 1 + int.from_bytes(payload[7:10], 'little')
            _validate_dimensions(width, height)
            canvas = (width, height)
        elif fourcc in (b'VP8 ', b'VP8L'):
            if vp8x_flags & 0x02:
                raise InvalidFileContent('Unexpected top-level frame in animated WEBP.')
            width, height = _parse_webp_image_chunk(fourcc, payload)
            if canvas is not None and canvas != (width, height):
                raise InvalidFileContent('WEBP frame does not match canvas size.')
            if canvas is None:
                canvas = (width, height)
            top_level_image_chunks += 1
        elif fourcc == b'ANMF':
            if not (vp8x_flags & 0x02) or len(payload) < 16:
                raise InvalidFileContent('Invalid WEBP animation frame.')
            width = 1 + int.from_bytes(payload[6:9], 'little')
            height = 1 + int.from_bytes(payload[9:12], 'little')
            _validate_dimensions(width, height)
            if canvas is None or width > canvas[0] or height > canvas[1]:
                raise InvalidFileContent('WEBP animation frame exceeds canvas.')
            if not _webp_nested_has_image(payload[16:]):
                raise InvalidFileContent('WEBP animation frame has no image data.')
            animation_frames += 1
        elif fourcc == b'ANIM':
            if not (vp8x_flags & 0x02) or size < 6:
                raise InvalidFileContent('Invalid WEBP animation header.')
        elif fourcc in (b'ALPH', b'ICCP', b'EXIF', b'XMP '):
            pass
        else:
            raise InvalidFileContent('Unsupported WEBP chunk.')

        position = padded_end

    if position != len(data) or canvas is None:
        raise InvalidFileContent('Incomplete WEBP file.')
    if vp8x_flags & 0x02:
        if animation_frames == 0:
            raise InvalidFileContent('Animated WEBP has no frames.')
    elif top_level_image_chunks != 1:
        raise InvalidFileContent('WEBP must contain exactly one image payload.')


def validate_pdf_content(data):
    """Perform bounded structural validation of a PDF without executing it."""
    if not data or not re.match(rb'%PDF-[12]\.\d', data[:8]):
        raise InvalidFileContent('Invalid PDF header.')

    eof_index = data.rfind(b'%%EOF')
    if eof_index == -1 or data[eof_index + 5:].strip():
        raise InvalidFileContent('PDF is missing a clean EOF marker.')

    startxref_index = data.rfind(b'startxref', 0, eof_index)
    if startxref_index == -1:
        raise InvalidFileContent('PDF is missing startxref.')
    match = re.match(rb'startxref\s+(\d+)\s*', data[startxref_index:eof_index])
    if not match:
        raise InvalidFileContent('PDF startxref is malformed.')

    xref_offset = int(match.group(1))
    if xref_offset <= 0 or xref_offset >= len(data):
        raise InvalidFileContent('PDF xref offset is out of range.')

    xref_region = data[xref_offset:eof_index]
    if xref_region.startswith(b'xref'):
        if b'trailer' not in xref_region:
            raise InvalidFileContent('PDF xref table has no trailer.')
        if not re.search(rb'\b\d{10}\s+\d{5}\s+[nf]\b', xref_region):
            raise InvalidFileContent('PDF xref table has no valid entries.')
    else:
        xref_stream_head = data[xref_offset:xref_offset + 65536]
        if not re.match(rb'\d+\s+\d+\s+obj\b', xref_stream_head):
            raise InvalidFileContent('PDF startxref does not point to xref data.')
        if not re.search(rb'/Type\s*/XRef\b', xref_stream_head):
            raise InvalidFileContent('PDF xref stream type is missing.')
        if (
            b'stream' not in xref_stream_head
            or b'endstream' not in xref_stream_head
        ):
            raise InvalidFileContent('PDF xref stream is malformed.')

    if not re.search(rb'\b\d+\s+\d+\s+obj\b', data) or b'endobj' not in data:
        raise InvalidFileContent('PDF contains no indirect objects.')
    if not re.search(rb'/Root\b', data):
        raise InvalidFileContent('PDF has no document catalog reference.')
    if re.search(rb'/Encrypt\b', data):
        raise InvalidFileContent('Encrypted PDFs are not accepted.')
    for pattern in PDF_ACTIVE_CONTENT_PATTERNS:
        if pattern.search(data):
            raise InvalidFileContent('PDF contains active embedded content.')


def _validate_docx_entry_name(name):
    if (
        not name
        or '\x00' in name
        or '\\' in name
        or ':' in name
        or name.startswith('/')
    ):
        raise InvalidFileContent('Invalid DOCX archive entry name.')

    candidate = name[:-1] if name.endswith('/') else name
    if not candidate:
        raise InvalidFileContent('Invalid DOCX archive entry name.')
    for part in candidate.split('/'):
        if part in ('', '.', '..'):
            raise InvalidFileContent('Unsafe DOCX archive entry path.')


def _validate_docx_archive_info(info):
    _validate_docx_entry_name(info.filename)
    if info.flag_bits & 0x1:
        raise InvalidFileContent('Encrypted DOCX archive entries are not accepted.')
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise InvalidFileContent('Unsupported DOCX archive compression method.')
    if info.file_size < 0 or info.file_size > MAX_DOCX_ENTRY_BYTES:
        raise InvalidFileContent('DOCX archive entry exceeds the size limit.')
    if info.compress_size < 0:
        raise InvalidFileContent('Invalid DOCX archive entry size.')
    if info.compress_size == 0:
        if info.file_size != 0:
            raise InvalidFileContent('Invalid DOCX archive entry size.')

    mode = info.external_attr >> 16
    if mode:
        file_type = stat.S_IFMT(mode)
        if file_type == stat.S_IFLNK:
            raise InvalidFileContent('DOCX archive may not contain symlinks.')
        if file_type not in (0, stat.S_IFREG, stat.S_IFDIR):
            raise InvalidFileContent('DOCX archive contains an unsupported entry type.')

    folded_name = info.filename.casefold()
    suspicious_prefixes = (
        'word/vbaproject',
        'word/embeddings/',
        'word/activex/',
        'word/macros/',
    )
    if folded_name.startswith(suspicious_prefixes) or 'vbaproject.bin' in folded_name:
        raise InvalidFileContent('DOCX archive contains macros or embedded objects.')


def _read_docx_entry(archive, info, limit):
    if info.file_size > limit:
        raise InvalidFileContent('DOCX XML part exceeds the size limit.')
    try:
        with archive.open(info, 'r') as entry:
            data = entry.read(limit + 1)
    except Exception:
        raise InvalidFileContent('DOCX archive entry could not be read.') from None
    if len(data) > limit or len(data) != info.file_size:
        raise InvalidFileContent('DOCX archive entry size mismatch.')
    return data


def _parse_xml_safely(xml_bytes):
    if not xml_bytes or b'\x00' in xml_bytes:
        raise InvalidFileContent('Invalid DOCX XML encoding.')
    lowered = xml_bytes.lower()
    if b'<!doctype' in lowered or b'<!entity' in lowered:
        raise InvalidFileContent('DOCX XML may not contain DTDs or entities.')
    try:
        return ET.fromstring(xml_bytes)
    except Exception:
        raise InvalidFileContent('DOCX XML is malformed.') from None


def _split_xml_tag(tag):
    if not isinstance(tag, str) or not tag.startswith('{'):
        raise InvalidFileContent('DOCX XML element has no namespace.')
    try:
        namespace, local_name = tag[1:].split('}', 1)
    except ValueError:
        raise InvalidFileContent('Invalid DOCX XML element name.') from None
    return namespace, local_name


def _validate_docx_xml(content_types_xml, document_xml):
    content_types_root = _parse_xml_safely(content_types_xml)
    _, root_name = _split_xml_tag(content_types_root.tag)
    if root_name != 'Types':
        raise InvalidFileContent('Invalid DOCX content-types root.')

    main_content_type = None
    for element in content_types_root.iter():
        if not isinstance(element.tag, str):
            continue
        _, local_name = _split_xml_tag(element.tag)
        if local_name != 'Override':
            continue
        part_name = element.attrib.get('PartName', '')
        content_type = element.attrib.get('ContentType', '')
        lowered_type = content_type.lower()
        if 'macroenabled' in lowered_type or 'vbaproject' in lowered_type:
            raise InvalidFileContent('Macro-enabled DOCX content is not accepted.')
        if part_name.lower() == '/word/document.xml':
            main_content_type = lowered_type

    if main_content_type != DOCX_MAIN_CONTENT_TYPE:
        raise InvalidFileContent('DOCX main document content type is missing.')

    document_root = _parse_xml_safely(document_xml)
    document_namespace, document_name = _split_xml_tag(document_root.tag)
    if (
        document_name != 'document'
        or document_namespace not in DOCX_DOCUMENT_NAMESPACES
    ):
        raise InvalidFileContent('Invalid DOCX document part root.')


def validate_docx_content(data):
    """Validate a DOCX OOXML ZIP package without extracting it to disk."""
    if not data:
        raise InvalidFileContent('Empty DOCX file.')

    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if not infos or len(infos) > MAX_DOCX_ENTRIES:
                raise InvalidFileContent('DOCX archive has too many entries.')

            total_uncompressed = 0
            entries_by_name = {}
            seen_folded_names = set()
            for info in infos:
                _validate_docx_archive_info(info)
                total_uncompressed += info.file_size
                if total_uncompressed > MAX_DOCX_TOTAL_UNCOMPRESSED_BYTES:
                    raise InvalidFileContent('DOCX archive expands beyond the limit.')
                folded_name = info.filename.casefold()
                if folded_name in seen_folded_names:
                    raise InvalidFileContent('DOCX archive has duplicate entries.')
                seen_folded_names.add(folded_name)
                entries_by_name[folded_name] = info

            content_types_info = entries_by_name.get('[content_types].xml')
            document_info = entries_by_name.get('word/document.xml')
            if content_types_info is None or document_info is None:
                raise InvalidFileContent('DOCX package is missing required parts.')

            content_types_xml = _read_docx_entry(
                archive,
                content_types_info,
                MAX_CONTENT_TYPES_BYTES,
            )
            document_xml = _read_docx_entry(
                archive,
                document_info,
                MAX_DOCX_ENTRY_BYTES,
            )
            _validate_docx_xml(content_types_xml, document_xml)
    except InvalidFileContent:
        raise
    except Exception:
        raise InvalidFileContent('Malformed DOCX archive.') from None
