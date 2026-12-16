"""Confirm AST call sites against an explicitly supplied stdio language server."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
from queue import Empty, Queue
import subprocess
from tempfile import TemporaryFile
from threading import Thread
from time import monotonic
from urllib.parse import unquote, urlsplit


class LanguageServer:
    def __init__(self, process, timeout):
        self.process = process
        self.end = monotonic() + timeout
        self.messages = Queue()
        self.request_id = 0
        self.encoding = 'utf-16'
        self.server_status = None
        self.completed_progress = set()
        Thread(target=self._receive, daemon=True).start()

    def _receive(self):
        stream = self.process.stdout
        try:
            while True:
                size = None
                for header in iter(lambda: stream.readline(8192), b'\r\n'):
                    if not header:
                        raise EOFError('language server closed its output')
                    key, value = header.split(b':', 1)
                    if key.lower() == b'content-length':
                        size = int(value)
                if size is None or not 0 < size <= 16 * 1024 * 1024:
                    raise ValueError('invalid LSP message length')
                payload = stream.read(size)
                if len(payload) != size:
                    raise EOFError('incomplete LSP message')
                self.messages.put(json.loads(payload))
        except (EOFError, OSError, ValueError) as error:
            self.messages.put(error)

    def _send(self, message):
        payload = json.dumps({'jsonrpc': '2.0', **message}).encode('utf-8')
        self.process.stdin.write(f'Content-Length: {len(payload)}\r\n\r\n'.encode('ascii') + payload)
        self.process.stdin.flush()

    def notify(self, method, params):
        self._send({'method': method, 'params': params})

    def request(self, method, params=None):
        self.request_id += 1
        number = self.request_id
        self._send({'method': method, 'params': params, 'id': number})
        while True:
            message = self._next_message(method)
            if 'method' not in message and message.get('id') == number:
                if 'error' in message:
                    raise ValueError(f'{method}: {message["error"].get("message", "LSP request failed")}')
                return message.get('result')

    def _next_message(self, operation):
        remaining = self.end - monotonic()
        if remaining <= 0:
            raise ValueError(f'language server timed out during {operation}')
        try:
            message = self.messages.get(timeout=remaining)
        except Empty as error:
            raise ValueError(f'language server timed out during {operation}') from error
        if isinstance(message, Exception):
            raise ValueError(str(message)) from message
        if 'method' in message and 'id' in message:
            self._reply(message)
        elif message.get('method') == 'experimental/serverStatus':
            self.server_status = message['params']
        elif message.get('method') == '$/progress':
            progress = message['params']
            if progress['value'].get('kind') == 'end':
                self.completed_progress.add(progress['token'])
        return message

    def wait_for_workspace(self, info):
        name = (info.get('serverInfo') or {}).get('name')
        if name == 'rust-analyzer':
            while not (self.server_status or {}).get('quiescent'):
                self._next_message('Rust workspace indexing')
        elif name == 'Ruby LSP':
            while 'indexing-progress' not in self.completed_progress:
                self._next_message('Ruby workspace indexing')
        return self.server_status

    def _reply(self, message):
        method = message['method']
        response = {'id': message['id']}
        if method == 'workspace/configuration':
            response['result'] = [None] * len(message['params']['items'])
        elif method in ('client/registerCapability', 'client/unregisterCapability', 'window/workDoneProgress/create'):
            response['result'] = None
        else:
            response['error'] = {'code': -32601, 'message': 'Request unsupported by FileScan'}
        self._send(response)

    def initialize(self, root, options):
        info = self.request('initialize', {
            'processId': os.getpid(), 'rootUri': root.as_uri(),
            'workspaceFolders': [{'uri': root.as_uri(), 'name': root.name}],
            'capabilities': {'general': {'positionEncodings': ['utf-8', 'utf-16']},
                             'window': {'workDoneProgress': True},
                             'experimental': {'serverStatusNotification': True}, 'textDocument': {
                'definition': {'linkSupport': True}, 'documentSymbol': {'hierarchicalDocumentSymbolSupport': True},
            }},
            'initializationOptions': options,
        })
        self.encoding = info['capabilities'].get('positionEncoding', 'utf-16')
        if self.encoding not in ('utf-8', 'utf-16'):
            raise ValueError(f'unsupported LSP position encoding: {self.encoding}')
        self.notify('initialized', {})
        return info


@contextmanager
def language_server(command, root, timeout):
    if (not isinstance(command, list) or not command
            or any(not isinstance(part, str) or not part for part in command)):
        raise ValueError('LSP command must be a nonempty JSON array of arguments')
    with TemporaryFile() as stderr:
        with subprocess.Popen(command, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=stderr) as process:
            server = LanguageServer(process, timeout)
            try:
                yield server
                server.request('shutdown')
                server.notify('exit', None)
            finally:
                if process.poll() is None:
                    try:
                        process.wait(timeout=min(2, max(0, server.end - monotonic())))
                    except subprocess.TimeoutExpired:
                        process.kill()


def _file_uri(uri):
    parsed = urlsplit(uri)
    if parsed.scheme == 'file' and parsed.netloc in ('', 'localhost'):
        path = unquote(parsed.path)
        if os.name == 'nt' and path.startswith('/') and path[2:4] == ':/':
            path = path[1:]
        return Path(path).resolve()
    return None


def _line_start(positions, line):
    start = positions.line_offsets[line]
    return start + 3 if line == 0 and positions.data.startswith(b'\xef\xbb\xbf') else start


def _position(positions, offset, encoding):
    line = positions.range(offset, offset + 1)[0] - 1
    prefix = positions.data[_line_start(positions, line):offset]
    units = len(prefix) if encoding == 'utf-8' else len(prefix.decode('utf-8').encode('utf-16-le')) // 2
    return {'line': line, 'character': units}


def _offset(positions, position, encoding):
    line, units = position['line'], position['character']
    if not 0 <= line < len(positions.line_offsets):
        raise ValueError('LSP position outside file')
    start = _line_start(positions, line)
    end = positions.line_offsets[line + 1] if line + 1 < len(positions.line_offsets) else len(positions.data)
    data = positions.data[start:end].rstrip(b'\r\n')
    if encoding == 'utf-16':
        text = data.decode('utf-8').encode('utf-16-le')
        if not 0 <= units * 2 <= len(text):
            raise ValueError('LSP position outside line')
        units = len(text[:units * 2].decode('utf-16-le').encode('utf-8'))
    if not 0 <= units <= len(data):
        raise ValueError('LSP position outside line')
    return start + units


def _function_targets(definitions, positions, selections, encoding):
    targets = set()
    for definition in definitions:
        path = _file_uri(definition.get('targetUri') or definition['uri'])
        if path not in positions:
            return set()
        location = definition.get('targetSelectionRange') or definition['range']
        try:
            offset = _offset(positions[path], location['start'], encoding)
        except (IndexError, ValueError):
            return set()
        matches = [identifier for start, end, identifier in selections.get(path, ()) if start <= offset < end]
        if len(matches) != 1:
            return set()
        targets.update(matches)
    return targets


def augment_calls(root, positions, data, languages, config, timeout):
    selections = {}
    symbols = {row['id']: row for row in data['symbols']}
    for row in data['symbols']:
        location = row.get('selection')
        if location and row['kind'] in ('function', 'method'):
            selections.setdefault(Path(location['path']).resolve(), []).append((location['start'], location['end'], row['id']))

    calls = data.get('call_candidates', ())
    results = []
    supplemented_sites = set()
    with language_server(config['command'], root, timeout) as server:
        info = server.initialize(root, config.get('initializationOptions'))
        capabilities = info['capabilities']
        if not capabilities.get('definitionProvider'):
            raise ValueError('language server did not declare a definition provider')
        for path, document in positions.items():
            server.notify('textDocument/didOpen', {'textDocument': {
                'uri': path.as_uri(), 'languageId': languages[path], 'version': 1,
                'text': document.data.decode('utf-8-sig'),
            }})
        workspace_status = server.wait_for_workspace(info)
        for call in calls:
            path = Path(call['path']).resolve()
            definition = server.request('textDocument/definition', {
                'textDocument': {'uri': path.as_uri()},
                'position': _position(positions[path], call['start'], server.encoding),
            })
            definitions = [definition] if isinstance(definition, dict) else definition or []
            targets = _function_targets(definitions, positions, selections, server.encoding)
            target = next(iter(targets)) if len(targets) == 1 else None
            if target and call.get('receiver'):
                owner = symbols.get(symbols[target]['parent'])
                # Ruby LSP can fall back to unrelated methods with the same name.
                # Only accept a singleton method on the explicit constant receiver.
                if (owner is None or owner['name'] != call['receiver']
                        or not symbols[target].get('singleton')):
                    target = None
            if not target:
                status = 'unresolved'
            elif call['target']:
                status = 'matched' if target == call['target'] else 'conflicting'
            else:
                status = 'supplemented'
                data['relations'].append({**call, 'target': target, 'kind': 'calls'})
                supplemented_sites.add((call['path'], call['start'], call['end']))
            results.append({**call, 'status': status, 'lsp_target': target, 'definitions': definitions})

    data['backend']['lsp'] = {'server': info.get('serverInfo'), 'position_encoding': server.encoding,
                              'workspace_status': workspace_status,
                              'capabilities': {name: capabilities.get(name, False) for name in (
                                  'definitionProvider', 'documentSymbolProvider', 'referencesProvider',
                                  'callHierarchyProvider', 'textDocumentSync')}, 'calls': results}
    data['diagnostics'] = [item for item in data['diagnostics'] if not (
        item['kind'] in ('rust_call_target_unresolved', 'ruby_call_target_unresolved')
        and (item['path'], item['start'], item['end']) in supplemented_sites
    )]
