from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Set

from mc_migrator.phase2_ast.java_model import parse_java_file


@dataclass
class ClassSymbolInfo:
    fqn: str
    simple_name: str
    package_name: str
    superclass_fqn: Optional[str] = None
    interfaces_fqns: List[str] = field(default_factory=list)
    field_types: Dict[str, str] = field(default_factory=dict)
    method_return_types: Dict[str, str] = field(default_factory=dict)  # method_name -> return_type_fqn


@dataclass
class ProjectIndex:
    """Índice multi-archivo de jerarquía de herencia, campos y tipos de retorno de métodos del mod."""

    classes_by_fqn: Dict[str, ClassSymbolInfo] = field(default_factory=dict)
    classes_by_simple: Dict[str, List[ClassSymbolInfo]] = field(default_factory=dict)
    type_aliases: Dict[str, str] = field(default_factory=dict)

    def canonicalize(self, fqn: Optional[str]) -> Optional[str]:
        if not fqn:
            return None
        return self.type_aliases.get(fqn, fqn)

    def get_ancestors(self, class_fqn: Optional[str]) -> Set[str]:
        if not class_fqn:
            return set()
        visited: Set[str] = set()
        stack: List[str] = [class_fqn]
        while stack:
            cur = stack.pop()
            canon = self.canonicalize(cur) or cur
            if canon in visited:
                continue
            visited.add(canon)
            if cur != canon:
                visited.add(cur)

            info = self.classes_by_fqn.get(cur) or self.classes_by_fqn.get(canon)
            if info is None and "." not in cur:
                cands = self.classes_by_simple.get(cur, [])
                if len(cands) == 1:
                    info = cands[0]
            if info:
                if info.superclass_fqn:
                    stack.append(info.superclass_fqn)
                for iface in info.interfaces_fqns:
                    stack.append(iface)
        return visited

    def is_subtype_of(self, class_fqn: Optional[str], target_fqn: str) -> bool:
        if not class_fqn:
            return False
        if class_fqn == target_fqn or self.canonicalize(class_fqn) == target_fqn:
            return True
        return target_fqn in self.get_ancestors(class_fqn)

    def lookup_field_type(self, owner_fqn: Optional[str], field_name: str) -> Optional[str]:
        if not owner_fqn:
            return None
        for anc in self.get_ancestors(owner_fqn):
            info = self.classes_by_fqn.get(anc)
            if info and field_name in info.field_types:
                return self.canonicalize(info.field_types[field_name])
        return None

    def lookup_method_return_type(self, owner_fqn: Optional[str], method_name: str) -> Optional[str]:
        """Busca el tipo de retorno de un método definido en una clase del mod o sus ancestros."""
        if not owner_fqn:
            return None
        for anc in self.get_ancestors(owner_fqn):
            info = self.classes_by_fqn.get(anc)
            if info and method_name in info.method_return_types:
                return self.canonicalize(info.method_return_types[method_name])
        return None


def _extract_primary_class_name(tokens, header_end_idx: int) -> Optional[str]:
    n = len(tokens)
    for i in range(header_end_idx, n):
        if tokens[i].value in ("class", "interface", "enum", "record") and i + 1 < n and tokens[i + 1].kind == "IDENT":
            return tokens[i + 1].value
    return None


def build_project_index(
    java_files: List[Path],
    type_aliases: Optional[Dict[str, str]] = None,
) -> ProjectIndex:
    """Construye un ProjectIndex recorriendo todos los archivos `.java` del mod."""
    index = ProjectIndex(type_aliases=dict(type_aliases or {}))

    for jf in java_files:
        try:
            source = jf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        ast = parse_java_file(source)
        simple = ast.primary_class_name or _extract_primary_class_name(ast.tokens, ast.header_token_end_idx)
        if not simple:
            continue
        pkg = ast.package_name or ""
        fqn = f"{pkg}.{simple}" if pkg else simple

        super_fqn = ast.superclass_fqn
        if super_fqn and "." not in super_fqn and pkg and super_fqn not in ast.simple_to_fqn:
            super_fqn = f"{pkg}.{super_fqn}"

        resolved_ifaces: List[str] = []
        for iface in ast.interfaces_fqns:
            if "." not in iface and pkg and iface not in ast.simple_to_fqn:
                resolved_ifaces.append(f"{pkg}.{iface}")
            else:
                resolved_ifaces.append(iface)

        method_returns: Dict[str, str] = {}
        for mdecl in ast.method_decls:
            if mdecl.return_type_fqn:
                method_returns[mdecl.name] = index.canonicalize(mdecl.return_type_fqn) or mdecl.return_type_fqn

        info = ClassSymbolInfo(
            fqn=fqn,
            simple_name=simple,
            package_name=pkg,
            superclass_fqn=index.canonicalize(super_fqn),
            interfaces_fqns=[index.canonicalize(x) or x for x in resolved_ifaces],
            field_types={k: (index.canonicalize(v) or v) for k, v in ast.var_types.items()},
            method_return_types=method_returns,
        )
        index.classes_by_fqn[fqn] = info
        index.classes_by_simple.setdefault(simple, []).append(info)

    return index
