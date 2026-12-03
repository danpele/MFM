"""
nb_deps.py -- complete the self-contained Quantlet notebooks with the definitions they use (6 Nov 2026)
=====================================================================================================
The builders copy selected functions into each notebook with inspect.getsource. When a chapter module later calls
a new helper or constant, the copied code no longer runs on its own (NameError on Colab). After a build, this step
finds the names that are used but never defined in the notebook (pyflakes) and inserts their top-level definitions
from the chapter's own modules, transitively, in one cell placed before the first cell that needs them.

Usage at the end of build_quantlets.py:  import nb_deps; nb_deps.complete(HERE)
Modelarea Pietelor Financiare - Daniel Traian PELE
"""
import ast
import builtins
import glob
import json
import os
import re

from pyflakes import api as _api, messages as _msg
from pyflakes import reporter as _rep

SKIP_MODULES = ('build_', 'export_interactive', 'nb_deps')
NEVER = {'HERE', 'ROOT', 'REPO'}   # module paths: each notebook defines its own
HEADING = '## Further definitions used above'


class _Collect(_rep.Reporter):
    def __init__(self):
        self.names = []

    def flake(self, m):
        if isinstance(m, _msg.UndefinedName):
            self.names.append(m.message_args[0])

    def unexpectedError(self, *a):
        pass

    def syntaxError(self, *a):
        pass


def _undefined(code):
    r = _Collect()
    _api.check(code, 'nb', r)
    return [n for n in dict.fromkeys(r.names) if not hasattr(builtins, n)]


ALIASES = set()


def _strip(src):
    if not ALIASES:
        return src
    return re.sub(r'\b(' + '|'.join(sorted(ALIASES)) + r')\.(?=[A-Za-z_])(?!T\b)', '', src)


def _index(folder, keep=None):
    """name -> (source, order) for top-level defs, classes, assignments and imports of the chapter modules.
    keep(module_name) -> bool restricts the modules searched (seminar notebooks: public modules only)."""
    out = {}
    for path in sorted(glob.glob(os.path.join(folder, '*.py'))):
        base = os.path.basename(path)
        if base.startswith(SKIP_MODULES) or (keep and not keep(os.path.splitext(base)[0])):
            continue
        try:
            text = open(path, encoding='utf-8').read()
            tree = ast.parse(text)
        except (SyntaxError, UnicodeDecodeError):
            continue
        seen = {}      # function name -> source of the latest definition so far (for `_original_f = f` overrides)
        for node in tree.body:
            names = []
            if (isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name)
                    and isinstance(node.value, ast.Name) and node.value.id in seen):
                # alias kept before f is redefined: keep that earlier version under the alias name
                new, old = node.targets[0].id, node.value.id
                fsrc = re.sub(r'^def ' + old + r'\(', 'def ' + new + '(', seen[old], count=1)
                out.setdefault(new, (fsrc, len(out)))
                continue
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names = [node.name]
                if not isinstance(node, ast.ClassDef) and not node.decorator_list:
                    seen[node.name] = ast.get_source_segment(text, node)
            elif isinstance(node, ast.Assign):
                names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                names = [node.target.id]
            elif isinstance(node, (ast.Import, ast.ImportFrom)):
                loc = _local(folder)
                if isinstance(node, ast.ImportFrom) and (node.level or (node.module or '').split('.')[0] in loc):
                    continue
                if isinstance(node, ast.Import) and any(a.name.split('.')[0] in loc for a in node.names):
                    ALIASES.update(a.asname or a.name for a in node.names)
                    continue
                names = [(a.asname or a.name).split('.')[0] for a in node.names]
            src = ast.get_source_segment(text, node)
            if node.decorator_list if hasattr(node, 'decorator_list') else False:
                src = '\n'.join('@' + ast.get_source_segment(text, d) for d in node.decorator_list) + '\n' + src
            for n in names:
                out.setdefault(n, (src, len(out)))
    return out


def _local(folder):
    return {os.path.splitext(os.path.basename(p))[0] for p in glob.glob(os.path.join(folder, '*.py'))}


def _code(nb):
    return '\n\n'.join(''.join(c['source']) for c in nb['cells'] if c['cell_type'] == 'code'
                       and not ''.join(c['source']).lstrip().startswith(('!', '%')))


def _executes(code, names):
    """True if the cell evaluates one of the names when it runs (module level, default arguments, decorators),
    not only inside function bodies."""
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return any(n in code for n in names)
    exprs = []
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            exprs += node.decorator_list + node.args.defaults + [d for d in node.args.kw_defaults if d is not None]
        elif isinstance(node, ast.ClassDef):
            exprs += node.decorator_list + node.bases
        else:
            exprs.append(node)
    return any(isinstance(x, ast.Name) and x.id in names for e in exprs for x in ast.walk(e))


def complete_notebook(path, index):
    with open(path, encoding='utf-8') as f:
        nb = json.load(f)
    cells = nb['cells']
    # drop a cell added by an earlier run of this step
    for i, c in enumerate(cells):
        if c['cell_type'] == 'markdown' and ''.join(c['source']).strip() == HEADING:
            del cells[i:i + 2]
            break
    added, chunks = set(), []
    while True:
        code = _code(nb) + '\n\n' + '\n\n'.join(chunks)
        miss = [n for n in _undefined(code) if n in index and n not in added and n not in NEVER]
        if not miss:
            break
        for n in miss:
            added.add(n)
        srcs = sorted({index[n] for n in miss}, key=lambda t: t[1])
        chunks = [_strip(s) for s, _ in sorted({index[n] for n in added}, key=lambda t: t[1])]
    if not chunks:
        return []
    if any(re.search(r'\bHERE\b', c) for c in chunks):     # the module folder: the notebook's own folder
        chunks.insert(0, "HERE = globals().get('HERE', '.')")
    # place the cell before the first code cell that mentions one of the added names
    # before the run section (functions are called there), or earlier if a cell evaluates one of the names itself
    run = [i for i, c in enumerate(cells) if c['cell_type'] == 'markdown' and ''.join(c['source']).strip().startswith('## Run')]
    code_idx = [i for i, c in enumerate(cells) if c['cell_type'] == 'code']
    first = run[-1] if run else code_idx[-1]
    for i, c in enumerate(cells[:first]):
        if c['cell_type'] == 'code' and _executes(''.join(c['source']), added):
            first = i
            break
    imports = [s for s in chunks if s.startswith(('import ', 'from '))]
    rest = [s for s in chunks if s not in imports]
    body = '\n'.join(imports) + ('\n\n\n' if imports and rest else '') + '\n\n\n'.join(rest)
    md = {'cell_type': 'markdown', 'metadata': {}, 'source': HEADING}
    cc = {'cell_type': 'code', 'metadata': {}, 'source': body, 'outputs': [], 'execution_count': None}
    for k in ('id',):
        if k in cells[0]:
            md[k], cc[k] = 'nbdeps-md', 'nbdeps-code'
    cells[first:first] = [md, cc]
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(nb, f, ensure_ascii=False, indent=1)
        f.write('\n')
    return sorted(added)


PRIVATE_MODULE = re.compile(r'^(seminar\d+|sem\d+|c3_reference)|private|solution')


def complete_seminar(folder, path, allow=()):
    """Student seminar notebook (public): complete it from the chapter's PUBLIC modules only.

    Seminar modules (seminarN.py, seminarN_explainers.py, *private*, *solution*) hold the answers of the
    [Proposed] exercises, so they are never searched, except for the names listed in `allow` (definitions used by
    [Solved] exercises, checked by hand). The cell is placed before the first code cell that uses an added name
    (student notebooks have no Run section)."""
    index = _index(folder, keep=lambda m: not PRIVATE_MODULE.search(m))
    if allow:
        for k, v in _index(folder, keep=lambda m: bool(PRIVATE_MODULE.search(m))).items():
            if k in allow and k not in index:
                index[k] = (v[0], len(index) + v[1])
    with open(path, encoding='utf-8') as f:
        nb = json.load(f)
    cells = nb['cells']
    for i, c in enumerate(cells):
        if c['cell_type'] == 'markdown' and ''.join(c['source']).strip() == HEADING:
            del cells[i:i + 2]
            break
    added, chunks = set(), []
    while True:
        code = _code(nb) + '\n\n' + '\n\n'.join(chunks)
        miss = [n for n in _undefined(code) if n in index and n not in added and n not in NEVER]
        if not miss:
            break
        added.update(miss)
        chunks = list(dict.fromkeys(_strip(s) for s, _ in sorted({index[n] for n in added}, key=lambda t: t[1])))
    if not chunks:
        return []
    first = next(i for i, c in enumerate(cells) if c['cell_type'] == 'code' and any(
        re.search(r'\b' + re.escape(n) + r'\b', ''.join(c['source'])) for n in added))
    imports = [s for s in chunks if s.startswith(('import ', 'from '))]
    rest = [s for s in chunks if s not in imports]
    body = '\n'.join(imports) + ('\n\n\n' if imports and rest else '') + '\n\n\n'.join(rest)
    md = {'cell_type': 'markdown', 'metadata': {}, 'source': HEADING}
    cc = {'cell_type': 'code', 'metadata': {}, 'source': body, 'outputs': [], 'execution_count': None}
    if 'id' in cells[0]:
        md['id'], cc['id'] = 'nbdeps-md', 'nbdeps-code'
    cells[first:first] = [md, cc]
    with open(path, 'w', encoding='utf-8') as f:
        json.dump(nb, f, ensure_ascii=False, indent=1)
        f.write('\n')
    print('nb_deps (seminar)', os.path.basename(path), ', '.join(sorted(added)))
    return sorted(added)


def complete(folder, only=None):
    index = _index(folder)
    for path in sorted(glob.glob(os.path.join(folder, 'MFM_*', '*.ipynb'))):
        name = os.path.basename(os.path.dirname(path))
        if (only and name not in only) or 'sem' in name.lower():   # seminar notebooks: reviewed separately (solutions)
            continue
        added = complete_notebook(path, index)
        if added:
            print('nb_deps', os.path.basename(path), ', '.join(added))
