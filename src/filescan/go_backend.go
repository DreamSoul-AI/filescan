// FileScan adapter for the Go parser and type checker.
package main

import (
	"bufio"
	"encoding/json"
	"fmt"
	"go/ast"
	"go/build"
	"go/importer"
	"go/parser"
	"go/token"
	"go/types"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
)

type request struct {
	Root    string
	Inputs  []string
	Version string
}

type site struct {
	Path  string `json:"path"`
	Start int    `json:"start"`
	End   int    `json:"end"`
}

type symbol struct {
	site
	ID     string `json:"id"`
	Name   string `json:"name"`
	Kind   string `json:"kind"`
	Parent string `json:"parent"`
}

type relation struct {
	site
	Kind   string `json:"kind"`
	Source string `json:"source"`
	Target string `json:"target"`
}

type diagnostic struct {
	site
	Kind    string `json:"kind"`
	Message string `json:"message,omitempty"`
}

type sourcePackage struct {
	path     string
	files    []*ast.File
	info     types.Info
	checked  *types.Package
	checking bool
}

type result struct {
	Backend     map[string]string `json:"backend"`
	Failed      []string          `json:"failed_files"`
	Diagnostics []diagnostic      `json:"diagnostics"`
	Symbols     []symbol          `json:"symbols"`
	Relations   []relation        `json:"relations"`
}

type scanner struct {
	fileSet  *token.FileSet
	packages map[string]*sourcePackage
	external types.Importer
	byObject map[types.Object]string
	byNode   map[ast.Node]string
	output   result
}

func moduleName(root string) (string, error) {
	file, err := os.Open(filepath.Join(root, "go.mod"))
	if os.IsNotExist(err) {
		return "filescan.local", nil
	}
	if err != nil {
		return "", err
	}
	defer file.Close()
	scan := bufio.NewScanner(file)
	for scan.Scan() {
		parts := strings.Fields(scan.Text())
		if len(parts) >= 2 && parts[0] == "module" {
			if strings.HasPrefix(parts[1], "\"") {
				return strconv.Unquote(parts[1])
			}
			return parts[1], nil
		}
	}
	if err := scan.Err(); err != nil {
		return "", err
	}
	return "", fmt.Errorf("go.mod has no module directive")
}

func (scan *scanner) location(node ast.Node) site {
	file := scan.fileSet.File(node.Pos())
	return site{file.Name(), file.Offset(node.Pos()), file.Offset(node.End())}
}

func (scan *scanner) parse(input request, module string) ([]*sourcePackage, error) {
	var ordered []*sourcePackage
	for _, name := range input.Inputs {
		directory := filepath.Dir(name)
		match, err := build.Default.MatchFile(directory, filepath.Base(name))
		if err != nil || !match {
			scan.output.Failed = append(scan.output.Failed, name)
			message := "file excluded by the active GOOS, GOARCH or build tags"
			if err != nil {
				message = err.Error()
			}
			scan.output.Diagnostics = append(scan.output.Diagnostics, diagnostic{site{Path: name}, "build_constraint", message})
			continue
		}
		file, err := parser.ParseFile(scan.fileSet, name, nil, parser.SkipObjectResolution)
		if err != nil {
			scan.output.Failed = append(scan.output.Failed, name)
			scan.output.Diagnostics = append(scan.output.Diagnostics, diagnostic{site{Path: name}, "syntax_error", err.Error()})
			continue
		}
		relative, err := filepath.Rel(input.Root, directory)
		if err != nil {
			return nil, err
		}
		packagePath := module
		if relative != "." {
			packagePath += "/" + filepath.ToSlash(relative)
		}
		if strings.HasSuffix(name, "_test.go") && strings.HasSuffix(file.Name.Name, "_test") {
			packagePath += "_test"
		}
		pkg := scan.packages[packagePath]
		if pkg == nil {
			pkg = &sourcePackage{path: packagePath}
			scan.packages[packagePath] = pkg
			ordered = append(ordered, pkg)
		}
		pkg.files = append(pkg.files, file)
	}
	return ordered, nil
}

func (scan *scanner) Import(path string) (*types.Package, error) {
	pkg := scan.packages[path]
	if pkg == nil {
		return scan.external.Import(path)
	}
	if pkg.checking {
		return nil, fmt.Errorf("import cycle at %s", path)
	}
	if pkg.checked != nil {
		return pkg.checked, nil
	}
	pkg.checking = true
	pkg.info = types.Info{
		Defs:  make(map[*ast.Ident]types.Object),
		Uses:  make(map[*ast.Ident]types.Object),
		Types: make(map[ast.Expr]types.TypeAndValue),
	}
	settings := types.Config{Importer: scan, Sizes: types.SizesFor("gc", build.Default.GOARCH), Error: func(err error) {
		location := site{}
		if issue, ok := err.(types.Error); ok {
			position := scan.fileSet.PositionFor(issue.Pos, false)
			location = site{position.Filename, position.Offset, position.Offset}
		}
		scan.output.Diagnostics = append(scan.output.Diagnostics, diagnostic{location, "type_check", err.Error()})
	}}
	checked, err := settings.Check(path, scan.fileSet, pkg.files, &pkg.info)
	pkg.checking = false
	if checked == nil {
		return nil, err
	}
	pkg.checked = checked
	return checked, nil
}

func (scan *scanner) addSymbol(pkg *sourcePackage, node ast.Node, name *ast.Ident, kind string) {
	id := fmt.Sprintf("symbol:%d", len(scan.output.Symbols))
	scan.output.Symbols = append(scan.output.Symbols, symbol{site: scan.location(node), ID: id, Name: name.Name, Kind: kind})
	scan.byNode[node] = id
	if object := pkg.info.Defs[name]; object != nil {
		scan.byObject[object] = id
	}
}

func (scan *scanner) declarations(pkg *sourcePackage) {
	for _, file := range pkg.files {
		for _, declaration := range file.Decls {
			switch node := declaration.(type) {
			case *ast.FuncDecl:
				kind := "function"
				if node.Recv != nil {
					kind = "method"
				}
				scan.addSymbol(pkg, node, node.Name, kind)
			case *ast.GenDecl:
				for _, spec := range node.Specs {
					switch item := spec.(type) {
					case *ast.TypeSpec:
						scan.addSymbol(pkg, item, item.Name, "type")
					case *ast.ValueSpec:
						kind := "variable"
						if node.Tok == token.CONST {
							kind = "constant"
						}
						for _, name := range item.Names {
							scan.addSymbol(pkg, name, name, kind)
						}
					}
				}
			}
		}
	}
}

func calleeName(expression ast.Expr) *ast.Ident {
	switch node := expression.(type) {
	case *ast.Ident:
		return node
	case *ast.SelectorExpr:
		return node.Sel
	case *ast.ParenExpr:
		return calleeName(node.X)
	case *ast.IndexExpr:
		return calleeName(node.X)
	case *ast.IndexListExpr:
		return calleeName(node.X)
	default:
		return nil
	}
}

func (scan *scanner) bindings(pkg *sourcePackage, file *ast.File) {
	filePath := scan.location(file).Path
	for _, spec := range file.Imports {
		name, _ := strconv.Unquote(spec.Path.Value)
		if target := scan.packages[name]; target != nil {
			for _, imported := range target.files {
				scan.output.Relations = append(scan.output.Relations, relation{
					scan.location(spec.Path), "imports", filePath, scan.location(imported).Path})
			}
		}
	}
	owners := []string{filePath}
	classified := make(map[*ast.Ident]bool)
	ast.Inspect(file, func(node ast.Node) bool {
		if node == nil {
			owners = owners[:len(owners)-1]
			return false
		}
		owner := owners[len(owners)-1]
		if id := scan.byNode[node]; id != "" {
			owner = id
		}
		owners = append(owners, owner)
		switch item := node.(type) {
		case *ast.CallExpr:
			if pkg.info.Types[item.Fun].IsType() {
				break
			}
			name := calleeName(item.Fun)
			if name == nil {
				scan.output.Diagnostics = append(scan.output.Diagnostics, diagnostic{scan.location(item.Fun), "call_target_unresolved", ""})
				break
			}
			object := pkg.info.Uses[name]
			function, ok := object.(*types.Func)
			if ok && scan.byObject[function] != "" {
				scan.output.Relations = append(scan.output.Relations, relation{scan.location(name), "calls", owner, scan.byObject[function]})
			} else {
				scan.output.Diagnostics = append(scan.output.Diagnostics, diagnostic{scan.location(name), "call_target_outside_inputs_or_unresolved", ""})
			}
			classified[name] = true
		case *ast.Ident:
			if id := scan.byObject[pkg.info.Uses[item]]; id != "" && !classified[item] {
				scan.output.Relations = append(scan.output.Relations, relation{scan.location(item), "references", owner, id})
			}
		}
		return true
	})
}

func (scan *scanner) receiverOwners(packages []*sourcePackage) {
	byID := make(map[string]*symbol)
	for index := range scan.output.Symbols {
		item := &scan.output.Symbols[index]
		byID[item.ID] = item
	}
	for _, pkg := range packages {
		for name, object := range pkg.info.Defs {
			function, ok := object.(*types.Func)
			if !ok {
				continue
			}
			method := byID[scan.byObject[function]]
			receiver := function.Type().(*types.Signature).Recv()
			if method == nil || receiver == nil {
				continue
			}
			typ := types.Unalias(receiver.Type())
			if ptr, ok := typ.(*types.Pointer); ok {
				typ = types.Unalias(ptr.Elem())
			}
			if named, ok := typ.(*types.Named); ok {
				method.Parent = scan.byObject[named.Origin().Obj()]
			}
			if method.Parent == "" {
				scan.output.Diagnostics = append(scan.output.Diagnostics, diagnostic{scan.location(name), "receiver_type_not_in_inputs", ""})
			}
		}
	}
}

func run(input request) error {
	if runtime.Version() != input.Version {
		return fmt.Errorf("expected %s, found %s", input.Version, runtime.Version())
	}
	module, err := moduleName(input.Root)
	if err != nil {
		return err
	}
	scan := scanner{fileSet: token.NewFileSet(), packages: make(map[string]*sourcePackage), external: importer.Default(),
		byObject: make(map[types.Object]string), byNode: make(map[ast.Node]string),
		output: result{Backend: map[string]string{"backend": "go/parser and go/types", "version": runtime.Version(),
			"module": module, "goos": build.Default.GOOS, "goarch": build.Default.GOARCH},
			Failed: []string{}, Diagnostics: []diagnostic{}, Symbols: []symbol{}, Relations: []relation{}}}
	packages, err := scan.parse(input, module)
	if err != nil {
		return err
	}
	for _, pkg := range packages {
		_, _ = scan.Import(pkg.path)
		scan.declarations(pkg)
	}
	scan.receiverOwners(packages)
	for _, pkg := range packages {
		for _, file := range pkg.files {
			scan.bindings(pkg, file)
		}
	}
	return json.NewEncoder(os.Stdout).Encode(scan.output)
}

func main() {
	var input request
	err := json.NewDecoder(os.Stdin).Decode(&input)
	if err == nil {
		err = run(input)
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
