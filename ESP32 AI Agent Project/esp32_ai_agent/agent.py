"""ESP32 development agent with local codegen, validation, builds, and gated flashing.

Requires Python 3.10+. Uses the standard library; pyserial is optional for direct serial capture.
"""
import argparse
import difflib
import json
import math
import os
import pathlib
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from collections import Counter

ROOT = pathlib.Path(__file__).resolve().parent
CONFIG = json.loads((ROOT / 'model.json').read_text(encoding='utf-8'))
SYSTEM = (ROOT / 'system_prompt.txt').read_text(encoding='utf-8')
GUIDE_NOTES_PATH = ROOT / 'references' / 'JLCPCB_ESP32_GUIDE.md'
GUIDE_NOTES = GUIDE_NOTES_PATH.read_text(encoding='utf-8') if GUIDE_NOTES_PATH.is_file() else ''
DATASHEET_NOTES_PATH = ROOT / 'references' / 'ESP32_CLASSIC_DATASHEET_V5_3.md'
DATASHEET_NOTES = DATASHEET_NOTES_PATH.read_text(encoding='utf-8') if DATASHEET_NOTES_PATH.is_file() else ''
NAS_EXAMPLE_NOTES_PATH = ROOT / 'references' / 'ESP32_NAS_EXAMPLE.md'
NAS_EXAMPLE_NOTES = NAS_EXAMPLE_NOTES_PATH.read_text(encoding='utf-8') if NAS_EXAMPLE_NOTES_PATH.is_file() else ''
LLM_EXAMPLE_NOTES_PATH = ROOT / 'references' / 'ESP32_LLM_EXAMPLE.md'
LLM_EXAMPLE_NOTES = LLM_EXAMPLE_NOTES_PATH.read_text(encoding='utf-8') if LLM_EXAMPLE_NOTES_PATH.is_file() else ''
DEFAULT_CODEGEN_ROOT = ROOT.parents[1] / 'ESP32-CodeGen-Agent'
SOURCE_EXTENSIONS = {
    '.cpp', '.c', '.h', '.hpp', '.ino', '.ini', '.json', '.txt', '.md', '.csv',
    '.py', '.tpl', '.html', '.css', '.js', '.php', '.sql', '.toml', '.yaml', '.yml',
}
SKIP_DIRS = {
    '.git', '.pio', '.pytest_cache', '__pycache__', 'build', 'dist', 'node_modules',
    '.venv', 'venv', 'generated_projects',
}
SENSITIVE_NAMES = {
    '.env', '.env.local', 'secrets.h', 'credentials.h', 'secrets.json',
    'credentials.json', 'id_rsa', 'id_ed25519',
}
SENSITIVE_VALUE = re.compile(
    r'(?i)(\b(?:WIFI[_ -]?(?:SSID|PASSWORD)|SSID|PASSWORD|API[_ -]?KEY|'
    r'IFTTT[_ -]?KEY|TOKEN|SECRET|CREDENTIALS?)\b["\']?(?:\s*(?:=|:)\s*|\s+))'
    r"""(?:(['"])(.*?)(\2)|([^\s,;#]+))"""
)
RAG_STOP_WORDS = {
    'about', 'after', 'again', 'also', 'and', 'any', 'are', 'because', 'been', 'before',
    'being', 'between', 'build', 'can', 'code', 'does', 'error', 'firmware', 'from',
    'have', 'into', 'issue', 'just', 'more', 'most', 'need', 'only', 'project', 'should',
    'some', 'than', 'that', 'their', 'them', 'then', 'there', 'these', 'they', 'this',
    'through', 'under', 'using', 'very', 'want', 'what', 'when', 'where', 'which', 'with',
    'would', 'your',
}


def project_path(value):
    path = pathlib.Path(value).expanduser().resolve()
    if not path.is_dir():
        raise ValueError('Project directory does not exist')
    return path


def _redact(text):
    return SENSITIVE_VALUE.sub(
        lambda match: (
            match.group(1) + match.group(2) + '[REDACTED]' + match.group(4)
            if match.group(2) else match.group(1) + '[REDACTED]'
        ),
        text,
    )


def _has_terminal_controls(text):
    return any((ord(char) < 32 and char not in '\n\r\t') or ord(char) == 127 for char in text)


def _terminal_safe(text):
    return ''.join(
        char if ord(char) >= 32 or char in '\n\r\t' else f'\\x{ord(char):02x}'
        for char in text
    )


def _redact_json(value):
    if isinstance(value, dict):
        cleaned = {}
        for key, item in value.items():
            normalized = re.sub(r'[^a-z0-9]', '', str(key).lower())
            sensitive = (
                any(marker in normalized for marker in ('password', 'secret', 'token', 'credential'))
                or normalized.endswith('key')
                or normalized in {'ssid', 'wifissid'}
            )
            cleaned[key] = '[REDACTED]' if sensitive else _redact_json(item)
        return cleaned
    if isinstance(value, list):
        return [_redact_json(item) for item in value]
    return value


def _inventory_priority(path):
    name = path.name.lower()
    if name in {'platformio.ini', 'idf_component.yml', 'cmakelists.txt', 'arduino-cli.yaml'}:
        return 0
    if path.suffix.lower() in {'.ino', '.cpp', '.c', '.h', '.hpp'}:
        return 1
    if path.suffix.lower() in {'.ini', '.json', '.toml', '.yaml', '.yml'}:
        return 2
    if path.suffix.lower() in {'.py', '.tpl'}:
        return 3
    return 4


def inventory(path, max_files=25):
    files = []
    for file_path in path.rglob('*'):
        parts = file_path.relative_to(path).parts
        if any(part in SKIP_DIRS or (part.startswith('.') and part != '.gitignore') for part in parts):
            continue
        if file_path.name.lower() in SENSITIVE_NAMES:
            continue
        if file_path.is_file() and file_path.suffix.lower() in SOURCE_EXTENSIONS:
            try:
                if file_path.stat().st_size <= 60000:
                    files.append(file_path)
            except OSError:
                continue
    files.sort(key=lambda item: (_inventory_priority(item), str(item.relative_to(path)).lower()))
    sections = []
    for file_path in files[:max_files]:
        try:
            source = file_path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        if file_path.suffix.lower() == '.json':
            try:
                source = json.dumps(_redact_json(json.loads(source)), indent=2)
            except json.JSONDecodeError:
                pass
        source = source[:12000]
        sections.append(f'FILE: {file_path.relative_to(path)}\n{_redact(source)}')
    return '\n\n'.join(sections)[:65000]


def retrieve_project_context(path, query, max_chunks=14):
    """Retrieve query-relevant local source chunks with a small BM25-style ranker."""
    terms = {
        term for term in re.findall(r'[a-z0-9]+', query.lower())
        if len(term) >= 3 and term not in RAG_STOP_WORDS
    }
    if not terms:
        return inventory(path, max_files=12)

    candidate_files = []
    for file_path in path.rglob('*'):
        parts = file_path.relative_to(path).parts
        if any(part in SKIP_DIRS or (part.startswith('.') and part != '.gitignore') for part in parts):
            continue
        if file_path.is_symlink() or file_path.name.lower() in SENSITIVE_NAMES:
            continue
        if file_path.is_file() and file_path.suffix.lower() in SOURCE_EXTENSIONS:
            try:
                if file_path.stat().st_size <= 100000:
                    candidate_files.append(file_path)
            except OSError:
                continue
    candidate_files.sort(key=lambda item: (_inventory_priority(item), str(item.relative_to(path)).lower()))

    chunks = []
    for file_path in candidate_files[:300]:
        try:
            content = file_path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        if file_path.suffix.lower() == '.json':
            try:
                content = json.dumps(_redact_json(json.loads(content)), indent=2)
            except json.JSONDecodeError:
                pass
        content = _redact(content)
        lines = content.splitlines()
        chunk_size, overlap = 48, 8
        starts = range(0, max(len(lines), 1), chunk_size - overlap)
        for start in starts:
            segment = '\n'.join(lines[start:start + chunk_size])[:5000]
            if not segment.strip():
                continue
            chunk_terms = Counter(re.findall(r'[a-z0-9]+', segment.lower()))
            chunks.append({
                'path': file_path,
                'line': start + 1,
                'text': segment,
                'terms': chunk_terms,
            })

    if not chunks:
        return 'No eligible source files were found for local project retrieval.'

    document_frequency = Counter()
    for chunk in chunks:
        document_frequency.update(chunk['terms'].keys())
    average_length = sum(sum(chunk['terms'].values()) for chunk in chunks) / len(chunks)
    scored = []
    total = len(chunks)
    for chunk in chunks:
        frequency = chunk['terms']
        length = sum(frequency.values())
        score = 0.0
        for term in terms:
            count = frequency.get(term, 0)
            if not count:
                continue
            inverse_frequency = math.log(1 + (total - document_frequency[term] + 0.5) / (document_frequency[term] + 0.5))
            denominator = count + 1.2 * (0.25 + 0.75 * length / max(average_length, 1))
            score += inverse_frequency * count * 2.2 / denominator
        relative = str(chunk['path'].relative_to(path)).lower()
        score += 1.5 * sum(1 for term in terms if term in relative)
        if score > 0:
            scored.append((score, chunk))

    scored.sort(key=lambda item: (-item[0], str(item[1]['path']).lower(), item[1]['line']))
    selected, file_counts = [], Counter()
    for score, chunk in scored:
        relative = str(chunk['path'].relative_to(path))
        if file_counts[relative] >= 2:
            continue
        selected.append(
            f"FILE: {relative} (around line {chunk['line']}; local relevance {score:.2f})\n{chunk['text']}"
        )
        file_counts[relative] += 1
        if len(selected) >= max_chunks:
            break
    if not selected:
        return 'No source chunks matched the task terms.\n\n' + inventory(path, max_files=12)
    return '\n\n'.join(selected)[:30000]


def codegen_context(codegen_root):
    """Return focused generator sources rather than generated example projects."""
    paths = (
        'README.md',
        'esp32_codegen/cli.py',
        'esp32_codegen/generator.py',
        'esp32_codegen/validators.py',
        'esp32_codegen/board_selector.py',
        'esp32_codegen/data/boards.json',
        'esp32_codegen/data/fundamental_modules.json',
        'docs/BASELINE_REFERENCE.md',
        'docs/OFFICIAL_CORE_REFERENCE.md',
    )
    sections = []
    for relative in paths:
        file_path = codegen_root / relative
        if not file_path.is_file():
            continue
        try:
            content = file_path.read_text(encoding='utf-8', errors='replace')
        except OSError:
            continue
        per_file_limit = 9000 if relative.endswith(('generator.py', 'README.md')) else 7000
        sections.append(f'CODEGEN FILE: {relative}\n{_redact(content[:per_file_limit])}')
    return '\n\n'.join(sections)[:50000]


def run_process(argv, cwd, timeout=120):
    try:
        process = subprocess.run(
            argv, cwd=cwd, capture_output=True, text=True, timeout=timeout, check=False,
        )
        output = (
            f'exit={process.returncode}\nstdout:\n{process.stdout[-12000:]}'
            f'\nstderr:\n{process.stderr[-12000:]}'
        )
        return process.returncode, output
    except FileNotFoundError:
        return None, f'Command unavailable: {argv[0]}. Install or configure the required toolchain.'
    except subprocess.TimeoutExpired:
        return None, f'Command timed out after {timeout}s'


def run_command(argv, cwd, timeout=120):
    """Run a fixed, allowlisted local command and return bounded output."""
    return run_process(argv, cwd, timeout)[1]


CRASH_SIGNATURES = (
    ('brownout / supply dip', ('brownout detector was triggered', 'brownout')),
    ('task watchdog', ('task watchdog got triggered', 'task_wdt', 'task watchdog')),
    ('interrupt watchdog', ('interrupt wdt timeout', 'interrupt watchdog')),
    ('panic / exception', ('guru meditation error', 'fatal exception', 'abort() was called', 'assert failed')),
    ('memory access exception', ('loadprohibited', 'storeprohibited', 'instrfetchprohibited', 'loadstorealignment')),
    ('stack failure', ('stack canary watchpoint triggered', 'stack smashing protect failure', 'stack overflow')),
    ('heap failure', ('corrupt heap', 'heap corruption', 'heap_caps_check_integrity')),
    ('watchdog / reset', ('watchdog reset', 'wdt reset', 'rst:0x')),
    ('boot / image failure', ('invalid header', 'invalid magic byte', 'flash read err', 'image at')),
)


def analyze_crash_log(log_text):
    """Extract crash/reset signatures as evidence without claiming a root cause."""
    lines = log_text.splitlines()
    found = []
    lower_lines = [line.lower() for line in lines]
    for category, markers in CRASH_SIGNATURES:
        matches = [
            lines[index].strip()[:500]
            for index, line in enumerate(lower_lines)
            if any(marker in line for marker in markers)
        ]
        if matches:
            found.append((category, matches[:5]))
    backtrace_lines = [line.strip()[:500] for line in lines if 'backtrace:' in line.lower()]
    if not found and not backtrace_lines:
        return 'No recognized panic, watchdog, brownout, or boot-failure signature found in the supplied log.'
    result = ['Crash-log signature scan (evidence only; signatures do not prove a root cause):']
    for category, matches in found:
        result.append(f'- {category}: ' + ' | '.join(matches))
    if backtrace_lines:
        result.append('- backtrace: ' + ' | '.join(backtrace_lines[:4]))
        result.append('Symbolize addresses with the matching chip toolchain and exact ELF from this build.')
    result.append('Correlate reset reason and panic text with the exact board, firmware ELF, power conditions, and preceding log lines.')
    return '\n'.join(result)


def serial_monitor_command(framework, port, baudrate):
    if framework == 'platformio':
        return ['pio', 'device', 'monitor', '--port', port, '--baud', str(baudrate)]
    if framework == 'arduino-cli':
        return ['arduino-cli', 'monitor', '--port', port, '--config', f'baudrate={baudrate}']
    if framework == 'esp-idf':
        if baudrate != 115200:
            raise ValueError('Set CONFIG_ESPTOOLPY_MONITOR_BAUD for ESP-IDF monitor baud rates other than 115200.')
        return ['idf.py', '-p', port, 'monitor']
    raise ValueError(f'Unsupported serial monitor framework: {framework}')


def capture_live_serial(path, framework, port, baudrate=115200, duration=30):
    """Capture a bounded live serial session; opening a port may reset the board."""
    try:
        import serial  # Optional pyserial path; no mandatory dependency.
    except ImportError:
        serial = None

    if serial is not None and hasattr(serial, 'Serial'):
        captured = []
        deadline = time.monotonic() + duration
        try:
            with serial.Serial(port=port, baudrate=baudrate, timeout=0.2) as device:
                while time.monotonic() < deadline:
                    line = device.readline()
                    if line:
                        decoded = line.decode('utf-8', errors='replace')
                        sys.stdout.write(_terminal_safe(decoded))
                        sys.stdout.flush()
                        captured.append(decoded)
        except Exception as exc:
            return None, f'Serial monitor failed: {type(exc).__name__}: {exc}', ''.join(captured)[-500000:]
        return 0, f'Captured {sum(len(part) for part in captured)} characters for {duration}s using pyserial.', ''.join(captured)[-500000:]

    argv = serial_monitor_command(framework, port, baudrate)
    try:
        process = subprocess.Popen(
            argv, cwd=path, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, encoding='utf-8', errors='replace', bufsize=1,
        )
    except FileNotFoundError:
        return None, f'Serial monitor unavailable: {argv[0]} was not found; install pyserial or the selected CLI.', ''

    output_queue = queue.Queue()

    def read_lines():
        try:
            for line in iter(process.stdout.readline, ''):
                output_queue.put(line)
        finally:
            output_queue.put(None)

    reader = threading.Thread(target=read_lines, daemon=True)
    reader.start()
    captured, captured_size, deadline = [], 0, time.monotonic() + duration
    while time.monotonic() < deadline:
        try:
            line = output_queue.get(timeout=min(0.5, max(0.05, deadline - time.monotonic())))
        except queue.Empty:
            if process.poll() is not None:
                break
            continue
        if line is None:
            break
        sys.stdout.write(_terminal_safe(line))
        sys.stdout.flush()
        captured.append(line)
        captured_size += len(line)
        if captured_size > 550000:
            captured = ['[Earlier monitor output truncated]\n'] + captured[-400:]
            captured_size = sum(map(len, captured))
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=3)
    reader.join(timeout=1)
    log_text = ''.join(captured)[-500000:]
    return process.returncode, f'Live monitor ended after up to {duration}s; captured {len(log_text)} characters.', log_text


def _codegen_root(value=None):
    configured = value or os.getenv('ESP32_CODEGEN_ROOT')
    root = pathlib.Path(configured).expanduser().resolve() if configured else DEFAULT_CODEGEN_ROOT.resolve()
    if not root.is_dir():
        raise ValueError(
            f'ESP32-CodeGen-Agent directory not found: {root}. '
            'Set ESP32_CODEGEN_ROOT or pass --codegen-dir.'
        )
    return root


def generate_from_prompt(request, output_dir, codegen_root, name=None, board=None, pin=None, active_low=False):
    """Generate into a staging folder, then move into place without overwriting."""
    destination_root = pathlib.Path(output_dir).expanduser().resolve()
    destination_root.mkdir(parents=True, exist_ok=True)
    command_root = _codegen_root(codegen_root)

    with tempfile.TemporaryDirectory(prefix='.esp32-agent-stage-', dir=destination_root) as stage_name:
        stage = pathlib.Path(stage_name).resolve()
        argv = [
            sys.executable, '-m', 'esp32_codegen', 'generate', request,
            '--output-dir', str(stage), '--separate-credentials',
        ]
        if name:
            argv.extend(['--name', name])
        if board:
            argv.extend(['--board', board])
        if pin is not None:
            argv.extend(['--pin', str(pin)])
        if active_low:
            argv.append('--active-low')

        return_code, output = run_process(argv, command_root, timeout=180)
        if return_code != 0:
            raise RuntimeError('Codegen did not generate a project. It may not support this request.\n' + output)

        match = re.search(r'^Generated:\s*(.+?)\s*$', output, re.MULTILINE)
        if not match:
            raise RuntimeError('Codegen reported success but did not identify its output folder.\n' + output)
        generated = pathlib.Path(match.group(1)).expanduser().resolve()
        if generated.parent != stage or not generated.is_dir():
            raise RuntimeError('Codegen output was outside its staging folder or is missing.')

        destination = destination_root / generated.name
        if destination.exists():
            raise FileExistsError(f'Refusing to overwrite existing project: {destination}')
        shutil.move(str(generated), str(destination))

    secret_header = destination / 'secrets.h'
    if secret_header.is_file():
        ignore_file = destination / '.gitignore'
        previous = ignore_file.read_text(encoding='utf-8') if ignore_file.exists() else ''
        if 'secrets.h' not in {line.strip() for line in previous.splitlines()}:
            ignore_file.write_text(previous.rstrip() + '\nsecrets.h\n', encoding='utf-8')
    return destination, output


def validate_project(path, codegen_root):
    root = _codegen_root(codegen_root)
    return run_process(
        [sys.executable, '-m', 'esp32_codegen', 'validate', str(path)],
        root,
        timeout=120,
    )


def project_metadata(path):
    metadata_path = path / 'project.json'
    if not metadata_path.is_file():
        return {}
    try:
        data = json.loads(metadata_path.read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def resolve_framework(path, requested):
    if requested != 'auto':
        return requested
    if (path / 'platformio.ini').is_file():
        return 'platformio'
    if (path / 'idf_component.yml').is_file() or (path / 'main' / 'CMakeLists.txt').is_file():
        return 'esp-idf'
    if (path / 'project.json').is_file() or any(path.glob('*.ino')):
        return 'arduino-cli'
    return 'platformio'


def _fqbn_for(path, supplied=None):
    if supplied:
        return supplied
    metadata = project_metadata(path)
    board = metadata.get('board', {})
    return board.get('fqbn') if isinstance(board, dict) else None


def build(path, framework, fqbn=None):
    if framework == 'platformio':
        return run_command(['pio', 'run'], path, 240)
    if framework == 'esp-idf':
        return run_command(['idf.py', 'build'], path, 300)
    if framework == 'arduino-cli':
        selected_fqbn = _fqbn_for(path, fqbn)
        if not selected_fqbn:
            return 'Cannot compile with arduino-cli: provide --fqbn or include board.fqbn in project.json.'
        return run_command(['arduino-cli', 'compile', '--fqbn', selected_fqbn, str(path)], path, 300)
    return f'Unsupported framework: {framework}'


def ask_model(question, context):
    question = _redact(question)
    context = _redact(context)
    endpoint = os.getenv('OPENAI_BASE_URL', 'https://api.openai.com/v1').rstrip('/')
    token = os.getenv('OPENAI_API_KEY')
    if not token:
        return 'Model not configured. Set OPENAI_API_KEY and optionally OPENAI_BASE_URL.\n\nCollected context:\n' + context[-5000:]
    system_message = SYSTEM
    system_message += '\n\nConfigured advanced feature status:\n' + json.dumps(CONFIG.get('advanced_feature_status', []), indent=2)
    system_message += (
        '\n\nEspressif MCP integration configuration (connection observations may be stale; '
        'use only tools exposed by the active host and schemas advertised in the current session):\n'
        + json.dumps(CONFIG.get('mcp_integrations', []), indent=2)
    )
    if DATASHEET_NOTES:
        system_message += '\n\nEspressif classic ESP32 datasheet decision rules (scope limited as stated):\n' + DATASHEET_NOTES
    if GUIDE_NOTES:
        system_message += '\n\nBundled ESP32 guide notes (secondary source):\n' + GUIDE_NOTES
    if NAS_EXAMPLE_NOTES:
        system_message += '\n\nCommunity ESP32 NAS implementation example and required corrections:\n' + NAS_EXAMPLE_NOTES
    if LLM_EXAMPLE_NOTES:
        system_message += '\n\nCommunity ESP32-S3 tiny LLM inference example and constraints:\n' + LLM_EXAMPLE_NOTES
    payload = {
        'model': os.getenv('OPENAI_MODEL', CONFIG['model']),
        'temperature': 0.2,
        'messages': [
            {'role': 'system', 'content': system_message},
            {'role': 'user', 'content': question + '\n\nPROJECT, CODEGEN, AND TOOL OUTPUT:\n' + context},
        ],
    }
    req = urllib.request.Request(
        endpoint + '/chat/completions',
        data=json.dumps(payload).encode(),
        headers={'Authorization': 'Bearer ' + token, 'Content-Type': 'application/json'},
    )
    try:
        with urllib.request.urlopen(req, timeout=90) as response:
            data = json.load(response)
        return data['choices'][0]['message']['content']
    except Exception as exc:
        return f'Model request failed: {type(exc).__name__}: {exc}'


def _contains_real_secret(text):
    placeholders = ('', '[redacted]', 'your_wifi_name', 'your_wifi_password', 'change_me', 'placeholder', 'your_key')
    for match in SENSITIVE_VALUE.finditer(text):
        value = (match.group(3) if match.group(2) else match.group(5)).strip().lower()
        if value not in placeholders and not value.startswith(('your_', 'change_me_', 'placeholder_')):
            return True
    return False


def parse_model_changes(response, project_root, max_files=15):
    """Validate model-proposed full-file replacements before diff review."""
    text = response.strip()
    fenced = re.fullmatch(r'```(?:json)?\s*(.*?)\s*```', text, re.IGNORECASE | re.DOTALL)
    if fenced:
        text = fenced.group(1)
    if not text.startswith('{'):
        start, end = text.find('{'), text.rfind('}')
        if start >= 0 and end > start:
            text = text[start:end + 1]
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ValueError('The model did not return the required JSON patch format.') from exc
    files = payload.get('files') if isinstance(payload, dict) else None
    if not isinstance(files, list) or not files or len(files) > max_files:
        raise ValueError(f'Patch must contain between 1 and {max_files} file changes.')
    summary = payload.get('summary', 'Model-proposed code correction')
    if not isinstance(summary, str) or len(summary) > 1000 or _has_terminal_controls(summary):
        raise ValueError('Patch summary must be a short text string.')
    summary = ' '.join(summary.split())

    root = pathlib.Path(project_root).resolve()
    changes, seen, total_bytes = [], set(), 0
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get('path'), str) or not isinstance(item.get('content'), str):
            raise ValueError('Each patch file needs a relative path and complete text content.')
        relative = item['path'].replace('\\', '/')
        pure = pathlib.PurePosixPath(relative)
        if pure.is_absolute() or not pure.parts or any(part in {'', '.', '..'} for part in pure.parts) or ':' in relative or _has_terminal_controls(relative):
            raise ValueError(f'Refusing unsafe patch path: {item["path"]}')
        if relative in seen:
            raise ValueError(f'Duplicate path in patch: {relative}')
        seen.add(relative)
        if pure.suffix.lower() not in SOURCE_EXTENSIONS or pure.name.lower() in SENSITIVE_NAMES:
            raise ValueError(f'Patch path is not an allowed source/config file: {relative}')

        target = root.joinpath(*pure.parts)
        if not target.is_file() or target.is_symlink():
            raise ValueError(f'Patch may only replace an existing regular file: {relative}')
        current = target.resolve()
        try:
            current.relative_to(root)
        except ValueError as exc:
            raise ValueError(f'Patch path escapes the project directory: {relative}') from exc
        walk = root
        for part in pure.parts:
            walk = walk / part
            if walk.is_symlink():
                raise ValueError(f'Refusing to patch a path containing a symlink: {relative}')

        old_content = target.read_text(encoding='utf-8', errors='replace')
        new_content = item['content']
        if '\x00' in new_content:
            raise ValueError(f'Refusing binary-like file content in patch: {relative}')
        if _has_terminal_controls(old_content) or _has_terminal_controls(new_content):
            raise ValueError(f'Refusing terminal-control characters in patch file: {relative}')
        if _contains_real_secret(old_content) or _contains_real_secret(new_content):
            raise ValueError(f'Refusing to patch {relative}: it contains an inline credential. Move secrets to an ignored local file first.')
        total_bytes += len(new_content.encode('utf-8'))
        if total_bytes > 300000:
            raise ValueError('Patch exceeds the 300 KB review limit.')
        changes.append({
            'path': target,
            'relative': relative,
            'before': old_content,
            'after': new_content,
        })
    return summary, changes


def review_and_apply_changes(summary, changes):
    diff_parts = []
    for change in changes:
        diff_parts.extend(difflib.unified_diff(
            change['before'].splitlines(keepends=True),
            change['after'].splitlines(keepends=True),
            fromfile='a/' + change['relative'],
            tofile='b/' + change['relative'],
        ))
    diff_text = ''.join(diff_parts)
    if not diff_text:
        print('The proposed patch contains no changes.')
        return False, summary, diff_text
    if len(diff_text) > 40000:
        raise ValueError('Patch diff exceeds 40 KB. Ask for a smaller, focused correction.')

    print(f'\nPROPOSED CORRECTION: {summary}\n')
    print(diff_text, end='' if diff_text.endswith('\n') else '\n')
    print('\nReview the diff. No project files change unless you type APPLY.')
    try:
        approved = input('Type APPLY to write these changes: ').strip() == 'APPLY'
    except EOFError:
        approved = False
    if not approved:
        print('Patch not applied.')
        return False, summary, diff_text

    applied = []
    try:
        for change in changes:
            target = change['path']
            with tempfile.NamedTemporaryFile(
                mode='w', encoding='utf-8', newline='\n', delete=False, dir=target.parent,
                prefix='.esp32-agent-patch-', suffix='.tmp',
            ) as temp_file:
                temp_file.write(change['after'])
                temp_name = temp_file.name
            os.replace(temp_name, target)
            applied.append(change)
    except OSError:
        for change in reversed(applied):
            change['path'].write_text(change['before'], encoding='utf-8', newline='\n')
        raise
    print(f'Applied reviewed changes to {len(applied)} file(s).')
    return True, summary, diff_text


def command_succeeded(output):
    match = re.search(r'^exit=(-?\d+)$', output, re.MULTILINE)
    return bool(match and int(match.group(1)) == 0)


def flash_command(path, framework, port, fqbn=None):
    if framework == 'platformio':
        return ['pio', 'run', '-t', 'upload', '--upload-port', port]
    if framework == 'esp-idf':
        return ['idf.py', '-p', port, 'flash']
    if framework == 'arduino-cli':
        selected_fqbn = _fqbn_for(path, fqbn)
        if not selected_fqbn:
            raise ValueError('Arduino CLI flashing requires --fqbn or board.fqbn in project.json.')
        return ['arduino-cli', 'upload', '--port', port, '--fqbn', selected_fqbn, str(path)]
    raise ValueError(f'Unsupported framework: {framework}')


def main():
    parser = argparse.ArgumentParser(description='ESP32 development assistant with approval-gated flashing')
    parser.add_argument('project', nargs='?', help='Existing ESP32 project directory')
    parser.add_argument('--generate', metavar='PROMPT', help='Generate a supported new project with ESP32-CodeGen-Agent')
    parser.add_argument('--output-dir', default=str(ROOT / 'generated_projects'), help='New project output folder')
    parser.add_argument('--name', help='Generated project/sketch name')
    parser.add_argument('--board', help='Codegen board profile ID')
    parser.add_argument('--pin', type=int, help='Primary GPIO for supported project types')
    parser.add_argument('--active-low', action='store_true', help='Use LOW as the active output level')
    parser.add_argument('--codegen-dir', help='Path to the local ESP32-CodeGen-Agent repository')
    parser.add_argument('--framework', choices=['auto', 'arduino-cli', 'platformio', 'esp-idf'], default='auto')
    parser.add_argument('--fqbn', help='Arduino CLI FQBN for projects without board.fqbn metadata')
    parser.add_argument('--task', help='Question or debugging task for the language model')
    parser.add_argument('--validate', action='store_true', help='Run esp32-codegen structural checks on an existing project')
    parser.add_argument('--build', action='store_true', help='Compile locally and include actual compiler output')
    parser.add_argument('--fix', action='store_true', help='Propose a code correction, show a diff, and apply only after APPLY confirmation')
    parser.add_argument('--serial-log', help='Path to a saved serial log for analysis')
    parser.add_argument('--monitor', action='store_true', help='Capture live serial output for a bounded interval')
    parser.add_argument('--monitor-seconds', type=int, default=30, help='Live serial capture duration (1–3600 seconds)')
    parser.add_argument('--baudrate', type=int, default=115200, help='Serial monitor baud rate')
    parser.add_argument('--save-serial-log', help='New file path for captured live serial output; existing files are not overwritten')
    parser.add_argument('--flash', action='store_true', help='Compile, then request confirmation before flashing')
    parser.add_argument('--port', help='Serial port, required for flashing (for example COM3)')
    args = parser.parse_args()

    if not args.generate and not args.project:
        parser.error('provide an existing project directory or --generate PROMPT')
    if args.generate and args.project:
        parser.error('use either an existing project directory or --generate, not both')
    if args.flash and not args.port:
        parser.error('--flash requires --port')
    if args.monitor and not args.port:
        parser.error('--monitor requires --port')
    if args.monitor and args.flash:
        parser.error('run live monitoring and flashing as separate commands')
    if args.save_serial_log and not args.monitor:
        parser.error('--save-serial-log requires --monitor')
    if not 1 <= args.monitor_seconds <= 3600:
        parser.error('--monitor-seconds must be between 1 and 3600')
    if args.baudrate <= 0:
        parser.error('--baudrate must be positive')

    codegen_root = args.codegen_dir or os.getenv('ESP32_CODEGEN_ROOT') or str(DEFAULT_CODEGEN_ROOT)
    context_parts = []
    generated = False
    validation_ok = True

    if args.generate:
        try:
            path, generation_output = generate_from_prompt(
                args.generate, args.output_dir, codegen_root,
                name=args.name, board=args.board, pin=args.pin, active_low=args.active_low,
            )
        except RuntimeError as exc:
            fallback_context = (
                'USER REQUEST:\n' + _redact(args.generate)
                + '\n\nCODEGEN GENERATION FAILURE:\n' + _redact(str(exc))
            )
            try:
                fallback_context += '\n\nLOCAL CODEGEN KNOWLEDGE:\n' + codegen_context(_codegen_root(codegen_root))
            except ValueError as root_error:
                fallback_context += '\n\nCODEGEN PATH ERROR:\n' + str(root_error)
            fallback_task = args.task or (
                'The local generator did not create a project. Explain the failure. If the requested project '
                'family is unsupported, give a practical implementation outline and needed hardware details. '
                'Do not claim that any files were created.'
            )
            print(_terminal_safe(ask_model(fallback_task, fallback_context)))
            return
        generated = True
        context_parts.append('GENERATION OUTPUT:\n' + generation_output)
        validation_code, validation_output = validate_project(path, codegen_root)
        validation_ok = validation_code == 0
        context_parts.append('STRUCTURAL VALIDATION OUTPUT:\n' + validation_output)
    else:
        path = project_path(args.project)
        if args.validate:
            validation_code, validation_output = validate_project(path, codegen_root)
            validation_ok = validation_code == 0
            context_parts.append('STRUCTURAL VALIDATION OUTPUT:\n' + validation_output)

    retrieval_query = args.task or args.generate or 'ESP32 project architecture, board configuration, firmware source, and known errors'
    context_parts.append('PROJECT FILE OVERVIEW:\n' + inventory(path, max_files=8))
    context_parts.append('PROJECT-SPECIFIC LOCAL RAG:\n' + retrieve_project_context(path, retrieval_query))

    framework = resolve_framework(path, args.framework)
    metadata = project_metadata(path)
    context_parts.append(f'PROJECT DIRECTORY: {path}\nSELECTED FRAMEWORK: {framework}')
    if metadata:
        context_parts.append('PROJECT METADATA:\n' + _redact(json.dumps(_redact_json(metadata), indent=2)))

    try:
        local_codegen = _codegen_root(codegen_root)
        context_parts.append('LOCAL CODEGEN KNOWLEDGE:\n' + codegen_context(local_codegen))
    except ValueError as exc:
        context_parts.append('LOCAL CODEGEN KNOWLEDGE UNAVAILABLE: ' + str(exc))

    should_build = args.build or args.flash
    build_ok = True
    if should_build:
        if not validation_ok:
            build_ok = False
            context_parts.append('BUILD SKIPPED: structural validation failed.')
        else:
            build_output = build(path, framework, args.fqbn)
            build_ok = command_succeeded(build_output)
            context_parts.append('BUILD OUTPUT:\n' + _redact(build_output))

    serial_sources = []
    if args.serial_log:
        log_path = pathlib.Path(args.serial_log).expanduser().resolve()
        if not log_path.is_file():
            parser.error(f'serial log file not found: {log_path}')
        with log_path.open('rb') as log_file:
            log_file.seek(max(0, log_path.stat().st_size - 500000))
            serial_text = log_file.read().decode('utf-8', errors='replace')
        serial_sources.append((str(log_path), serial_text))

    if args.monitor:
        print('Opening the serial port may reset the board on some USB bridges.')
        try:
            monitor_approval = input('Type MONITOR to open the port: ').strip() == 'MONITOR'
        except EOFError:
            monitor_approval = False
        if monitor_approval:
            try:
                monitor_code, monitor_status, monitor_text = capture_live_serial(
                    path, framework, args.port, baudrate=args.baudrate, duration=args.monitor_seconds,
                )
            except ValueError as exc:
                monitor_code, monitor_status, monitor_text = None, str(exc), ''
            context_parts.append(f'LIVE SERIAL MONITOR STATUS:\n{monitor_status}\nMonitor process status: {monitor_code}')
            if monitor_text:
                serial_sources.append((f'live monitor on {args.port}', monitor_text))
            if args.save_serial_log and monitor_text:
                save_path = pathlib.Path(args.save_serial_log).expanduser().resolve()
                if save_path.exists():
                    parser.error(f'refusing to overwrite serial log: {save_path}')
                if not save_path.parent.is_dir():
                    parser.error(f'serial log parent folder does not exist: {save_path.parent}')
                save_path.write_text(monitor_text, encoding='utf-8')
                context_parts.append(f'SAVED SERIAL LOG: {save_path}')
        else:
            context_parts.append('LIVE SERIAL MONITOR: operator declined or did not confirm with MONITOR.')

    for source_name, serial_text in serial_sources:
        safe_text = _redact(serial_text)
        context_parts.append(f'SERIAL LOG ({source_name}; most recent 60 KB shown):\n' + safe_text[-60000:])
        context_parts.append('CRASH / WATCHDOG SIGNATURE SCAN:\n' + analyze_crash_log(safe_text))

    context = '\n\n'.join(context_parts)
    if args.fix:
        correction_task = args.task or (
            'Inspect the project and actual build/serial evidence. Correct the most important reproducible firmware issue.'
        )
        fix_instruction = (
            correction_task + '\n\nPropose the smallest safe code correction. Return ONLY a JSON object with '
            'this shape: {"summary":"short explanation","files":[{"path":"relative/existing/file","content":"complete replacement file text"}]}. '
            'Only use existing project files. Do not include secrets, shell commands, markdown fences, or files outside the project.'
        )
        model_patch = ask_model(fix_instruction, context)
        try:
            patch_summary, patch_changes = parse_model_changes(model_patch, path)
            patch_applied, patch_summary, patch_diff = review_and_apply_changes(patch_summary, patch_changes)
        except (ValueError, OSError) as exc:
            print(f'No safe correction was applied: {exc}')
            if model_patch.startswith(('Model not configured', 'Model request failed')):
                print(_terminal_safe(model_patch))
            patch_applied, patch_diff = False, ''

        if patch_applied:
            context_parts.append('REVIEWED PATCH SUMMARY:\n' + str(patch_summary))
            context_parts.append('APPLIED PATCH DIFF:\n' + patch_diff)
            context_parts.append('UPDATED PROJECT FILES:\n' + inventory(path, max_files=8))
            context_parts.append('UPDATED PROJECT-SPECIFIC RAG:\n' + retrieve_project_context(path, retrieval_query))
            if generated or args.validate:
                validation_code, validation_output = validate_project(path, codegen_root)
                validation_ok = validation_code == 0
                context_parts.append('POST-PATCH STRUCTURAL VALIDATION:\n' + validation_output)
            if args.build or args.flash:
                if validation_ok:
                    post_build_output = build(path, framework, args.fqbn)
                    build_ok = command_succeeded(post_build_output)
                    context_parts.append('POST-PATCH BUILD OUTPUT:\n' + _redact(post_build_output))
                else:
                    build_ok = False
                    context_parts.append('POST-PATCH BUILD SKIPPED: structural validation failed.')
            context = '\n\n'.join(context_parts)
            print(_terminal_safe(ask_model('Summarize the reviewed correction and its post-patch validation/build evidence. State any remaining failures and next checks.', context)))
        else:
            print('The project was left unchanged.')
    else:
        if args.task:
            task = args.task
        elif generated:
            task = 'Review the generated ESP32 project against the request. Explain the generated files, board and pin assumptions, validation/build evidence, remaining hardware questions, and next safe steps.'
        else:
            task = 'Review this ESP32 project for bugs and explain concrete validation and debugging steps.'
        print(_terminal_safe(ask_model(task, context)))

    if args.flash:
        if args.fix and not patch_applied:
            print('\nFlash cancelled: the requested correction was not reviewed and applied.')
            return
        if not validation_ok or not build_ok:
            print('\nFlash cancelled: structural validation or compilation did not pass.')
            return
        command = flash_command(path, framework, args.port, args.fqbn)
        board = metadata.get('board', {})
        board_name = board.get('display_name', 'unspecified board') if isinstance(board, dict) else 'unspecified board'
        fqbn = _fqbn_for(path, args.fqbn)
        print('\nFLASH REQUEST: This writes firmware to physical hardware.')
        print(f'Board: {board_name}' + (f' ({fqbn})' if fqbn else ''))
        print(f'Firmware folder: {path}')
        print(f'Serial port: {args.port}')
        print('Upload command: ' + subprocess.list2cmdline(command))
        try:
            confirmation = input('Type FLASH to approve: ').strip()
        except EOFError:
            confirmation = ''
        if confirmation != 'FLASH':
            print('Flash cancelled')
            return
        print(_terminal_safe(run_command(command, path, 300)))


if __name__ == '__main__':
    try:
        main()
    except (OSError, RuntimeError, ValueError) as exc:
        print(_terminal_safe(f'ERROR: {exc}'), file=sys.stderr)
        raise SystemExit(2)
