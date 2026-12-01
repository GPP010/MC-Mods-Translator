from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import yaml


VALID_RULE_TYPES = {
    "rename_package",
    "rename_type",
    "rename_method",
    "rename_override",
    "rename_field",
    "rewrite_invocation",
    "rewrite_constructor",
    "flag_manual_review",
}

VALID_LOADERS = {"fabric", "neoforge", "common"}
VALID_MAPPINGS_FILTERS = {"any", "yarn", "mojang"}
VALID_SEVERITIES = {"info", "warning", "error"}
ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9._-]*$")


@dataclass
class AstRule:
    id: str
    type: str
    match: Dict[str, Any]
    action: Dict[str, Any]
    description: str = ""
    severity: str = "info"
    priority: int = 100
    min_target: Optional[str] = None
    max_target: Optional[str] = None
    source_file: Optional[Path] = None


@dataclass
class RuleSet:
    schema_version: str
    id: str
    loader: str
    from_version: str
    to_version: str
    description: str = ""
    mappings_filter: str = "any"
    min_target: Optional[str] = None
    max_target: Optional[str] = None
    rules: List[AstRule] = field(default_factory=list)
    source_file: Optional[Path] = None


class RuleValidationError(ValueError):
    """Error de validación de esquema en un archivo de reglas AST."""


def _validate_rule_dict(raw: Any, idx: int, path: Path) -> List[str]:
    errors: List[str] = []
    prefix = f"{path.name}[rule #{idx + 1}]"
    if not isinstance(raw, dict):
        return [f"{prefix}: la regla debe ser un objeto YAML."]

    rule_id = raw.get("id")
    if not isinstance(rule_id, str) or not ID_PATTERN.match(rule_id):
        errors.append(f"{prefix}: `id` obligatorio con formato slug (`[a-z0-9._-]`), recibido: {rule_id!r}.")
    else:
        prefix = f"{path.name}[{rule_id}]"

    rule_type = raw.get("type")
    if rule_type not in VALID_RULE_TYPES:
        errors.append(f"{prefix}: `type` inválido {rule_type!r}. Válidos: {sorted(VALID_RULE_TYPES)}.")
        return errors

    severity = raw.get("severity", "info")
    if severity not in VALID_SEVERITIES:
        errors.append(f"{prefix}: `severity` inválido {severity!r}.")

    match = raw.get("match")
    action = raw.get("action")
    if not isinstance(match, dict):
        errors.append(f"{prefix}: `match` debe ser un objeto.")
        return errors
    if not isinstance(action, dict):
        errors.append(f"{prefix}: `action` debe ser un objeto.")
        return errors

    if rule_type == "rename_package":
        if not isinstance(match.get("old_package"), str):
            errors.append(f"{prefix}: `match.old_package` es obligatorio (string).")
        if not isinstance(action.get("new_package"), str):
            errors.append(f"{prefix}: `action.new_package` es obligatorio (string).")

    elif rule_type == "rename_type":
        if not isinstance(match.get("old_fqn"), str):
            errors.append(f"{prefix}: `match.old_fqn` es obligatorio (string).")
        if not isinstance(action.get("new_fqn"), str):
            errors.append(f"{prefix}: `action.new_fqn` es obligatorio (string).")

    elif rule_type in ("rename_method", "rename_override"):
        if not isinstance(match.get("method"), str):
            errors.append(f"{prefix}: `match.method` es obligatorio (string).")
        if not isinstance(action.get("new_method"), str):
            errors.append(f"{prefix}: `action.new_method` es obligatorio (string).")
        if "arity" in match and (not isinstance(match["arity"], int) or match["arity"] < 0):
            errors.append(f"{prefix}: `match.arity` debe ser entero >= 0.")

    elif rule_type == "rename_field":
        if not isinstance(match.get("field"), str):
            errors.append(f"{prefix}: `match.field` es obligatorio (string).")
        if not isinstance(action.get("new_field"), str):
            errors.append(f"{prefix}: `action.new_field` es obligatorio (string).")

    elif rule_type == "rewrite_invocation":
        if not isinstance(match.get("method"), str):
            errors.append(f"{prefix}: `match.method` es obligatorio (string).")
        if not isinstance(action.get("template"), str):
            errors.append(f"{prefix}: `action.template` es obligatorio (string).")
        if "arity" in match and (not isinstance(match["arity"], int) or match["arity"] < 0):
            errors.append(f"{prefix}: `match.arity` debe ser entero >= 0.")

    elif rule_type == "rewrite_constructor":
        if not isinstance(match.get("owner"), str):
            errors.append(f"{prefix}: `match.owner` es obligatorio (string).")
        if not isinstance(action.get("template"), str):
            errors.append(f"{prefix}: `action.template` es obligatorio (string).")
        if "arity" in match and (not isinstance(match["arity"], int) or match["arity"] < 0):
            errors.append(f"{prefix}: `match.arity` debe ser entero >= 0.")

    elif rule_type == "flag_manual_review":
        if not any(k in match for k in ("annotation", "type_fqn", "method")):
            errors.append(f"{prefix}: `match` debe definir al menos uno de: `annotation`, `type_fqn`, `method`.")
        if not isinstance(action.get("reason"), str):
            errors.append(f"{prefix}: `action.reason` es obligatorio (string).")
        if "target_regex" in match:
            try:
                re.compile(str(match["target_regex"]))
            except re.error as exc:
                errors.append(f"{prefix}: `match.target_regex` no es regex válida: {exc}.")

    return errors


def validate_ruleset_file(path: Path) -> Tuple[Optional[RuleSet], List[str]]:
    """Valida un archivo YAML de reglas y devuelve (RuleSet | None, lista_de_errores)."""
    errors: List[str] = []
    if not path.exists():
        return None, [f"Archivo no encontrado: {path}"]

    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        return None, [f"{path.name}: error de sintaxis YAML: {exc}"]

    if not isinstance(raw, dict):
        return None, [f"{path.name}: el documento raíz debe ser un objeto YAML."]

    schema_ver = str(raw.get("schema_version", ""))
    if schema_ver != "1.0":
        errors.append(f"{path.name}: `schema_version` debe ser '1.0', recibido: {schema_ver!r}.")

    rs_id = raw.get("id")
    if not isinstance(rs_id, str) or not ID_PATTERN.match(rs_id):
        errors.append(f"{path.name}: `id` inválido: {rs_id!r}.")

    loader = raw.get("loader")
    if loader not in VALID_LOADERS:
        errors.append(f"{path.name}: `loader` inválido: {loader!r}.")

    mappings_filter = raw.get("mappings_filter", "any")
    if mappings_filter not in VALID_MAPPINGS_FILTERS:
        errors.append(f"{path.name}: `mappings_filter` inválido: {mappings_filter!r}.")

    for req_str in ("from_version", "to_version"):
        if not isinstance(raw.get(req_str), str):
            errors.append(f"{path.name}: `{req_str}` obligatorio (string).")

    raw_rules = raw.get("rules")
    if not isinstance(raw_rules, list):
        errors.append(f"{path.name}: `rules` debe ser una lista.")
        return None, errors

    seen_ids = set()
    parsed_rules: List[AstRule] = []
    for idx, r_dict in enumerate(raw_rules):
        r_errors = _validate_rule_dict(r_dict, idx, path)
        errors.extend(r_errors)
        if not r_errors:
            rid = r_dict["id"]
            if rid in seen_ids:
                errors.append(f"{path.name}: id de regla duplicado `{rid}`.")
                continue
            seen_ids.add(rid)
            parsed_rules.append(
                AstRule(
                    id=rid,
                    type=r_dict["type"],
                    match=dict(r_dict["match"]),
                    action=dict(r_dict["action"]),
                    description=str(r_dict.get("description", "")),
                    severity=str(r_dict.get("severity", "info")),
                    priority=int(r_dict.get("priority", 100)),
                    min_target=str(r_dict["min_target"]) if r_dict.get("min_target") is not None else None,
                    max_target=str(r_dict["max_target"]) if r_dict.get("max_target") is not None else None,
                    source_file=path,
                )
            )

    if errors:
        return None, errors

    return (
        RuleSet(
            schema_version=schema_ver,
            id=rs_id,
            loader=loader,
            from_version=str(raw["from_version"]),
            to_version=str(raw["to_version"]),
            description=str(raw.get("description", "")),
            mappings_filter=str(mappings_filter),
            min_target=str(raw["min_target"]) if raw.get("min_target") is not None else None,
            max_target=str(raw["max_target"]) if raw.get("max_target") is not None else None,
            rules=parsed_rules,
            source_file=path,
        ),
        [],
    )


def load_rulesets(paths: List[Path]) -> List[RuleSet]:
    """Carga y valida una lista de archivos YAML de reglas."""
    rulesets: List[RuleSet] = []
    all_errors: List[str] = []
    for path in paths:
        rs, errs = validate_ruleset_file(path)
        if errs:
            all_errors.extend(errs)
        elif rs is not None:
            rulesets.append(rs)
    if all_errors:
        raise RuleValidationError("Errores en archivos de reglas:\n- " + "\n- ".join(all_errors))
    return rulesets
