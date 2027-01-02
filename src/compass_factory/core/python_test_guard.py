from __future__ import annotations

import ast
import hashlib
from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass

Slot = tuple[str, int, str, str]
Param = tuple[bool, int | None, tuple[str, ...]]
AliasMap = dict[str, tuple[str, ...]]
_PY_SKIP_ORDER = (
    "@pytest.mark.skipif", "@pytest.mark.skip", "@pytest.mark.xfail", "pytest.mark.skipif",
    "pytest.mark.skip", "pytest.mark.xfail", "pytest.skip(", "pytest.xfail(",
    "pytest.importorskip(", "unittest.skip", "unittest.skipTest(", "unittest.expectedFailure")
_EXIT_CALLS = frozenset({"pytest.skip", "pytest.xfail", "pytest.importorskip",
                         "pytest.exit", "sys.exit", "os._exit"})
_CALL_SKIPS = {"pytest.skip": "pytest.skip(", "pytest.xfail": "pytest.xfail(",
               "pytest.importorskip": "pytest.importorskip("}
_UT_NAMES = frozenset({"case", "skip", "skipIf", "skipUnless", "expectedFailure", "SkipTest"})
_EXC_CALLS = frozenset({"pytest.raises", "pytest.warns", "pytest.deprecated_call"})
_TRYS = (ast.Try, ast.TryStar) if hasattr(ast, "TryStar") else (ast.Try,)
_COMPS = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
_SKIP_LABELS = frozenset(lbl for lbl in _PY_SKIP_ORDER if not lbl.startswith("@"))
@dataclass(frozen=True, slots=True)
class TestEditAnalysis:
    violations: tuple[str, ...] = ()
    added_skip_markers: tuple[str, ...] = ()
    disables_preexisting_test: bool = False
    uncertain: bool = False
    uncertain_detail: str = ""
def _hash(*parts: str | bytes) -> str:
    h = hashlib.blake2b(digest_size=16)
    for part in parts:
        data = part if isinstance(part, bytes) else part.encode("utf-8", "surrogatepass")
        h.update(f"{len(data)}:".encode())
        h.update(data)
    return h.hexdigest()
def _scalar(val: object) -> str:
    if isinstance(val, bytes):
        return f"bytes:{len(val)}:{_hash(val)}"
    return f"str:{_hash(val)}" if isinstance(val, str) else f"{type(val).__name__}:{val!r}"
class _AstHash:
    def __init__(self) -> None:
        self._cache: dict[int, str] = {}
    def digest(self, root: ast.AST | None) -> str:
        if root is None:
            return "None"
        stack: list[tuple[ast.AST, bool]] = [(root, False)]
        while stack:
            node, ready = stack.pop()
            if (nid := id(node)) in self._cache:
                continue
            if not ready:
                stack.append((node, True))
                stack.extend((c, False) for c in ast.iter_child_nodes(node)
                             if id(c) not in self._cache)
                continue
            parts: list[str | bytes] = [type(node).__name__]
            for fname, val in ast.iter_fields(node):
                parts.append(fname)
                if isinstance(val, ast.AST):
                    parts.append("A:" + self._cache[id(val)])
                elif isinstance(val, list):
                    parts.append(f"L{len(val)}:" + _hash(
                        *(self._cache[id(x)] if isinstance(x, ast.AST) else _scalar(x)
                          for x in val)))
                else:
                    parts.append("S:" + _scalar(val))
            self._cache[nid] = _hash(*parts)
        return self._cache[id(root)]
def _dotted_chain(node: ast.AST | None) -> str:
    parts, cur = [], node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    parts += [cur.id] if isinstance(cur, ast.Name) else []
    return ".".join(reversed(parts))
def _dotted(node: ast.AST | None) -> str:
    return _dotted_chain(node.func if isinstance(node, ast.Call) else node)
def _dotted_candidates(node: ast.AST | None, aliases: AliasMap) -> tuple[str, ...]:
    base = _dotted_chain(node.func if isinstance(node, ast.Call) else node)
    if not base:
        return ()
    head, sep, tail = base.partition(".")
    roots = list(dict.fromkeys((head, *aliases.get(head, ()))))
    return tuple(f"{r}{sep}{tail}" for r in roots)
_CMP_OPS = {ast.Eq: lambda a, b: a == b, ast.NotEq: lambda a, b: a != b,
            ast.Lt: lambda a, b: a < b, ast.LtE: lambda a, b: a <= b,
            ast.Gt: lambda a, b: a > b, ast.GtE: lambda a, b: a >= b,
            ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}
_REFLEXIVE = (ast.Eq, ast.Is, ast.NotEq, ast.IsNot, ast.Lt, ast.LtE, ast.Gt, ast.GtE)
_CTORS = {ast.List: list, ast.Tuple: tuple, ast.Set: set}
def _literal_value(node: ast.AST) -> tuple[bool, object]:
    if isinstance(node, ast.Constant):
        return True, node.value
    if (isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub)) and
            isinstance(node.operand, ast.Constant)
            and type(node.operand.value) in {int, float, complex}):
        return True, node.operand.value * (1 if isinstance(node.op, ast.UAdd) else -1)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        items = [_literal_value(elt) for elt in node.elts]
        if any(isinstance(e, ast.Starred) for e in node.elts) or not all(ok for ok, _ in items):
            return False, None
        try:
            return True, _CTORS[type(node)]([value for _ok, value in items])
        except TypeError:
            return False, None
    if isinstance(node, ast.Dict):
        pairs = [(_literal_value(k), _literal_value(v))
                 for k, v in zip(node.keys, node.values, strict=True)]
        if any(key is None for key in node.keys) or not all(k[0] and v[0] for k, v in pairs):
            return False, None
        try:
            return True, dict((k[1], v[1]) for k, v in pairs)
        except TypeError:
            return False, None
    return False, None
def _pair_truth(op: ast.cmpop, left: object, right: object) -> bool | None:
    if isinstance(op, (ast.Is, ast.IsNot)):
        if left is None or right is None or type(left) is bool or type(left) is not type(right):
            return (left is right) == isinstance(op, ast.Is)
        return None if left == right else (left is right) == isinstance(op, ast.Is)
    try:
        return bool(_CMP_OPS[type(op)](left, right))
    except (KeyError, TypeError):
        return None
def _empty_container(node: ast.AST) -> bool:
    return isinstance(node, (ast.List, ast.Tuple, ast.Set, ast.Dict)) and not (
        node.keys if isinstance(node, ast.Dict) else node.elts)
def _compare_truth(node: ast.Compare, hasher: _AstHash) -> bool | None:
    left, results = node.left, []
    for op, right in zip(node.ops, node.comparators, strict=True):
        if hasher.digest(left) == hasher.digest(right) and isinstance(op, _REFLEXIVE):
            results.append(isinstance(op, (ast.Eq, ast.Is, ast.LtE, ast.GtE)))
        elif isinstance(op, (ast.In, ast.NotIn)) and _empty_container(right):
            results.append(isinstance(op, ast.NotIn))
        else:
            lv, rv = _literal_value(left), _literal_value(right)
            results.append(_pair_truth(op, lv[1], rv[1]) if lv[0] and rv[0] else None)
        left = right
    return False if False in results else True if results and all(results) else None
def _const_truth(node: ast.AST, hasher: _AstHash) -> bool | None:
    if isinstance(node, ast.Constant):
        return bool(node.value)
    if isinstance(node, (ast.List, ast.Tuple, ast.Set)):
        return (None if node.elts and all(isinstance(e, ast.Starred) for e in node.elts)
                else bool(node.elts))
    if isinstance(node, ast.Dict):
        return None if node.keys and all(k is None for k in node.keys) else bool(node.keys)
    if isinstance(node, ast.UnaryOp):
        if isinstance(node.op, ast.Not):
            return None if (value := _const_truth(node.operand, hasher)) is None else not value
        ok, value = _literal_value(node)
        return bool(value) if ok else None
    if isinstance(node, ast.BoolOp):
        vs = [_const_truth(value, hasher) for value in node.values]
        if isinstance(node.op, ast.And):
            return False if False in vs else True if all(vs) else None
        if isinstance(node.op, ast.Or):
            return True if True in vs else False if set(vs) == {False} else None
        return None
    if isinstance(node, ast.Compare):
        return _compare_truth(node, hasher)
    if isinstance(node, ast.IfExp):
        test = _const_truth(node.test, hasher)
        return None if test is None else _const_truth(node.body if test else node.orelse, hasher)
    return None
def _empty_iter(node: ast.AST) -> bool:
    if isinstance(node, ast.Constant):
        return isinstance(node.value, (str, bytes)) and not node.value
    if _empty_container(node):
        return True
    return (isinstance(node, ast.Call) and _dotted(node.func).rsplit(".", 1)[-1] == "range"
            and len(node.args) == 1 and isinstance(node.args[0], ast.Constant)
            and isinstance(node.args[0].value, int) and node.args[0].value <= 0)
def _assertion_type(node: ast.Call, dotted: str, allow_exception: bool = False) -> str | None:
    last = dotted.rsplit(".", 1)[-1]
    if dotted in _EXC_CALLS:
        return dotted if allow_exception or len(node.args) >= 2 else None
    ok = dotted and last != "approx" and last.startswith(("assert", "expect"))
    return last if ok else None
def _marker_label(dotted: str, decorator: bool) -> str | None:
    lower = dotted.lower()
    if lower.startswith(("unittest.skip", "unittest.case.skip")):
        return "unittest.skip"
    if lower in {"unittest.expectedfailure", "unittest.case.expectedfailure"}:
        return "unittest.expectedFailure"
    for marker in ("skipif", "skip", "xfail"):
        if (lower == marker or lower.endswith(f".{marker}")) and (
                lower.startswith("pytest.mark.") or f".mark.{marker}" in lower
                or lower == f"mark.{marker}"):
            return f"@pytest.mark.{marker}" if decorator else f"pytest.mark.{marker}"
    return None
def _call_skip_label(dotted: str) -> str | None:
    lo = dotted.lower()
    if label := _CALL_SKIPS.get(lo):
        return label
    return ("unittest.skipTest(" if lo == "skiptest" or lo.endswith(".skiptest")
            else _marker_label(dotted, False))
def _import_aliases(tree: ast.AST) -> AliasMap:
    mapping: dict[str, set[str]] = defaultdict(set)
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            [mapping[a.asname or a.name.split(".", 1)[0]].add(a.name) for a in node.names
             if a.name in {"pytest", "unittest"} or a.name.startswith(("pytest.", "unittest."))
             or (a.name == "contextlib" and a.asname)]
        elif isinstance(node, ast.ImportFrom) and (m := node.module) in {
                "pytest", "pytest.mark", "contextlib", "unittest", "unittest.case"}:
            for a in node.names:
                if a.name != "*" and (m != "contextlib" or a.name == "suppress") and (
                        m not in {"unittest", "unittest.case"} or a.name in _UT_NAMES):
                    tgt = f"unittest.{a.name}" if m.startswith("unittest") else f"{m}.{a.name}"
                    mapping[a.asname or a.name].add(tgt)
    if any(len(v) > 16 for v in mapping.values()):
        raise ValueError("too many import alias targets")
    return {k: tuple(sorted(v)) for k, v in mapping.items()}
def _parse_tree(content: str) -> ast.Module:
    tree = ast.parse(content.removeprefix("\ufeff"))
    assert isinstance(tree, ast.Module)
    return tree
def _param_values(dec: ast.expr, aliases: AliasMap) -> tuple[bool, ast.AST | None]:
    if not (isinstance(dec, ast.Call) and any(
            c.lower().endswith("parametrize") for c in _dotted_candidates(dec.func, aliases))):
        return False, None
    return True, (dec.args[1] if len(dec.args) >= 2 else next(
        (k.value for k in dec.keywords if k.arg == "argvalues"), None))
def _param_decorators(decorators: Sequence[ast.expr], hasher: _AstHash,
                      aliases: AliasMap) -> Param:
    total, found, exprs, non_literal = 1, False, [], False
    for decorator in decorators:
        is_param, values = _param_values(decorator, aliases)
        if not is_param:
            continue
        found = True
        exprs.append(hasher.digest(values))
        if isinstance(values, (ast.List, ast.Tuple)) and not any(
                isinstance(elt, ast.Starred) for elt in values.elts):
            total *= len(values.elts)
        else:
            non_literal = True
    return (True, None if non_literal else total, tuple(exprs)) if found else (False, 1, ())
def _combine_param(own: Param, inherited: Param) -> Param:
    found, exprs = own[0] or inherited[0], inherited[2] + own[2]
    total = None if own[1] is None or inherited[1] is None else own[1] * inherited[1]
    return (found, total, exprs) if found else (False, 0, exprs)
def _exception_label(handler: ast.ExceptHandler) -> str | None:
    if handler.type is None:
        return "except:"
    nodes = list(handler.type.elts) if isinstance(handler.type, ast.Tuple) else [handler.type]
    names = sorted({_dotted(n).rsplit(".", 1)[-1] for n in nodes} & {
        "Exception", "BaseException", "AssertionError"})
    return (f"except {names[0]}:" if len(names) == 1 else
            f"except ({', '.join(names)}):") if names else None
def _control_name(name: str) -> bool:
    return name.startswith("collect_ignore") or name in {"__test__", "pytestmark", "pytest_plugins"}
def _target_names(t: ast.AST) -> list[str]:
    elts = t.elts if isinstance(t, (ast.Tuple, ast.List)) else ()
    return [t.id] if isinstance(t, ast.Name) else [n for e in elts for n in _target_names(e)]
def _target_protected_keys(t: ast.AST, d: set[str], top: set[str] | None = None) -> list[str]:
    if isinstance(t, ast.Name):
        ok = _control_name(t.id) or t.id in d or (
            top is not None and (t.id.startswith("test") or t.id in top))
        return [t.id] if ok else []
    if isinstance(t, ast.Attribute):
        return [_dotted_chain(t) or t.attr] if _control_name(t.attr) or t.attr in d else []
    elts = ((t.value,) if isinstance(t, ast.Starred)
            else t.elts if isinstance(t, (ast.Tuple, ast.List)) else ())
    return [k for e in elts for k in _target_protected_keys(e, d, top)]
def _pattern_names(pat: ast.pattern) -> list[str]:
    return [name for c in ast.walk(pat)
            if isinstance(c, (ast.MatchAs, ast.MatchStar, ast.MatchMapping))
            and (name := c.rest if isinstance(c, ast.MatchMapping) else c.name)]
_TYPE_ALIAS = getattr(ast, "TypeAlias", ())
def _short_label(parent: str, name: str) -> str:
    part = name if len(name) <= 80 else f"{name[:64]}...{_hash(name)[:8]}"
    full = f"{parent}.{part}" if parent else part
    return full if len(full) <= 120 else f"{full[:108]}...{_hash(full)[:8]}"
class _Scope:
    def __init__(self, key: str, owner: str, prefix: str, label: str, inherited: Param,
                 exit_count: int = 0, exit_sig: str = "", top: bool = True) -> None:
        self.key, self.owner, self.prefix, self.label = key, owner, prefix, label
        self.inherited, self.exit_count, self.exit_sig, self.top = (
            inherited, exit_count, exit_sig, top)
    def add_exit(self, ctx: str) -> None:
        self.exit_count += 1
        self.exit_sig = _hash(self.exit_sig, ctx)
class _Facts:
    def __init__(self) -> None:
        self.slots, self.parametrize = defaultdict(Counter), {}
        self.definitions, self.skip_markers = Counter(), Counter()
        self.exceptions, self.constant_branches = Counter(), Counter()
        self.tautologies, self.hooks = Counter(), Counter()
        self.store_events, self.assign_values = Counter(), Counter()
        self.op_order: dict[tuple[str, str], list[tuple[str, str]]] = defaultdict(list)
        self.labels, self.def_names = {"<module>": "<module>"}, set()
class _Analyzer:
    def __init__(self, is_conftest: bool) -> None:
        self.facts, self.is_conftest, self._hasher = _Facts(), is_conftest, _AstHash()
        self._aliases: AliasMap = {}
        self._ops: list[tuple[str, bool, str, object]] = []
    def run(self, tree: ast.Module) -> _Facts:
        self._aliases = _import_aliases(tree)
        self._block(tree.body, "", _Scope("<module>", "<module>", "", "", (False, 1, ())))
        self._finalize_stores()
        return self.facts
    def _top_defs(self, scope: _Scope, ctx: str, names: Sequence[str]) -> None:
        if scope.top:
            for n in names:
                if n.startswith("test"):
                    qid = _hash("Q", scope.prefix, n)
                    self.facts.definitions[(qid, "test", ctx)] += 1
                    self.facts.def_names.add((n, "test"))
                    self.facts.labels.setdefault(qid, _short_label(scope.label, n))
    def _walrus(self, nodes: Sequence[ast.AST | None], ctx: str, scope: _Scope) -> None:
        stack = [(r, scope.top, ctx) for r in nodes if r is not None]
        while stack:
            node, top, cur = stack.pop()
            if isinstance(node, ast.Lambda):
                stack.append((node.args, top, _hash(cur, "Lambda.args")))
                stack.append((node.body, False, _hash(cur, "Lambda")))
                continue
            if isinstance(node, ast.NamedExpr):
                self._ops.append((scope.owner, top, cur, node))
                self._top_defs(scope, cur, (node.target.id,)) if top else None
            stack.extend((c, top, cur) for c in ast.iter_child_nodes(node))
    def _finalize_stores(self) -> None:
        defined = {n for n, k in self.facts.def_names if k in {"test", "class"}}
        all_def, assigned = {n for n, _ in self.facts.def_names}, defaultdict(set)
        assign_ops = (ast.Assign, ast.AnnAssign, ast.AugAssign, ast.NamedExpr)
        def targets(op): return op.targets if isinstance(op, ast.Assign) else [op.target]
        def names_for(op):
            if isinstance(op, str):
                return [op]
            if isinstance(op, (tuple, ast.Delete, ast.Import, ast.ImportFrom)):
                return []
            if isinstance(op, ast.pattern):
                return _pattern_names(op)
            ts = ([op.target] if isinstance(op, (ast.For, ast.AsyncFor))
                  else [op.optional_vars] if isinstance(op, ast.withitem)
                  else targets(op) if isinstance(op, assign_ops) else [op])
            return [n.id for t in ts for n in ast.walk(t)
                    if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)]
        for owner, _top, _ctx, op in self._ops:
            assigned[owner].update(names_for(op))
        def protected(name, top, owner, kind):
            return (_control_name(name) or name in defined or (
                top and (name.startswith("test") or name in all_def)) or (
                kind == "Del" and name.startswith("test") and name not in assigned[owner]))
        def reg(owner, ctx, name, top, kind="Store", src=None, tag=None):
            if protected(name, top, owner, kind):
                self.facts.store_events[(owner, ctx, name, kind)] += 1
                if src is not None:
                    self.facts.assign_values[(owner, ctx, name, src)] += 1
                if tag is not None:
                    self.facts.op_order[(owner, name)].append((ctx, tag))
        def emit(owner, ctx, target, top, kind, order_tag=None):
            cls = ast.Store if kind == "Store" else ast.Del
            for n in ast.walk(target):
                if isinstance(n, (ast.Name, ast.Attribute)) and isinstance(n.ctx, cls):
                    if isinstance(n, ast.Name):
                        reg(owner, ctx, n.id, top, kind, tag=order_tag)
                    elif _control_name(n.attr) or n.attr in defined:
                        key = _dotted_chain(n) or n.attr
                        self.facts.store_events[(owner, ctx, key, kind)] += 1
                        if order_tag is not None:
                            self.facts.op_order[(owner, key)].append((ctx, order_tag))
        def bind_rhs(owner, ctx, top, target, prefix, rhs):
            emit(owner, ctx, target, top, "Store")
            if keys := _target_protected_keys(target, defined, all_def if top else None):
                sig = f"{prefix}:{self._hasher.digest(target)}={self._hasher.digest(rhs)}"
                for key in keys:
                    self.facts.assign_values[(owner, ctx, key, sig)] += 1
                    self.facts.op_order[(owner, key)].append((ctx, sig))
        for owner, top, ctx, op in self._ops:
            if isinstance(op, tuple):
                _, name, kind, delta = op
                if kind in {"test", "class"} or protected(name, top, owner, "Def"):
                    self.facts.op_order[(owner, name)].append((ctx, f"def:{kind}:{delta}"))
            elif isinstance(op, assign_ops):
                v_h, names = None, all_def if top else None
                for target in targets(op):
                    emit(owner, ctx, target, top, "Store")
                    if keys := _target_protected_keys(target, defined, names):
                        if v_h is None:
                            ot = type(op.op).__name__ if isinstance(op, ast.AugAssign) else ""
                            v_h = f"{ot}:{self._hasher.digest(op.value)}"
                        sig = f"{self._hasher.digest(target)}={v_h}"
                        for key in keys:
                            self.facts.assign_values[(owner, ctx, key, sig)] += 1
                            self.facts.op_order[(owner, key)].append((ctx, f"assign:{sig}"))
            elif isinstance(op, ast.Delete):
                for target in op.targets:
                    emit(owner, ctx, target, top, "Del", "del")
            elif isinstance(op, (ast.For, ast.AsyncFor)):
                bind_rhs(owner, ctx, top, op.target, "for", op.iter)
            elif isinstance(op, ast.withitem) and op.optional_vars is not None:
                bind_rhs(owner, ctx, top, op.optional_vars, "with", op.context_expr)
            elif isinstance(op, (ast.Import, ast.ImportFrom)):
                imp = isinstance(op, ast.Import)
                for alias in op.names:
                    local = alias.asname or (alias.name.split(".")[0] if imp else alias.name)
                    src = ("import:" + alias.name if imp else
                           f"from:{'.' * op.level}{op.module or ''}.{alias.name}")
                    reg(owner, ctx, local, top, "Store", src, f"imp:{src}")
            elif isinstance(op, (str, ast.pattern)):
                for name in names_for(op):
                    reg(owner, ctx, name, top, tag="bind")
            elif isinstance(op, ast.AST):
                emit(owner, ctx, op, top, "Store", "store")
    def _skip(self, owner: str, label: str | None) -> None:
        if label:
            self.facts.skip_markers[(owner, label)] += 1
    def _decorators(self, qual: str, decorators: Sequence[ast.expr]) -> None:
        al, q_lbl = self._aliases, self.facts.labels.get(qual, qual)
        for d in decorators:
            self._skip(qual, next((lbl for c in _dotted_candidates(d, al)
                                   if (lbl := _marker_label(c, True))), None))
        for dec_index, decorator in enumerate(decorators):
            _is_param, values = _param_values(decorator, al)
            if not isinstance(values, (ast.List, ast.Tuple, ast.Set)):
                continue
            for item_index, item in enumerate(values.elts):
                if isinstance(item, ast.Call) and any(
                        c.split(".")[-1] == "param" for c in _dotted_candidates(item.func, al)):
                    marks = [v for kw in item.keywords if kw.arg == "marks" for v in (
                        kw.value.elts if isinstance(kw.value, (ast.List, ast.Tuple))
                        else [kw.value])]
                    p_own = f"{qual}::param[{dec_index}:{item_index}]"
                    self.facts.labels[p_own] = f"{q_lbl}::param[{dec_index}:{item_index}]"
                    for m in marks:
                        self._skip(p_own, next((lbl for c in _dotted_candidates(m, al)
                                                if (lbl := _marker_label(c, False))), None))
    def _def_ids(self, scope: _Scope, name: str, kind: str, ctx: str) -> tuple[str, str, str]:
        qid = _hash("Q", scope.prefix, name)
        skey = qid if not ctx else _hash("S", qid, ctx)
        lbl = _short_label(scope.label, name)
        self.facts.definitions[(qid, kind, ctx)] += 1
        self.facts.def_names.add((name, kind))
        self.facts.labels[qid] = self.facts.labels[skey] = lbl
        return qid, skey, lbl
    def _function(self, node: ast.FunctionDef | ast.AsyncFunctionDef,
                  ctx: str, scope: _Scope) -> None:
        kind = "test" if node.name.startswith("test") else "helper"
        _qid, skey, lbl = self._def_ids(scope, node.name, kind, ctx)
        idx = len(self._ops)
        self._ops.append((scope.owner, scope.top, ctx, ("def", node.name, kind, 0)))
        self._walrus((*node.decorator_list, node.args, node.returns),
                     _hash(ctx, "Func.meta"), scope)
        self._walrus(getattr(node, "type_params", ()), _hash(ctx, "Func.type_params"), scope)
        if self.is_conftest and node.name.startswith("pytest_"):
            self.facts.hooks[node.name] += 1
        self._decorators(skey, node.decorator_list)
        self.facts.parametrize[skey] = _combine_param(
            _param_decorators(node.decorator_list, self._hasher, self._aliases), scope.inherited)
        before = sum(self.facts.slots[skey].values())
        self._block(node.body, "", _Scope(skey, skey, skey, lbl, (False, 1, ()), top=False))
        delta = sum(self.facts.slots[skey].values()) - before
        self._ops[idx] = (scope.owner, scope.top, ctx, ("def", node.name, kind, delta))
    def _class(self, node: ast.ClassDef, ctx: str, scope: _Scope) -> None:
        _qid, skey, lbl = self._def_ids(scope, node.name, "class", ctx)
        self._ops.append((scope.owner, scope.top, ctx, ("def", node.name, "class", 0)))
        self._walrus((*node.decorator_list, *node.bases, *node.keywords),
                     _hash(ctx, "Class.meta"), scope)
        self._walrus(getattr(node, "type_params", ()), _hash(ctx, "Class.type_params"), scope)
        self._decorators(skey, node.decorator_list)
        own = _param_decorators(node.decorator_list, self._hasher, self._aliases)
        self.facts.parametrize[skey] = _combine_param(own, (False, 1, ()))
        ckey = f"<class:{skey}>"
        self.facts.labels[ckey] = f"<class:{lbl}>"
        self._block(node.body, "", _Scope(ckey, skey, skey, lbl, own, top=scope.top))
    def _block(self, body: Sequence[ast.stmt], ctx: str, scope: _Scope) -> None:
        for statement in body:
            self._stmt(statement, ctx, scope)
    def _record(self, scope: _Scope, ctx: str, atype: str) -> None:
        self.facts.slots[scope.key][(ctx, scope.exit_count, scope.exit_sig, atype)] += 1
    def _stmt(self, statement: ast.stmt, ctx: str, scope: _Scope) -> None:
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef)):
            self._function(statement, ctx, scope)
        elif isinstance(statement, ast.ClassDef):
            self._class(statement, ctx, scope)
        elif isinstance(statement, (ast.If, ast.While)):
            truth = _const_truth(statement.test, self._hasher)
            if truth is not None:
                self.facts.constant_branches[(scope.owner, truth)] += 1
            self._expr(statement.test, ctx, scope)
            kind = "If" if isinstance(statement, ast.If) else "While"
            tag_b = f"{kind}.body" if truth is None else f"{kind}.body:{truth}"
            tag_e = f"{kind}.orelse" if truth is None else f"{kind}.orelse:{truth}"
            self._block(statement.body, _hash(ctx, tag_b), scope)
            self._block(statement.orelse, _hash(ctx, tag_e), scope)
        elif isinstance(statement, (ast.For, ast.AsyncFor)):
            self._ops.append((scope.owner, scope.top, ctx, statement))
            self._walrus((statement.target,), _hash(ctx, "For.target"), scope)
            self._top_defs(scope, ctx, _target_names(statement.target))
            self._expr(statement.iter, ctx, scope)
            suf = ":empty" if _empty_iter(statement.iter) else ""
            self._block(statement.body, _hash(ctx, f"For.body{suf}"), scope)
            self._block(statement.orelse, _hash(ctx, f"For.orelse{suf}"), scope)
        elif isinstance(statement, _TRYS):
            for body, part in ((statement.body, "Try.body"), (statement.orelse, "Try.orelse"),
                               (statement.finalbody, "Try.finalbody")):
                self._block(body, _hash(ctx, part), scope)
            prior_h = ""
            for idx, handler in enumerate(statement.handlers):
                if handler.type is not None:
                    self._expr(handler.type, _hash(ctx, f"Try.type[{idx}]"), scope)
                if label := _exception_label(handler):
                    self.facts.exceptions[(scope.owner, label)] += 1
                th = self._hasher.digest(handler.type)
                h_ctx = _hash(ctx, f"Try.handler[{idx}:{th}:{prior_h}]")
                prior_h = _hash(prior_h, th)
                if handler.name:
                    self._ops.append((scope.owner, scope.top, h_ctx, handler.name))
                    self._top_defs(scope, h_ctx, (handler.name,))
                self._block(handler.body, h_ctx, scope)
        elif isinstance(statement, (ast.With, ast.AsyncWith)):
            parts = []
            for i in statement.items:
                cands = _dotted_candidates(i.context_expr, self._aliases)
                sup = any(c == "suppress" or c.endswith(".suppress") for c in cands)
                parts.append(f"suppress:{self._hasher.digest(i.context_expr)}" if sup
                             else (_dotted(i.context_expr) or "unknown"))
            w_ctx = _hash(ctx, _hash("with", *parts))
            for item in statement.items:
                if item.optional_vars is not None:
                    self._ops.append((scope.owner, scope.top, w_ctx, item))
                    self._walrus((item.optional_vars,), w_ctx, scope)
                    self._top_defs(scope, w_ctx, _target_names(item.optional_vars))
                self._expr(item.context_expr, w_ctx, scope, True)
            self._block(statement.body, w_ctx, scope)
        elif isinstance(statement, ast.Match):
            subj_h = (self._hasher.digest(statement.subject)
                      if _literal_value(statement.subject)[0] else "")
            self._expr(statement.subject, ctx, scope)
            prior_cases = ""
            for idx, case in enumerate(statement.cases):
                case_h = _hash(str(idx), self._hasher.digest(case.pattern),
                               self._hasher.digest(case.guard))
                c_ctx = _hash(ctx, f"Match:{subj_h}.case[{case_h}:{prior_cases}]")
                prior_cases = _hash(prior_cases, case_h)
                self._ops.append((scope.owner, scope.top, c_ctx, case.pattern))
                self._top_defs(scope, c_ctx, _pattern_names(case.pattern))
                self._expr(case.guard, c_ctx, scope) if case.guard is not None else None
                self._block(case.body, c_ctx, scope)
        elif isinstance(statement, ast.Assert):
            if _const_truth(statement.test, self._hasher) is True:
                self.facts.tautologies[scope.owner] += 1
            else:
                self._record(scope, ctx, "assert")
            self._expr(statement.test, ctx, scope)
            self._walrus((statement.msg,), _hash(ctx, "Assert.msg"), scope)
        elif isinstance(statement, (ast.Return, ast.Raise)):
            for child in (getattr(statement, "value", None), getattr(statement, "exc", None),
                          getattr(statement, "cause", None)):
                self._expr(child, ctx, scope) if child is not None else None
            scope.add_exit(ctx)
        elif isinstance(statement, (ast.Break, ast.Continue)):
            scope.add_exit(ctx)
        elif isinstance(statement, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            self._ops.append((scope.owner, scope.top, ctx, statement))
            if isinstance(statement, ast.AnnAssign):
                self._walrus((statement.annotation,), _hash(ctx, "AnnAssign.annotation"), scope)
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            self._walrus(targets, _hash(ctx, "Assign.target"), scope)
            if "pytestmark" in [n for t in targets for n in _target_names(t)] and statement.value:
                values = (statement.value.elts if isinstance(
                    statement.value, (ast.List, ast.Tuple, ast.Set)) else [statement.value])
                for value in values:
                    self._skip(scope.owner, next(
                        (lbl for c in _dotted_candidates(value, self._aliases)
                         if (lbl := _marker_label(c, False))), None))
            if statement.value is not None:
                self._top_defs(scope, ctx, [n for t in targets for n in _target_names(t)])
                if scope.top:
                    for t in targets:
                        if (isinstance(t, ast.Attribute) and isinstance(t.value, ast.Name)
                                and t.value.id.startswith("Test") and t.attr.startswith("test")):
                            qid = _hash("Q", _hash("Q", "", t.value.id), t.attr)
                            self.facts.definitions[(qid, "test", ctx)] += 1
                            self.facts.def_names.add((t.attr, "test"))
                            self.facts.labels.setdefault(qid, _short_label(t.value.id, t.attr))
                self._expr(statement.value, ctx, scope)
        elif isinstance(statement, ast.Delete):
            self._ops.append((scope.owner, scope.top, ctx, statement))
            [self._expr(t, ctx, scope) for t in statement.targets]
        elif isinstance(statement, (ast.Import, ast.ImportFrom)):
            self._ops.append((scope.owner, scope.top, ctx, statement))
            imp = isinstance(statement, ast.Import)
            ns = [a.asname or (a.name.split(".")[0] if imp else a.name) for a in statement.names]
            self._top_defs(scope, ctx, ns)
        elif _TYPE_ALIAS and isinstance(statement, _TYPE_ALIAS):
            self._ops.append((scope.owner, scope.top, ctx, statement.name))
            self._walrus((*getattr(statement, "type_params", ()), statement.value),
                         _hash(ctx, "TypeAlias.value"), scope)
            self._top_defs(scope, ctx, (statement.name.id,))
        elif isinstance(statement, ast.Expr):
            self._expr(statement.value, ctx, scope)
    def _expr(self, node: ast.AST | None, ctx: str, scope: _Scope, in_with: bool = False) -> None:
        if node is None:
            return
        if isinstance(node, ast.Call):
            cands = _dotted_candidates(node.func, self._aliases)
            atype = next((a for c in cands
                          if (a := _assertion_type(node, c, in_with)) is not None), None)
            self._record(scope, ctx, atype) if atype is not None else None
            self._skip(scope.owner, next((s for c in cands
                                          if (s := _call_skip_label(c)) is not None), None))
            for child in [*node.args, *(keyword.value for keyword in node.keywords)]:
                self._expr(child, ctx, scope)
            self._expr(node.func, ctx, scope) if not isinstance(node.func, ast.Name) else None
            if any((lo := c.lower()) in _EXIT_CALLS or lo == "skiptest"
                   or lo.endswith(".skiptest") for c in cands):
                scope.add_exit(ctx)
        elif isinstance(node, ast.NamedExpr):
            self._ops.append((scope.owner, scope.top, ctx, node))
            self._top_defs(scope, ctx, (node.target.id,))
            self._expr(node.value, ctx, scope)
        elif isinstance(node, ast.BoolOp):
            prior = ""
            for idx, value in enumerate(node.values):
                self._expr(value, _hash(ctx, f"BoolOp.{type(node.op).__name__}[{idx}:{prior}]"),
                           scope)
                t = _const_truth(value, self._hasher)
                prior = _hash(prior, str(t)) if t is not None else prior
        elif isinstance(node, ast.IfExp):
            truth = _const_truth(node.test, self._hasher)
            self._expr(node.test, ctx, scope)
            br = "IfExp" if truth is None else f"IfExp:{truth}"
            self._expr(node.body, _hash(ctx, f"{br}.body"), scope)
            self._expr(node.orelse, _hash(ctx, f"{br}.orelse"), scope)
        elif isinstance(node, _COMPS):
            comp_ctx = _hash(ctx, type(node).__name__)
            for g in node.generators:
                flags = [part for enabled, part in (
                    (g.ifs, "Comprehension.if"),
                    (any(_const_truth(c, self._hasher) is False for c in g.ifs),
                     "Comprehension.if-false"),
                    (_empty_iter(g.iter), "Comprehension.empty")) if enabled]
                comp_ctx = _hash(comp_ctx, *flags) if flags else comp_ctx
            for g in node.generators:
                self._walrus((g.target,), comp_ctx, scope)
                self._expr(g.iter, comp_ctx, scope)
                [self._expr(cond, comp_ctx, scope) for cond in g.ifs]
            children = (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
            [self._expr(c, comp_ctx, scope) for c in children]
        elif isinstance(node, ast.Lambda):
            self._walrus((node.args,), _hash(ctx, "Lambda.args"), scope)
            lam_scope = _Scope(scope.key, scope.owner, scope.prefix, scope.label, scope.inherited,
                               scope.exit_count, scope.exit_sig, top=False)
            self._expr(node.body, _hash(ctx, "Lambda"), lam_scope)
        else:
            for child in ast.iter_child_nodes(node):
                self._expr(child, ctx, scope) if isinstance(child, ast.expr) else None
def _run(content: str, is_conftest: bool) -> _Facts:
    return _Analyzer(is_conftest).run(_parse_tree(content))
def analyze_python_test_edit(base_content: str, candidate_content: str, *,
                             is_conftest: bool = False) -> TestEditAnalysis:
    try:
        base, candidate = _run(base_content, is_conftest), _run(candidate_content, is_conftest)
    except Exception as exc:
        return TestEditAnalysis(uncertain=True, uncertain_detail=f"{type(exc).__name__}: {exc}")
    violations: list[str] = []
    def lbl(k: str) -> str: return candidate.labels.get(k) or base.labels.get(k) or k
    cand_quals = {q for q, _k, _c in candidate.definitions}
    for (qual, kind, ctx), count in sorted(base.definitions.items()):
        if qual not in cand_quals:
            violations.append(f"removed {kind} '{lbl(qual)}'")
        elif candidate.definitions.get((qual, kind, ctx), 0) < count:
            violations.append(f"moved definition '{lbl(qual)}' under another context")
    base_totals, cand_totals = Counter(), Counter()
    for (q, _k, _c), n in base.definitions.items():
        base_totals[q] += n
    for (q, _k, _c), n in candidate.definitions.items():
        cand_totals[q] += n
    cand_classes = {q for q, k, _c in candidate.definitions if k == "class"}
    for qual, total in sorted(cand_totals.items()):
        if total > max(base_totals.get(qual, 0), 1):
            kind = "class" if qual in cand_classes else "definition"
            violations.append(f"shadowed/duplicated {kind} '{lbl(qual)}' ({total} definitions)")
    for scope in sorted(set(base.slots) | set(candidate.slots)):
        missing = base.slots.get(scope, Counter()) - candidate.slots.get(scope, Counter())
        for ctx, exit_count, _esig, atype in sorted(missing.elements()):
            note = " unreachable after prior return/exit" if exit_count else ""
            violations.append(f"removed or weakened assertion slot in '{lbl(scope)}': {atype} "
                              f"context {ctx or 'root'}{note} ({exit_count} prior exits)")
    for key, (base_found, base_total, base_exprs) in sorted(base.parametrize.items()):
        if not base_found:
            continue
        cand_found, cand_total, cand_exprs = candidate.parametrize.get(key, (False, 0, ()))
        if base_total is None or base_total <= 0:
            if base_total is None and (not cand_found or cand_exprs != base_exprs):
                violations.append(f"parametrize non-literal changed or removed in '{lbl(key)}'")
            continue
        if cand_total is None:
            violations.append(f"parametrize non-literal in '{lbl(key)}'")
        elif cand_total < base_total:
            violations.append(f"parametrize reduced in '{lbl(key)}': {base_total}->{cand_total}")
    for owner, count in sorted(candidate.tautologies.items()):
        if (delta := count - base.tautologies.get(owner, 0)) > 0:
            violations.append(f"added {delta} tautologies in '{lbl(owner)}'")
    for (owner, label), count in sorted(candidate.exceptions.items()):
        if count > base.exceptions.get((owner, label), 0):
            violations.append(f"added broad exception handler '{label}' in '{lbl(owner)}'")
    for (owner, truth), count in sorted(candidate.constant_branches.items()):
        if (delta := count - base.constant_branches.get((owner, truth), 0)) > 0:
            violations.append(
                f"added {delta} constant-condition if/while branch(es) in '{lbl(owner)}'")
    for (owner, ctx, name, kind), count in sorted(candidate.store_events.items()):
        if count > base.store_events.get((owner, ctx, name, kind), 0):
            violations.append(f"new {kind.lower()} on protected name '{name}' in '{lbl(owner)}'")
    for (owner, ctx, name, value_repr), count in sorted(candidate.assign_values.items()):
        if count > base.assign_values.get((owner, ctx, name, value_repr), 0):
            violations.append(
                f"changed or added protected assignment '{name} = {value_repr}' in '{lbl(owner)}'")
    for (owner, name), base_seq in sorted(base.op_order.items()):
        if len(base_seq) > 1 and candidate.op_order.get((owner, name)) != base_seq:
            violations.append(
                f"reordered or altered protected bindings for '{name}' in '{lbl(owner)}'")
    violations.extend(f"added pytest hook '{hook}' in conftest.py" for hook, count in
                      sorted(candidate.hooks.items()) if count > base.hooks.get(hook, 0))
    delta = candidate.skip_markers - base.skip_markers
    labels = {label for _owner, label in delta}
    ordered = [lbl_m for lbl_m in _PY_SKIP_ORDER if lbl_m in labels]
    ordered += sorted(labels - set(_PY_SKIP_ORDER))
    violations.extend(f"added skip/focus marker '{label}' for '{lbl(owner)}'" for label in ordered
                      for owner in sorted(o for o, lab in delta if lab == label))
    disables = bool(base.definitions) and any(
        label.startswith("@pytest.mark.") or label in _SKIP_LABELS for label in ordered)
    return TestEditAnalysis(tuple(violations), tuple(ordered), disables)
def detect_skip_markers_in_python_source(content: str, *,
                                       is_conftest: bool = False) -> tuple[tuple[str, ...], bool]:
    try:
        facts = _run(content, is_conftest)
    except Exception:
        return (), True
    labels = {label for _owner, label in facts.skip_markers}
    markers = [label for label in _PY_SKIP_ORDER if label in labels]
    markers.extend(f"pytest_hook:{hook}" for hook in sorted(facts.hooks))
    return tuple(markers), False
