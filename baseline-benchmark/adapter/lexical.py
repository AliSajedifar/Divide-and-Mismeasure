"""Fixed identifier-occurrences-v1 transform and synchronous UTF-8 helpers."""
import os
import json
import queue
import subprocess
import threading
import unicodedata
from collections import Counter, deque
from common.io import ROOT

KEYWORDS = {
    'python': set('False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield'.lower().split()),
    'java': set('abstract assert boolean break byte case catch char class const continue default do double else enum extends final finally float for goto if implements import instanceof int interface long native new package private protected public return short static strictfp super switch synchronized this throw throws transient try void volatile while true false null'.split()),
    'javascript': set('break case catch class const continue debugger default delete do else export extends false finally for function if import in instanceof new null return super switch this throw true try typeof var void while with'.split()),
    'go': set('break default func interface select case defer go map struct chan else goto package switch const fallthrough if range type continue for import return var'.split()),
}


def terms(name, language):
    chunks, current = [], ''
    for i, char in enumerate(name):
        if unicodedata.category(char)[0] not in ('L', 'M'):
            if current:
                chunks.append(current)
                current = ''
            continue
        previous = name[i - 1] if i else ''
        following = name[i + 1] if i + 1 < len(name) else ''
        if current and char.isupper() and (previous.islower() or previous.isdigit() or previous.isupper() and following.islower()):
            chunks.append(current)
            current = ''
        current += char
    if current:
        chunks.append(current)
    return [c.lower() for c in chunks if len(c) > 1 and c.lower() not in KEYWORDS[language]]


def aggregate(observations, counts, extra_reasons=()):
    usable = sum(s in ('complete', 'partial') for s in observations)
    reasons = sorted(set(extra_reasons))
    if not usable:
        return {'state': 'unavailable', 'tokens': None, 'reason_codes': reasons or ['no_usable_observation']}
    partial = any(s != 'complete' for s in observations) or bool(reasons)
    return {'state': 'partial' if partial else 'observed_nonempty' if counts else 'observed_empty', 'tokens': dict(sorted(counts.items())), 'reason_codes': reasons, 'units_total': len(observations), 'units_usable': usable}


class Helper:
    def __init__(self, language, config):
        if language == 'python':
            command = [config['python_lexical'], '-I', '-B', str(ROOT / 'adapter/helpers/python/helper.py')]
        elif language == 'javascript':
            command = [config['node'], str(ROOT / 'adapter/helpers/javascript/helper.mjs')]
            if config.get('babel_root'):
                command.append(str(config['babel_root']))
        else:
            command = [config['java'], '-cp', config.get('java_classpath') or os.pathsep.join(str(ROOT / 'adapter/helpers/java/target' / part) for part in ('classes', 'dependency/*')), 'BaselineLexical']
        self.process = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding='utf-8', errors='strict', bufsize=1)
        self.tail = deque(maxlen=20)
        self.drainer = threading.Thread(target=self._drain, daemon=True)
        self.drainer.start()
        self.responses = queue.Queue(maxsize=2)
        self.stdout_reader = threading.Thread(target=self._read_stdout, daemon=True)
        self.stdout_reader.start()
        self.counter = 0
        try:
            self.handshake = json.loads(self._next_response())
        except Exception:
            self.close()
            raise
        if self.handshake.get('protocol') != 'baseline-lexical-v1' or self.handshake.get('state') != 'ready':
            self.close()
            raise ValueError('Invalid helper handshake')
        self.domain = 'original_bytes' if language == 'python' else 'decoded_utf16'

    def _drain(self):
        for line in self.process.stderr:
            self.tail.append(line[-1500:].rstrip())

    def _read_stdout(self):
        for line in self.process.stdout:
            self.responses.put(line)
        self.responses.put('')

    def _next_response(self):
        try:
            line = self.responses.get(timeout=180)
        except queue.Empty as exc:
            self.process.kill()
            raise ValueError('lexical_helper_timeout_180s') from exc
        if not line:
            raise ValueError('lexical_helper_closed: ' + '\n'.join(self.tail))
        return line

    def request(self, **kwargs):
        self.counter += 1
        request_id = str(self.counter)
        request = dict(protocol='baseline-lexical-v1', request_id=request_id, **kwargs)
        self.process.stdin.write(json.dumps(request, ensure_ascii=False) + '\n')
        self.process.stdin.flush()
        response = json.loads(self._next_response())
        if response.get('protocol') != 'baseline-lexical-v1' or response.get('request_id') != request_id or response.get('coordinate_domain') != self.domain or not response.get('helper_version'):
            raise ValueError('Invalid lexical helper response')
        if response.get('state') not in ('complete', 'partial', 'unavailable') or not isinstance(response.get('identifiers'), list):
            raise ValueError('Invalid lexical helper state')
        return response

    def close(self):
        if self.process.poll() is None:
            self.process.stdin.close()
            try:
                self.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.drainer.join(timeout=2)
        self.stdout_reader.join(timeout=2)
        self.process.stdout.close()
        self.process.stderr.close()


def count_identifiers(identifiers, language):
    counts = Counter()
    for row in identifiers:
        counts.update(terms(row['decoded_name'], language))
    return counts
