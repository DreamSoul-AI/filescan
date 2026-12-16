/* Project JavaScript, TypeScript and TSX through the TypeScript compiler API. */
'use strict';

const fs = require('node:fs');
const path = require('node:path');

function scan(ts, request) {
    const canonical = name => {
        const absolute = path.resolve(name);
        return ts.sys.useCaseSensitiveFileNames ? absolute : absolute.toLowerCase();
    };
    const inputs = new Map(request.inputs.map(name => [canonical(name), name]));
    let options = {
        allowJs: true, checkJs: true, noEmit: true, target: ts.ScriptTarget.ES2022,
        module: ts.ModuleKind.NodeNext, jsx: ts.JsxEmit.Preserve, types: [],
    };
    let projectReferences;
    const diagnosticText = diagnostic => ts.flattenDiagnosticMessageText(diagnostic.messageText, '\n');
    if (request.config) {
        const read = ts.readConfigFile(request.config, ts.sys.readFile);
        if (read.error) throw new Error(diagnosticText(read.error));
        const parsed = ts.parseJsonConfigFileContent(
            read.config, ts.sys, path.dirname(request.config),
            {allowJs: true, noEmit: true}, request.config,
        );
        const configurationErrors = parsed.errors.filter(error => error.code !== 18003);
        if (configurationErrors.length) throw new Error(configurationErrors.map(diagnosticText).join('\n'));
        options = parsed.options;
        projectReferences = parsed.projectReferences;
    }

    const program = ts.createProgram({rootNames: request.inputs, options, projectReferences});
    const checker = program.getTypeChecker();
    const failed_files = [];
    const diagnostics = [];
    const sourceFiles = new Map();
    const symbols = [];
    const symbolIds = new Map();
    const relations = [];
    const call_candidates = [];

    for (const [key, file] of inputs) {
        const source = program.getSourceFile(file);
        if (!source) {
            failed_files.push(file);
            diagnostics.push({path: file, kind: 'missing_ast'});
            continue;
        }
        const raw = fs.readFileSync(file);
        const hasBom = raw.subarray(0, 3).equals(Buffer.from([0xef, 0xbb, 0xbf]));
        const offsets = [hasBom ? 3 : 0];
        const lines = source.getLineStarts();
        for (let i = 1; i < lines.length; i++) {
            offsets.push(offsets[i - 1] + Buffer.byteLength(source.text.slice(lines[i - 1], lines[i])));
        }
        sourceFiles.set(key, {file, source, lines, offsets});
        const syntax = program.getSyntacticDiagnostics(source);
        if (syntax.length) failed_files.push(file);
        for (const issue of [...syntax, ...program.getSemanticDiagnostics(source)]) {
            diagnostics.push({path: file, kind: 'compiler', code: issue.code, message: diagnosticText(issue),
                ...(issue.start === undefined ? {} : {start: byteOffset(source, issue.start)})});
        }
    }
    for (const issue of program.getOptionsDiagnostics()) {
        diagnostics.push({kind: 'compiler_option', code: issue.code, message: diagnosticText(issue)});
    }

    function byteOffset(source, offset) {
        const {lines, offsets} = sourceFiles.get(canonical(source.fileName));
        const {line} = source.getLineAndCharacterOfPosition(offset);
        return offsets[line] + Buffer.byteLength(source.text.slice(lines[line], offset));
    }

    function location(node, source) {
        return {path: inputs.get(canonical(source.fileName)),
            start: byteOffset(source, node.getStart(source)), end: byteOffset(source, node.end)};
    }

    function symbolKind(node) {
        if (ts.isClassLike(node)) return 'class';
        if (ts.isInterfaceDeclaration(node)) return 'interface';
        if (ts.isEnumDeclaration(node)) return 'enum';
        if (ts.isTypeAliasDeclaration(node)) return 'type';
        if (ts.isModuleDeclaration(node)) return 'namespace';
        if (ts.isVariableDeclaration(node) && ts.isIdentifier(node.name)) {
            const init = node.initializer;
            if (init && ts.isClassExpression(init)) return 'class';
            return init && (ts.isArrowFunction(init) || ts.isFunctionExpression(init)) ? 'function' : 'variable';
        }
        if (ts.isFunctionDeclaration(node)) return node.body ? 'function' : 'declaration';
        if (ts.isFunctionExpression(node)) return 'function';
        if (ts.isMethodDeclaration(node) || ts.isMethodSignature(node) || ts.isConstructorDeclaration(node)
                || ts.isGetAccessor(node) || ts.isSetAccessor(node)) return node.body ? 'method' : 'declaration';
        if (ts.isPropertyDeclaration(node) || ts.isPropertySignature(node) || ts.isEnumMember(node)) return 'property';
        return null;
    }

    function collect(node, source, parent) {
        const kind = symbolKind(node);
        const name = node.name?.getText(source) ?? (ts.isConstructorDeclaration(node) ? 'constructor' : null);
        const nestedInitializer = node.parent && ts.isVariableDeclaration(node.parent) && node.parent.initializer === node;
        if (kind && name && !nestedInitializer) {
            const id = `symbol:${symbols.length}`;
            symbols.push({...location(node, source), id, parent, name, kind,
                ...(node.name ? {selection: location(node.name, source)} : {})});
            symbolIds.set(node, id);
            if (ts.isVariableDeclaration(node) && node.initializer && kind !== 'variable') {
                symbolIds.set(node.initializer, id);
            }
            parent = id;
        }
        ts.forEachChild(node, child => collect(child, source, parent));
    }

    function targetAt(node, relation) {
        let symbol = checker.getSymbolAtLocation(node);
        if (!symbol) return null;
        if (symbol.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
        const declarations = symbol.declarations ?? [];
        if (relation === 'imports') {
            const file = declarations.find(ts.isSourceFile);
            if (file) return inputs.get(canonical(file.fileName));
        }
        const targets = new Set(declarations.map(declaration => symbolIds.get(declaration)).filter(Boolean));
        return targets.size === 1 ? targets.values().next().value : null;
    }

    function emit(owner, target, kind, site, source) {
        if (target && site.getWidth(source)) {
            relations.push({...location(site, source), source: owner, target, kind});
        }
    }

    function unresolved(kind, site, source) {
        if (site.getWidth(source)) diagnostics.push({...location(site, source), kind});
    }

    function expressionName(node) {
        return ts.isPropertyAccessExpression(node) ? node.name : node;
    }

    function moduleImport(owner, specifier, source) {
        const module = ts.resolveModuleName(specifier.text, source.fileName, options, ts.sys).resolvedModule;
        const target = targetAt(specifier, 'imports') ?? (module && inputs.get(canonical(module.resolvedFileName)));
        emit(owner, target, 'imports', specifier, source);
        if (!target) unresolved('import_target_outside_inputs_or_unresolved', specifier, source);
    }

    function relate(node, source, owner, classified) {
        owner = symbolIds.get(node) ?? owner;
        if (ts.isImportDeclaration(node) || ts.isExportDeclaration(node)) {
            const specifier = node.moduleSpecifier;
            if (specifier && ts.isStringLiteralLike(specifier)) moduleImport(owner, specifier, source);
            if (ts.isImportDeclaration(node)) {
                const bindings = node.importClause?.namedBindings;
                for (const entry of bindings && ts.isNamedImports(bindings) ? bindings.elements : []) {
                    emit(owner, targetAt(entry.name, 'references'), 'imports', entry.propertyName ?? entry.name, source);
                }
                const defaultName = node.importClause?.name;
                if (defaultName) emit(owner, targetAt(defaultName, 'references'), 'imports', defaultName, source);
            }
            return;
        }
        if (ts.isImportEqualsDeclaration(node) && ts.isExternalModuleReference(node.moduleReference)) {
            const specifier = node.moduleReference.expression;
            if (specifier && ts.isStringLiteralLike(specifier)) moduleImport(owner, specifier, source);
            return;
        }
        if (ts.isCallExpression(node) && node.arguments.length === 1 && ts.isStringLiteralLike(node.arguments[0])) {
            const callee = node.expression;
            const requireSymbol = ts.isIdentifier(callee) && callee.text === 'require'
                ? checker.getSymbolAtLocation(callee) : null;
            const moduleLoader = callee.kind === ts.SyntaxKind.ImportKeyword
                || (ts.isIdentifier(callee) && callee.text === 'require' && !requireSymbol?.declarations?.length);
            if (moduleLoader) {
                moduleImport(owner, node.arguments[0], source);
                return;
            }
        }
        if (ts.isCallExpression(node) || ts.isNewExpression(node)) {
            const isCreation = ts.isNewExpression(node);
            const kind = isCreation ? 'creates' : 'calls';
            const site = expressionName(node.expression);
            const signature = checker.getResolvedSignature(node);
            const declaration = signature?.getDeclaration();
            const target = isCreation ? targetAt(site, kind) : symbolIds.get(declaration);
            emit(owner, target, kind, site, source);
            if (!isCreation && ts.isIdentifier(site) && site.getWidth(source)) {
                call_candidates.push({...location(site, source), source: owner, target: target ?? null});
            }
            if (!target) unresolved(`${isCreation ? 'creation' : 'call'}_target_outside_inputs_or_unresolved`, site, source);
            classified.add(site);
        }
        if (ts.isExpressionWithTypeArguments(node) && ts.isHeritageClause(node.parent)
                && node.parent.token === ts.SyntaxKind.ExtendsKeyword) {
            const site = expressionName(node.expression);
            const target = targetAt(site, 'inherits');
            emit(owner, target, 'inherits', site, source);
            if (!target) unresolved('inheritance_target_outside_inputs_or_unresolved', site, source);
            classified.add(site);
        }
        if (ts.isIdentifier(node) && !ts.isDeclarationName(node) && !classified.has(node)) {
            emit(owner, targetAt(node, 'references'), 'references', node, source);
        }
        ts.forEachChild(node, child => relate(child, source, owner, classified));
    }

    const accepted = [...sourceFiles.values()].filter(({file}) => !failed_files.includes(file));
    for (const {source} of accepted) collect(source, source, null);
    for (const {file, source} of accepted) relate(source, source, file, new Set());
    return {backend: {backend: 'TypeScript Compiler API', version: ts.version, config: request.config},
        failed_files, diagnostics, symbols, relations, call_candidates};
}

try {
    const userRequest = JSON.parse(fs.readFileSync(0, 'utf8'));
    const ts = require(process.argv[2]);
    if (ts.version !== userRequest.version) throw new Error(`Expected TypeScript ${userRequest.version}, found ${ts.version}`);
    process.stdout.write(JSON.stringify(scan(ts, userRequest)));
} catch (error) {
    process.stderr.write(`${error.message}\n`);
    process.exitCode = 1;
}
