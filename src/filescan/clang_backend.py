"""C and C++ declarations and bindings from Clang translation units."""
from collections import defaultdict
from importlib.metadata import version
from pathlib import Path

from .coverage import sha256


VERSION = '18.1.1'
DECLARATIONS = {
    'NAMESPACE': 'namespace', 'STRUCT_DECL': 'class', 'UNION_DECL': 'class', 'CLASS_DECL': 'class',
    'CLASS_TEMPLATE': 'class', 'ENUM_DECL': 'enum', 'TYPEDEF_DECL': 'type', 'TYPE_ALIAS_DECL': 'type',
    'FUNCTION_DECL': 'function', 'FUNCTION_TEMPLATE': 'function', 'CXX_METHOD': 'method',
    'CONSTRUCTOR': 'method', 'DESTRUCTOR': 'method', 'CONVERSION_FUNCTION': 'method',
    'VAR_DECL': 'variable', 'FIELD_DECL': 'property', 'ENUM_CONSTANT_DECL': 'property',
    'MACRO_DEFINITION': 'macro',
}
REFERENCES = {'DECL_REF_EXPR', 'MEMBER_REF_EXPR', 'TYPE_REF', 'TEMPLATE_REF', 'MACRO_INSTANTIATION'}


def _compile_arguments(path, command):
    directory = Path(command.directory)
    arguments = list(command.arguments)
    if Path(arguments[0]).stem.lower() in ('cl', 'clang-cl'):
        raise ValueError('expected GCC-style arguments in the Clang compilation database')
    updated = ['-working-directory', str(directory)]
    skip = False
    for argument in arguments[1:]:
        if skip:
            skip = False
            continue
        if argument in ('-o', '-MF', '-MT', '-MQ', '--output'):
            skip = True
            continue
        if argument in ('-c', '-M', '-MM', '-MD', '-MMD', '-MP'):
            continue
        if argument.startswith(('@', '-fplugin', '-fpass-plugin')) or argument in ('-Xclang', '-load'):
            raise ValueError(f'unsupported argument in Clang compilation database: {argument}')
        if not argument.startswith('-') and (directory / argument).resolve() == path:
            continue
        updated.append(argument)
    return updated


def scan_clang(sources, language, clang_args, compile_commands=None):
    from clang import cindex

    if version('libclang') != VERSION:
        raise ValueError(f'expected libclang {VERSION}')
    compiler_language = 'c' if language == 'c' else 'c++'
    args = ['-x', compiler_language, *clang_args]
    database = database_file = database_hash = None
    if compile_commands is not None:
        directory = Path(compile_commands).resolve(strict=True)
        database_file = directory / 'compile_commands.json'
        database_hash = sha256(database_file)
        database = cindex.CompilationDatabase.fromDirectory(str(directory))
    index = cindex.Index.create()
    unsaved = [(str(path), content) for path, content in sources.items()]
    seen_files, failed_files = set(), set()
    under_root = {str(path): path for path in sources}
    cursors, diagnostics = [], []

    def input_path(file):
        if file is not None:
            name = file.name
            if name not in under_root:
                under_root[name] = Path(name).resolve()
            path = under_root[name]
            if path in sources:
                return path
        return None

    def collect_translations(path):
        arguments = args
        if database is not None:
            candidates = database.getCompileCommands(str(path))
            commands = [] if candidates is None else list(candidates)
            if len(commands) == 1:
                arguments = [*args[:2], *_compile_arguments(path, commands[0]), *clang_args]
            elif path.suffix.lower() not in ('.h', '.hpp'):
                failed_files.add(path)
                diagnostics.append({'path': str(path), 'kind': 'compile_command_missing_or_ambiguous'})
                return
        try:
            unit = index.parse(str(path), args=arguments, unsaved_files=unsaved,
                               options=cindex.TranslationUnit.PARSE_DETAILED_PROCESSING_RECORD)
        except cindex.TranslationUnitLoadError as error:
            failed_files.add(path)
            diagnostics.append({'path': str(path), 'kind': 'missing_ast', 'message': str(error)})
            return
        seen_files.add(path)
        seen_files.update(included for entry in unit.get_includes()
                          if (included := input_path(entry.include)) is not None)
        for diagnostic in unit.diagnostics:
            if diagnostic.severity >= cindex.Diagnostic.Warning:
                location = diagnostic.location
                diagnostics.append({'path': str(input_path(location.file) or path), 'kind': 'compiler',
                                    'line': location.line, 'message': diagnostic.spelling,
                                    'severity': diagnostic.severity})
        for child in unit.cursor.get_children():
            collect_cursor(child, None)

    symbols = {}
    declarations = defaultdict(dict)

    def cursor_site(cursor):
        path = input_path(cursor.location.file)
        start, end = cursor.extent.start.offset, cursor.extent.end.offset
        return (path, start, end) if path and 0 <= start < end <= len(sources[path]) else None

    def cursor_id(cursor):
        site = cursor_site(cursor)
        return (site, cursor.kind.name, cursor.spelling) if site else None

    def collect_cursor(cursor, owner):
        if not input_path(cursor.location.file):
            return
        kind = cursor.kind.name
        identity = cursor_id(cursor)
        if kind in DECLARATIONS and cursor.spelling and identity:
            path, start, end = identity[0]
            if identity not in symbols:
                mapped = DECLARATIONS[kind]
                if mapped in ('class', 'enum', 'function', 'method') and not cursor.is_definition():
                    mapped = 'declaration'
                symbols[identity] = {'id': f'symbol:{len(symbols)}', 'path': str(path), 'start': start,
                                     'end': end, 'name': cursor.spelling, 'kind': mapped, 'parent': owner}
                if DECLARATIONS[kind] in ('function', 'method'):
                    symbols[identity]['signature'] = cursor.type.spelling
                usr = cursor.get_usr()
                if usr:
                    declarations[usr][identity] = cursor
            owner = symbols[identity]['id']
        if kind in REFERENCES or kind in ('CALL_EXPR', 'CXX_BASE_SPECIFIER', 'INCLUSION_DIRECTIVE'):
            cursors.append((cursor, owner))
        for child in cursor.get_children():
            collect_cursor(child, owner)

    for path in sources:
        if path.suffix.lower() not in ('.h', '.hpp'):
            collect_translations(path)
    for path in sorted(sources.keys() - seen_files - failed_files):
        collect_translations(path)
    failed_files -= seen_files

    relations = {}

    def add_relation(kind, location, start, end, owner, target):
        key = (kind, str(location), start, end, owner, target)
        relations[key] = {'kind': kind, 'path': str(location), 'start': start, 'end': end,
                          'source': owner, 'target': target}

    def named_site(cursor, name):
        path = input_path(cursor.location.file)
        if path is None:
            return None
        tokens = [token for token in cursor.get_tokens() if token.spelling == name
                  and input_path(token.location.file) == path]
        if not tokens:
            return None
        match = min(tokens, key=lambda token: abs(token.location.offset - cursor.location.offset))
        start, end = match.extent.start.offset, match.extent.end.offset
        return (path, start, end) if 0 <= start < end <= len(sources[path]) else None

    def target_id(cursor, prefer_definition=False):
        if cursor is None:
            return None
        declaration = symbols.get(cursor_id(cursor))
        if prefer_definition:
            definition = cursor.get_definition()
            if definition is not None:
                candidate = symbols.get(cursor_id(definition))
                if candidate:
                    return candidate['id']
            candidates = [symbols[key]['id'] for key, member in declarations.get(cursor.get_usr(), {}).items()
                          if member.is_definition()]
            if len(candidates) == 1:
                return candidates[0]
        return declaration['id'] if declaration else None

    for _, members in sorted(declarations.items()):
        for key, cursor in members.items():
            parent = cursor.semantic_parent
            parent_id = target_id(parent, prefer_definition=True)
            symbol = symbols[key]
            if parent_id and parent_id != symbol['id']:
                symbol['parent'] = parent_id
            if cursor.is_definition() and symbol['kind'] in ('function', 'method', 'class', 'enum'):
                site = named_site(cursor, cursor.spelling)
                if site:
                    for declaration, member in members.items():
                        if not member.is_definition():
                            add_relation('defines', *site, symbol['id'], symbols[declaration]['id'])

    for cursor, owner in cursors:
        path = input_path(cursor.location.file)
        owner = owner or str(path)
        kind = cursor.kind.name
        if kind == 'INCLUSION_DIRECTIVE':
            target = input_path(cursor.get_included_file())
            tokens = list(cursor.get_tokens())
            if target and tokens:
                last = tokens[-1]
                add_relation('imports', path, last.extent.start.offset, last.extent.end.offset, owner, str(target))
            continue
        related = cursor.referenced
        relation = {'CALL_EXPR': 'calls', 'CXX_BASE_SPECIFIER': 'inherits'}.get(kind, 'references')
        target = target_id(related, prefer_definition=relation != 'references')
        site = named_site(cursor, related.spelling) if related and related.spelling else None
        if target and site:
            add_relation(relation, *site, owner, target)
        elif relation != 'references' and (site := (site or cursor_site(cursor))):
            location, start, end = site
            diagnostics.append({'path': str(location), 'start': start, 'end': end,
                                'kind': f'{relation}_target_or_site_unresolved'})

    classified = {key[1:5] for key in relations if key[0] in ('calls', 'inherits')}
    if database_file is not None and sha256(database_file) != database_hash:
        raise ValueError('Clang compilation database changed during analysis')
    return {'backend': {'backend': 'libclang', 'version': VERSION, 'arguments': args,
                        'compilation_database': str(database_file) if database_file else None},
            'failed_files': [str(path) for path in sorted(failed_files)], 'diagnostics': diagnostics,
            'symbols': list(symbols.values()),
            'relations': [value for key, value in relations.items()
                          if key[0] != 'references' or key[1:5] not in classified]}
