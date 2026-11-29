"""Standalone CPython 3.14.2 syntax/token helper. Never imports subject code."""
import ast
import base64
import io
import json
import keyword
import sys
import tokenize

VERSION = 'python314-source-identifiers-v2'


def identifiers(raw):
    encoding, _ = tokenize.detect_encoding(io.BytesIO(raw).readline)
    if encoding not in ('utf-8', 'utf-8-sig'):
        raise ValueError('unsupported_encoding')
    bom = 3 if raw.startswith(b'\xef\xbb\xbf') else 0
    text = raw[bom:].decode('utf-8')
    # Universal-newline view for AST/tokenize, with original byte boundaries.
    chars, boundaries, offset, i = [], [bom], bom, 0
    while i < len(text):
        char = text[i]
        if char == '\r':
            width = 2 if text[i:i + 2] == '\r\n' else 1
            chars.append('\n')
            offset += width
            i += width
        else:
            chars.append(char)
            offset += len(char.encode('utf-8'))
            i += 1
        boundaries.append(offset)
    source = ''.join(chars)
    tree = ast.parse(source, mode='exec', type_comments=False, optimize=0)
    # AST/tokenize count LF boundaries in this already normalized view.
    # str.splitlines also splits literal form feed/U+2028 inside valid strings.
    lines = source.split('\n')
    starts, count = [], 0
    for line in lines:
        starts.append(count)
        count += len(line) + 1

    def cp_position(line, column):
        return starts[line - 1] + column

    def ast_position(line, utf8_column):
        prefix = lines[line - 1].encode('utf-8')[:utf8_column].decode('utf-8')
        return cp_position(line, len(prefix))

    excluded, soft = [], set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            excluded.append((ast_position(node.lineno, node.col_offset), ast_position(node.end_lineno, node.end_col_offset)))
        if isinstance(node, (ast.Match, ast.TypeAlias)):
            soft.add(ast_position(node.lineno, node.col_offset))
        if isinstance(node, ast.match_case):
            line = node.pattern.lineno
            # 'case' precedes the pattern on its first line, including async guards.
            prefix = lines[line - 1][:ast_position(line, node.pattern.col_offset) - starts[line - 1]]
            pos = prefix.rfind('case')
            if pos >= 0:
                soft.add(cp_position(line, pos))
    result = []
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.NAME or keyword.iskeyword(token.string):
            continue
        start, end = cp_position(*token.start), cp_position(*token.end)
        if start in soft or any(a <= start and end <= b for a, b in excluded):
            continue
        result.append(dict(spelling=token.string, decoded_name=token.string, start=boundaries[start], end=boundaries[end]))
    return result


def main():
    sys.stdin.reconfigure(encoding='utf-8')
    sys.stdout.reconfigure(encoding='utf-8', newline='\n')
    print(json.dumps(dict(protocol='baseline-lexical-v1', helper_version=VERSION, runtime=sys.version, state='ready' if sys.version_info[:3] == (3, 14, 2) else 'unsupported_runtime')), flush=True)
    for line in sys.stdin:
        request = json.loads(line)
        response = dict(protocol='baseline-lexical-v1', request_id=request['request_id'], helper_version=VERSION, coordinate_domain='original_bytes', identifiers=[], diagnostics=[])
        try:
            response['identifiers'] = identifiers(base64.b64decode(request['bytes_base64'], validate=True))
            response['state'] = 'complete'
        except Exception as exc:
            response.update(state='unavailable', diagnostics=[type(exc).__name__ + ': ' + str(exc)])
        print(json.dumps(response, ensure_ascii=False), flush=True)


if __name__ == '__main__':
    main()
