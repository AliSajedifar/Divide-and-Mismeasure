import base64
import codecs
import hashlib


class Coordinates:
    """Exact codepoint-boundary maps; surrogate halves are deliberately absent."""
    def __init__(self, text, raw=None, encoding='utf-8'):
        self.text = text
        encoding = codecs.lookup(encoding).name
        bom = 0
        if raw is not None:
            for marker, codec in ((codecs.BOM_UTF8, 'utf-8'), (codecs.BOM_UTF16_LE, 'utf-16-le'), (codecs.BOM_UTF16_BE, 'utf-16-be')):
                if raw.startswith(marker):
                    bom, encoding = len(marker), codec
                    break
            if encoding == 'utf-8-sig':
                encoding = 'utf-8'
            if raw[bom:].decode(encoding) != text:
                raise ValueError('Captured decoded text differs from original bytes')
        self.u16_to_utf8, self.u16_to_original, self.utf8_to_u16, self.u16_to_cp = {}, {}, {}, {}
        u16, utf8, original = 0, 0, bom
        for i, char in enumerate(text):
            self.u16_to_utf8[u16], self.u16_to_original[u16], self.utf8_to_u16[utf8], self.u16_to_cp[u16] = utf8, original, u16, i
            u16 += len(char.encode('utf-16-le')) // 2
            utf8 += len(char.encode('utf-8'))
            original += len(char.encode(encoding))
        self.u16_to_utf8[u16], self.u16_to_original[u16], self.utf8_to_u16[utf8], self.u16_to_cp[u16] = utf8, original, u16, len(text)

    def slice_utf8(self, start, end):
        return self.text[self.u16_to_cp[self.utf8_to_u16[start]]:self.u16_to_cp[self.utf8_to_u16[end]]]


def captured(file, language):
    encoded = file['bytes_base64'] if language == 'python' else file['content_base64'] if language == 'go' else file['original_content_base64']
    raw = base64.b64decode(encoded, validate=True)
    expected = file.get('sha256', file.get('original_hash'))
    if isinstance(expected, dict):
        expected = expected.get('value', expected.get('sha256'))
    if expected and hashlib.sha256(raw).hexdigest() != expected:
        raise ValueError('Captured source digest mismatch')
    size = file.get('byte_length', file.get('original_byte_length'))
    if size is not None and len(raw) != size:
        raise ValueError('Captured source byte length mismatch')
    return raw


def coalesce(parts):
    result = []
    for start, end in parts:
        if start >= end:
            raise ValueError('Invalid physical segment')
        if result and result[-1][1] == start:
            result[-1] = (result[-1][0], end)
        else:
            result.append((start, end))
    return tuple(result)


class AuthoredMappingLoss(ValueError):
    """A scanned identifier contains authored text that cannot be kept intact."""


def map_token(start, end, segments, coordinates):
    """Return an authored range, skip wholly synthetic text, or expose loss."""
    if start >= end:
        raise ValueError('Invalid lexical token range')
    overlaps = []
    cursor, complete = start, True
    for seg in segments:
        a, b = max(start, seg['virtual_start_utf16']), min(end, seg['virtual_end_utf16'])
        if a >= b:
            continue
        overlaps.append((seg, a, b))
        if a != cursor:
            complete = False
        cursor = b
    complete = complete and cursor == end
    if not any(seg['kind'] == 'SOURCE' for seg, _, _ in overlaps):
        if complete and all(seg['kind'] == 'SYNTHETIC' for seg, _, _ in overlaps):
            return None
        raise ValueError('Token has no usable source-map coverage')
    if any(seg['kind'] != 'SOURCE' for seg, _, _ in overlaps):
        raise AuthoredMappingLoss('mixed_source_synthetic')
    if not complete:
        raise AuthoredMappingLoss('incomplete_source_coverage')
    parts = []
    try:
        for seg, a, b in overlaps:
            span = seg['source_span']
            base = coordinates.utf8_to_u16[span['start_utf8_byte']]
            delta = seg['virtual_start_utf16']
            oa, ob = coordinates.u16_to_original[base + a - delta], coordinates.u16_to_original[base + b - delta]
            if oa < span['start_original_byte'] or ob > span['end_original_byte']:
                raise ValueError('Token source mapping exceeds segment')
            parts.append((oa, ob))
        joined = coalesce(parts)
    except (KeyError, ValueError) as exc:
        raise AuthoredMappingLoss('invalid_source_boundary') from exc
    if len(joined) != 1:
        raise AuthoredMappingLoss('disjoint_source_ranges')
    return joined[0]
