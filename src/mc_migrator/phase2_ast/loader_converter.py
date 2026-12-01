from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from mc_migrator.config import TargetProfile
from mc_migrator.phase2_ast.java_model import parse_java_file
from mc_migrator.phase2_ast.transformer import _ensure_imports
from mc_migrator.reporting.models import RuleHit
from mc_migrator.versioning import V_1_21, V_1_21_2


def _id_factory_expr(mod_id_expr: str, path_expr: str, profile: TargetProfile) -> Tuple[str, str]:
    """Devuelve `(expresión_id, import_fqn)` según la versión de Minecraft destino."""
    ver = profile.mc_version_obj
    if profile.unobfuscated:
        return f"Identifier.fromNamespaceAndPath({mod_id_expr}, {path_expr})", "net.minecraft.resources.Identifier"
    if ver >= V_1_21:
        return f"ResourceLocation.fromNamespaceAndPath({mod_id_expr}, {path_expr})", "net.minecraft.resources.ResourceLocation"
    return f"new ResourceLocation({mod_id_expr}, {path_expr})", "net.minecraft.resources.ResourceLocation"


def _strip_unused_loader_imports(source: str, prefixes: Tuple[str, ...]) -> str:
    """Elimina imports del loader origen que ya no se referencian en el cuerpo del archivo."""
    ast = parse_java_file(source)
    if not ast.imports:
        return source
    body_idents = {t.value for t in ast.tokens[ast.header_token_end_idx :] if t.kind == "IDENT"}
    remove_spans: List[Tuple[int, int]] = []
    for imp in ast.imports:
        if not imp.fqn.startswith(prefixes):
            continue
        if imp.is_wildcard:
            continue
        simple = imp.fqn.rsplit(".", 1)[-1]
        if simple not in body_idents:
            end = imp.end
            if end < len(source) and source[end] == "\r":
                end += 1
            if end < len(source) and source[end] == "\n":
                end += 1
            remove_spans.append((imp.start, end))
    if not remove_spans:
        return source
    out = source
    for s, e in reversed(remove_spans):
        out = out[:s] + out[e:]
    return out


def collect_forge_deferred_holders(java_files: List[Path]) -> Set[str]:
    """Escanea el proyecto para recopilar nombres de campos `RegistryObject` / `DeferredItem` / `DeferredBlock` / `DeferredHolder`."""
    holders: Set[str] = set()
    pat = re.compile(
        r"\b(?:RegistryObject|DeferredHolder|DeferredItem|DeferredBlock)\s*<[^>]+>\s+([A-Za-z_][A-Za-z0-9_]*)\s*="
    )
    for jf in java_files:
        try:
            text = jf.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for m in pat.finditer(text):
            holders.add(m.group(1))
    return holders


def convert_forge_like_file_to_fabric(
    source: str,
    profile: TargetProfile,
    mod_id_fallback: str,
    project_holders: Set[str],
) -> Tuple[str, List[RuleHit]]:
    """Convierte estructuras de Forge/NeoForge a Fabric en un archivo Java:
    - `@Mod(...)` -> `implements ModInitializer` + constructor -> `@Override public void onInitialize()`
    - `DeferredRegister` + `RegistryObject`/`DeferredItem`/`DeferredBlock`/`DeferredHolder` -> `Registry.register(...)`
    - `<HOLDER>.get()` -> `<HOLDER>`
    - `ModList.get().isLoaded(...)`, `FMLPaths.CONFIGDIR.get()`, `FMLEnvironment.dist` -> `FabricLoader`
    """
    current = source
    hits: List[RuleHit] = []
    add_imports: Set[str] = set()
    remove_imports: Set[str] = set()

    # 1. Detectar mapas de DeferredRegister locales: varName -> ("ITEM"|"BLOCK", modIdExpr)
    deferred_regs: Dict[str, Tuple[str, str]] = {}

    # Patrón NeoForge: DeferredRegister.createItems(MOD_ID) / createBlocks(MOD_ID)
    dr_nf_re = re.compile(
        r"^[ \t]*(?:(?:public|private|protected)[ \t]+)?(?:static[ \t]+)?(?:final[ \t]+)?"
        r"DeferredRegister(?:\.(?:Items|Blocks)|<[^>]+>)?[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*"
        r"DeferredRegister\.(createItems|createBlocks)[ \t]*\([ \t]*([^)]+)[ \t]*\)[ \t]*;[ \t]*(?:\r?\n)?",
        flags=re.MULTILINE,
    )
    def _strip_dr_nf(m: re.Match) -> str:
        var_name, factory, mod_expr = m.group(1), m.group(2), m.group(3).strip()
        kind = "ITEM" if factory == "createItems" else "BLOCK"
        deferred_regs[var_name] = (kind, mod_expr)
        hits.append(RuleHit("cross-dr-remove", "cross_loader", 1, f"Convertido `DeferredRegister` `{var_name}` ({kind}) a registro directo Fabric"))
        return ""
    current = dr_nf_re.sub(_strip_dr_nf, current)

    # Patrón Forge/NeoForge genérico: DeferredRegister.create(ForgeRegistries.ITEMS / Registries.ITEM, MOD_ID)
    dr_gen_re = re.compile(
        r"^[ \t]*(?:(?:public|private|protected)[ \t]+)?(?:static[ \t]+)?(?:final[ \t]+)?"
        r"DeferredRegister<[^>]+>[ \t]+([A-Za-z_][A-Za-z0-9_]*)[ \t]*=[ \t]*"
        r"DeferredRegister\.create[ \t]*\([ \t]*([^,]+),[ \t]*([^)]+)[ \t]*\)[ \t]*;[ \t]*(?:\r?\n)?",
        flags=re.MULTILINE,
    )
    def _strip_dr_gen(m: re.Match) -> str:
        var_name, reg_arg, mod_expr = m.group(1), m.group(2).strip(), m.group(3).strip()
        if "ITEM" in reg_arg.upper():
            kind = "ITEM"
        elif "BLOCK" in reg_arg.upper():
            kind = "BLOCK"
        else:
            return m.group(0)
        deferred_regs[var_name] = (kind, mod_expr)
        hits.append(RuleHit("cross-dr-remove", "cross_loader", 1, f"Convertido `DeferredRegister` `{var_name}` ({kind}) a registro directo Fabric"))
        return ""
    current = dr_gen_re.sub(_strip_dr_gen, current)

    # 2. Convertir campos `RegistryObject<T>` / `DeferredItem<T>` / `DeferredBlock<T>` / `DeferredHolder<R, T>`
    holder_decl_re = re.compile(
        r"([ \t]*(?:public|private|protected)?\s*(?:static\s+)?(?:final\s+)?)"
        r"(?:RegistryObject|DeferredItem|DeferredBlock|DeferredHolder)\s*<([^>]+)>\s+"
        r"([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"
        r"([A-Za-z_][A-Za-z0-9_]*)\.(register|registerSimpleItem|registerSimpleBlock)\s*\(\s*(\"[^\"]+\")\s*,\s*(.+?)\s*\)\s*;",
        flags=re.DOTALL,
    )
    def _convert_holder(m: re.Match) -> str:
        prefix, generic_inner, field_name, dr_var, reg_method, reg_name_lit, rhs = m.groups()
        if dr_var not in deferred_regs:
            return m.group(0)
        kind, mod_expr = deferred_regs[dr_var]
        # Tipo concreto final (para DeferredHolder<Item, MyItem> tomar el último)
        type_parts = [p.strip() for p in generic_inner.split(",")]
        concrete_type = type_parts[-1]

        # Desenvolver lambda `() -> expr`
        body_expr = rhs.strip()
        lam_m = re.match(r"^\(\s*\)\s*->\s*([\s\S]+)$", body_expr)
        if lam_m:
            body_expr = lam_m.group(1).strip()
        elif reg_method == "registerSimpleItem":
            body_expr = f"new Item({body_expr})"
            add_imports.add("net.minecraft.world.item.Item")
        elif reg_method == "registerSimpleBlock":
            body_expr = f"new Block({body_expr})"
            add_imports.add("net.minecraft.world.level.block.Block")

        id_expr, id_import = _id_factory_expr(mod_expr, reg_name_lit, profile)
        add_imports.add("net.minecraft.core.Registry")
        add_imports.add("net.minecraft.core.registries.BuiltInRegistries")
        add_imports.add(id_import)

        # Inyectar .setId(...) si destino >= 1.21.2 y aún no lo tiene
        if profile.mc_version_obj >= V_1_21_2 and ".setId(" not in body_expr and ".registryKey(" not in body_expr:
            if kind == "ITEM":
                body_expr, n_sub = re.subn(
                    r"(new\s+Item\.Properties\s*\(\s*\))",
                    rf"\1.setId(ResourceKey.create(Registries.ITEM, {id_expr}))",
                    body_expr,
                    count=1,
                )
                if n_sub > 0:
                    add_imports.add("net.minecraft.resources.ResourceKey")
                    add_imports.add("net.minecraft.core.registries.Registries")
            elif kind == "BLOCK":
                body_expr, n_sub = re.subn(
                    r"(BlockBehaviour\.Properties\.(?:of|ofFullCopy)\s*\([^)]*\))",
                    rf"\1.setId(ResourceKey.create(Registries.BLOCK, {id_expr}))",
                    body_expr,
                    count=1,
                )
                if n_sub > 0:
                    add_imports.add("net.minecraft.resources.ResourceKey")
                    add_imports.add("net.minecraft.core.registries.Registries")

        hits.append(
            RuleHit(
                "cross-holder-to-registry",
                "cross_loader",
                1,
                f"`{field_name}` convertido de `DeferredRegister` a `Registry.register(BuiltInRegistries.{kind}, ...)`",
            )
        )
        return f"{prefix}{concrete_type} {field_name} = Registry.register(BuiltInRegistries.{kind}, {id_expr}, {body_expr});"

    current = holder_decl_re.sub(_convert_holder, current)

    # 3. Convertir `<HOLDER>.get()` -> `<HOLDER>` para todos los holders convertidos en el proyecto
    for h_name in sorted(project_holders):
        get_pat = re.compile(rf"\b({re.escape(h_name)})\.get\s*\(\s*\)")
        if get_pat.search(current):
            current = get_pat.sub(r"\1", current)
            hits.append(RuleHit("cross-holder-unwrap-get", "cross_loader", 1, f"`{h_name}.get()` → `{h_name}`"))

    # 4. Convertir `@Mod(...) public class Main` -> `implements ModInitializer` + constructor -> `onInitialize()`
    at_mod_re = re.compile(
        r"^[ \t]*@Mod\s*\([^)]*\)\s*\r?\n([ \t]*public\s+class\s+([A-Za-z_][A-Za-z0-9_]*))([^{]*)\{",
        flags=re.MULTILINE,
    )
    m_mod = at_mod_re.search(current)
    if m_mod:
        cls_decl, cls_name, tail = m_mod.group(1), m_mod.group(2), m_mod.group(3)
        if "implements" in tail:
            new_header = f"{cls_decl}{tail.rstrip()}, ModInitializer {{"
        else:
            new_header = f"{cls_decl}{tail}implements ModInitializer {{"
        current = current[: m_mod.start()] + new_header + current[m_mod.end() :]
        add_imports.add("net.fabricmc.api.ModInitializer")
        hits.append(RuleHit("cross-mod-to-initializer", "cross_loader", 1, f"`@Mod class {cls_name}` → `implements ModInitializer`"))

        # Convertir constructor del mod `public ClsName(IEventBus ...)` o `public ClsName()` en `@Override public void onInitialize()`
        ctor_re = re.compile(
            rf"([ \t]*)public\s+{re.escape(cls_name)}\s*\([^)]*\)\s*\{{",
            flags=re.MULTILINE,
        )
        def _repl_ctor(cm: re.Match) -> str:
            indent = cm.group(1)
            hits.append(RuleHit("cross-ctor-to-oninit", "cross_loader", 1, f"Constructor `{cls_name}(...)` → `@Override public void onInitialize()`"))
            return f"{indent}@Override\n{indent}public void onInitialize() {{"
        current = ctor_re.sub(_repl_ctor, current, count=1)

        # Limpiar llamadas boilerplate de bus de eventos dentro de onInitialize
        for dr_var in deferred_regs:
            current = re.sub(
                rf"^[ \t]*{re.escape(dr_var)}\.register\s*\([^)]*\)\s*;\s*\r?\n?",
                "",
                current,
                flags=re.MULTILINE,
            )
        current = re.sub(
            r"^[ \t]*IEventBus\s+[A-Za-z_][A-Za-z0-9_]*\s*=\s*FMLJavaModLoadingContext\.get\(\)\.getModEventBus\(\)\s*;\s*\r?\n?",
            "",
            current,
            flags=re.MULTILINE,
        )
        current = re.sub(
            r"^([ \t]*)((?:MinecraftForge|NeoForge)\.EVENT_BUS\.register\s*\([^;]+\);)",
            r"\1// [mc-migrate] Revisar registro de eventos Forge/NeoForge -> Fabric API: \2",
            current,
            flags=re.MULTILINE,
        )

    # 5. Utilidades de entorno / loader Forge/NeoForge -> FabricLoader
    loader_rewrites = [
        (
            re.compile(r"\bModList\.get\s*\(\s*\)\.isLoaded\s*\("),
            "FabricLoader.getInstance().isModLoaded(",
            "net.fabricmc.loader.api.FabricLoader",
            "`ModList.get().isLoaded(...)` → `FabricLoader.getInstance().isModLoaded(...)`",
        ),
        (
            re.compile(r"\bFMLPaths\.CONFIGDIR\.get\s*\(\s*\)"),
            "FabricLoader.getInstance().getConfigDir()",
            "net.fabricmc.loader.api.FabricLoader",
            "`FMLPaths.CONFIGDIR.get()` → `FabricLoader.getInstance().getConfigDir()`",
        ),
        (
            re.compile(r"\bFMLEnvironment\.dist\.isClient\s*\(\s*\)"),
            "FabricLoader.getInstance().getEnvironmentType() == EnvType.CLIENT",
            "net.fabricmc.loader.api.FabricLoader",
            "`FMLEnvironment.dist.isClient()` → `FabricLoader.getInstance().getEnvironmentType() == EnvType.CLIENT`",
        ),
    ]
    for pat, repl, imp_fqn, msg in loader_rewrites:
        if pat.search(current):
            current = pat.sub(repl, current)
            add_imports.add(imp_fqn)
            if "EnvType.CLIENT" in repl:
                add_imports.add("net.fabricmc.api.EnvType")
            hits.append(RuleHit("cross-loader-util", "cross_loader", 1, msg))

    if add_imports or remove_imports:
        current = _ensure_imports(current, add_imports, remove_imports)
    current = _strip_unused_loader_imports(current, ("net.minecraftforge.", "net.neoforged."))
    return current, hits


def convert_fabric_file_to_neoforge(
    source: str,
    profile: TargetProfile,
    mod_id_fallback: str,
) -> Tuple[str, List[RuleHit]]:
    """Convierte estructuras de Fabric a NeoForge en un archivo Java:
    - `implements ModInitializer` -> `@Mod(MOD_ID)` + `onInitialize()` -> constructor `public Cls(IEventBus modEventBus)`
    - `Registry.register(BuiltInRegistries.ITEM/BLOCK, ...)` en campos estáticos -> `DeferredRegister` + `ITEMS.register(modEventBus)`
    - `FabricLoader.getInstance().isModLoaded(...)`, `getConfigDir()`, `getEnvironmentType()` -> `ModList`/`FMLPaths`/`FMLEnvironment`
    """
    current = source
    hits: List[RuleHit] = []
    add_imports: Set[str] = set()

    # 1. Utilidades FabricLoader -> NeoForge
    util_rewrites = [
        (
            re.compile(r"\bFabricLoader\.getInstance\s*\(\s*\)\.isModLoaded\s*\("),
            "ModList.get().isLoaded(",
            "net.neoforged.fml.ModList",
            "`FabricLoader.getInstance().isModLoaded(...)` → `ModList.get().isLoaded(...)`",
        ),
        (
            re.compile(r"\bFabricLoader\.getInstance\s*\(\s*\)\.getConfigDir\s*\(\s*\)"),
            "FMLPaths.CONFIGDIR.get()",
            "net.neoforged.fml.loading.FMLPaths",
            "`FabricLoader.getInstance().getConfigDir()` → `FMLPaths.CONFIGDIR.get()`",
        ),
        (
            re.compile(r"\bFabricLoader\.getInstance\s*\(\s*\)\.getEnvironmentType\s*\(\s*\)\s*==\s*(?:EnvType|Dist)\.CLIENT"),
            "FMLEnvironment.dist.isClient()",
            "net.neoforged.fml.loading.FMLEnvironment",
            "`FabricLoader...getEnvironmentType() == CLIENT` → `FMLEnvironment.dist.isClient()`",
        ),
    ]
    for pat, repl, imp_fqn, msg in util_rewrites:
        if pat.search(current):
            current = pat.sub(repl, current)
            add_imports.add(imp_fqn)
            hits.append(RuleHit("cross-fabric-util-to-nf", "cross_loader", 1, msg))

    # Detectar si la clase declara `MOD_ID`
    has_mod_id_const = bool(re.search(r"\bString\s+MOD_ID\s*=", current))
    mod_id_expr = "MOD_ID" if has_mod_id_const else f'"{mod_id_fallback}"'

    # 2. Convertir campos `public static final Item/Block X = Registry.register(BuiltInRegistries.ITEM/BLOCK, ..., new ...);`
    created_drs: Set[str] = set()
    static_reg_re = re.compile(
        r"([ \t]*public\s+static\s+final\s+)([A-Za-z_][A-Za-z0-9_]*)\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*"
        r"Registry\.register\s*\(\s*BuiltInRegistries\.(ITEM|BLOCK)\s*,\s*"
        r"(?:Identifier|ResourceLocation)\.(?:fromNamespaceAndPath|of)\s*\(\s*[^,]+,\s*(\"[^\"]+\")\s*\)\s*,\s*"
        r"(.+?)\s*\)\s*;",
        flags=re.DOTALL,
    )
    def _to_deferred(m: re.Match) -> str:
        prefix, field_type, field_name, kind, reg_name_lit, rhs = m.groups()
        dr_var = "ITEMS" if kind == "ITEM" else "BLOCKS"
        created_drs.add(kind)
        add_imports.add("net.neoforged.neoforge.registries.DeferredRegister")
        if kind == "ITEM":
            add_imports.add("net.neoforged.neoforge.registries.DeferredItem")
            holder_type = f"DeferredItem<{field_type}>"
        else:
            add_imports.add("net.neoforged.neoforge.registries.DeferredBlock")
            holder_type = f"DeferredBlock<{field_type}>"
        hits.append(
            RuleHit(
                "cross-registry-to-dr",
                "cross_loader",
                1,
                f"`{field_name}` convertido de `Registry.register` a NeoForge `{dr_var}.register({reg_name_lit}, ...)`",
            )
        )
        return f"{prefix}{holder_type} {field_name} = {dr_var}.register({reg_name_lit}, () -> {rhs.strip()});"

    current = static_reg_re.sub(_to_deferred, current)

    # 3. Convertir `public class Cls implements ModInitializer` -> `@Mod(...) public class Cls` + `onInitialize()` -> constructor
    mod_init_re = re.compile(
        r"^([ \t]*)(public\s+class\s+([A-Za-z_][A-Za-z0-9_]*)\s+)implements\s+ModInitializer\s*\{",
        flags=re.MULTILINE,
    )
    m_init = mod_init_re.search(current)
    if m_init:
        indent, cls_prefix, cls_name = m_init.group(1), m_init.group(2), m_init.group(3)
        dr_decls = ""
        if "ITEM" in created_drs:
            dr_decls += f"\n{indent}    public static final DeferredRegister.Items ITEMS = DeferredRegister.createItems({mod_id_expr});"
        if "BLOCK" in created_drs:
            dr_decls += f"\n{indent}    public static final DeferredRegister.Blocks BLOCKS = DeferredRegister.createBlocks({mod_id_expr});"

        replacement_header = f"{indent}@Mod({mod_id_expr})\n{indent}{cls_prefix}{{{dr_decls}"
        current = current[: m_init.start()] + replacement_header + current[m_init.end() :]
        add_imports.add("net.neoforged.fml.common.Mod")
        add_imports.add("net.neoforged.bus.api.IEventBus")
        hits.append(RuleHit("cross-initializer-to-mod", "cross_loader", 1, f"`implements ModInitializer` → `@Mod({mod_id_expr})`"))

        # Convertir `@Override public void onInitialize() {` -> `public ClsName(IEventBus modEventBus) {`
        on_init_re = re.compile(
            r"([ \t]*)(?:@Override\s*\r?\n[ \t]*)?public\s+void\s+onInitialize\s*\(\s*\)\s*\{",
            flags=re.MULTILINE,
        )
        def _repl_on_init(om: re.Match) -> str:
            ind = om.group(1)
            reg_calls = ""
            if "ITEM" in created_drs:
                reg_calls += f"\n{ind}    ITEMS.register(modEventBus);"
            if "BLOCK" in created_drs:
                reg_calls += f"\n{ind}    BLOCKS.register(modEventBus);"
            hits.append(RuleHit("cross-oninit-to-ctor", "cross_loader", 1, f"`onInitialize()` → constructor `public {cls_name}(IEventBus modEventBus)`"))
            return f"{ind}public {cls_name}(IEventBus modEventBus) {{{reg_calls}"
        current = on_init_re.sub(_repl_on_init, current, count=1)

    if add_imports:
        current = _ensure_imports(current, add_imports, set())
    current = _strip_unused_loader_imports(current, ("net.fabricmc.api.ModInitializer", "net.fabricmc.loader.api.FabricLoader"))
    return current, hits
