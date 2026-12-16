"""Rust and Ruby syntax backends with explicit limits on semantic binding."""
from importlib import import_module
from importlib.metadata import version
from pathlib import Path


VERSION = '0.25.2'
GRAMMARS = {'rust': '0.24.2', 'ruby': '0.23.1'}
SYMBOLS = {
    'rust': {'mod_item': 'namespace', 'struct_item': 'class', 'enum_item': 'enum',
             'union_item': 'class', 'trait_item': 'interface', 'type_item': 'type',
             'const_item': 'constant', 'static_item': 'variable', 'function_item': 'function',
             'function_signature_item': 'declaration', 'macro_definition': 'macro'},
    'ruby': {'module': 'namespace', 'class': 'class', 'method': 'method', 'singleton_method': 'method'},
}


def scan_tree_sitter(root, sources, language):
    from tree_sitter import Language, Parser

    grammar_version = GRAMMARS[language]
    if version('tree-sitter') != VERSION or version(f'tree-sitter-{language}') != grammar_version:
        raise ValueError(f'expected tree-sitter {VERSION} and {language} grammar {grammar_version}')
    grammar = import_module(f'tree_sitter_{language}')
    parser = Parser(Language(grammar.language()))
    failed_files = []
    diagnostics = []
    symbols = []
    relations = []
    call_candidates = [];

    def site(path, node):
        return {'path': str(path), 'start': node.start_byte, 'end': node.end_byte}

    def emit_import(path, owner, candidates, node):
        if len(candidates) == 1:
            relations.append({**site(path, node), 'source': owner or str(path),
                              'target': str(candidates[0]), 'kind': 'imports'})
        else:
            diagnostics.append({**site(path, node), 'kind': 'module_file_missing_or_ambiguous'})

    trees = {}
    for path, content in sources.items():
        tree = parser.parse(content)
        if tree.root_node.has_error:
            failed_files.append(path)
            diagnostics.append({'path': str(path), 'kind': 'syntax_error'})
        else:
            trees[path] = tree

    def collect(path, top):
        local_types = {}
        for child in top.named_children:
            if child.type in ('struct_item', 'enum_item', 'union_item', 'trait_item'):
                name = child.child_by_field_name('name')
                if name:
                    local_types.setdefault(name.text, []).append(f'symbol:{path}:{child.start_byte}')

        def visit(node, owner, direct=False, method=False):
            name = node.child_by_field_name('name')
            kind = SYMBOLS[language].get(node.type)
            if kind and name:
                if kind == 'function' and method:
                    kind = 'method'
                identifier = f'symbol:{path}:{node.start_byte}'
                symbol = {**site(path, node), 'id': identifier, 'kind': kind,
                          'name': name.text.decode('utf-8'), 'parent': owner, 'selection': site(path, name)}
                if node.type == 'method':
                    symbol['separator'] = '#'
                if node.type == 'singleton_method':
                    receiver = node.child_by_field_name('object')
                    symbol['singleton'] = receiver is not None and receiver.type == 'self'
                    if receiver is not None and receiver.type != 'self':
                        symbol['name'] = receiver.text.decode('utf-8') + '.' + symbol['name']
                        diagnostics.append({**site(path, receiver), 'kind': 'ruby_singleton_receiver_not_resolved'})
                symbols.append(symbol)
                owner = identifier

            if language == 'rust':
                if node.type == 'impl_item':
                    target = node.child_by_field_name('type')
                    if target:
                        exact = local_types.get(target.text, []) if direct and target.type == 'type_identifier' else []
                        if len(exact) == 1:
                            owner = exact[0]
                        else:
                            identifier = f'symbol:{path}:{node.start_byte}'
                            symbols.append({**site(path, node), 'id': identifier, 'kind': 'implementation',
                                            'name': target.text.decode('utf-8'), 'parent': owner})
                            owner = identifier
                            diagnostics.append({**site(path, target), 'kind': 'impl_type_not_locally_resolved'})
                    body = node.child_by_field_name('body')
                    if body:
                        for member in body.named_children:
                            visit(member, owner, method=True)
                    return
                if node.type == 'mod_item' and name and node.child_by_field_name('body') is None:
                    previous = node.prev_named_sibling
                    while previous and previous.type in ('line_comment', 'block_comment'):
                        previous = previous.prev_named_sibling
                    if (direct and path.parent == root and path.name in ('lib.rs', 'main.rs', 'mod.rs')
                            and (previous is None or previous.type != 'attribute_item')):
                        stem = name.text.decode('utf-8')
                        files = [candidate for candidate in (path.parent / f'{stem}.rs', path.parent / stem / 'mod.rs')
                                 if candidate in trees]
                        emit_import(path, owner, files, name)
                    else:
                        diagnostics.append({**site(path, name), 'kind': 'module_resolution_requires_crate_context'})
                if node.type in ('macro_invocation', 'use_declaration'):
                    diagnostics.append({**site(path, node), 'kind': 'semantic_resolution_requires_rust_analyzer'})
                if node.type == 'call_expression':
                    callee = node.child_by_field_name('function')
                    if callee:
                        callee = callee.child_by_field_name('name') or callee.child_by_field_name('field') or callee
                        diagnostics.append({**site(path, callee), 'kind': 'rust_call_target_unresolved'})
                        if callee.type in ('identifier', 'field_identifier'):
                            call_candidates.append({**site(path, callee), 'source': owner or str(path), 'target': None})
            else:
                if node.type == 'call':
                    operation = node.child_by_field_name('method')
                    arguments = node.child_by_field_name('arguments')
                    literal = arguments.named_children if arguments is not None else []
                    if (operation is not None and operation.text == b'require_relative'
                            and node.child_by_field_name('receiver') is None and len(literal) == 1
                            and literal[0].type == 'string' and len(literal[0].named_children) == 1
                            and literal[0].named_children[0].type == 'string_content'):
                        value = literal[0].named_children[0]
                        relative = Path(value.text.decode('utf-8'))
                        target = (path.parent / relative).resolve()
                        if not relative.suffix:
                            target = target.with_suffix('.rb')
                        emit_import(path, owner, [target] if target in trees else [], value)
                    else:
                        diagnostics.append({**site(path, operation if operation is not None else node),
                                            'kind': 'ruby_call_target_unresolved'})
                        receiver = node.child_by_field_name('receiver')
                        if operation and receiver and receiver.type == 'constant':
                            call_candidates.append({**site(path, operation), 'source': owner or str(path), 'target': None,
                                                    'receiver': receiver.text.decode('utf-8')})
                base = node.child_by_field_name('superclass') if node.type == 'class' else None
                if base:
                    diagnostics.append({**site(path, base), 'kind': 'ruby_superclass_target_unresolved'})

            for child in node.named_children:
                visit(child, owner, direct=node == top)

        visit(top, None)

    for path, tree in trees.items():
        collect(path, tree.root_node)
    return {'backend': {'backend': 'tree-sitter', 'version': VERSION,
                        'grammar': language, 'grammar_version': grammar_version},
            'failed_files': [str(path) for path in failed_files], 'diagnostics': diagnostics,
            'symbols': symbols, 'relations': relations, 'call_candidates': call_candidates}
