from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Dict, List, Optional, Set, Tuple

from mc_migrator.phase2_ast.java_lexer import Token, code_tokens, tokenize_java

if TYPE_CHECKING:
    from mc_migrator.phase2_ast.project_index import ProjectIndex


NON_TYPE_KEYWORDS = {
    "return", "throw", "new", "case", "package", "import", "extends",
    "implements", "throws", "else", "do", "try", "catch", "finally",
    "if", "for", "while", "switch", "break", "continue", "yield",
    "assert", "synchronized", "instanceof", "class", "interface",
    "enum", "record", "true", "false", "null", "this", "super", "void",
}

FLUENT_BUILDER_SUFFIXES = (
    ".Properties",
    ".Settings",
    ".Builder",
    "MutableComponent",
    "MutableText",
)

FACTORY_METHOD_NAMES = {
    "of", "ofFullCopy", "create", "copy", "builder", "parse",
    "fromNamespaceAndPath", "withDefaultNamespace", "literal", "translatable",
}

# Jerarquía incorporada de clases frecuentes de Minecraft (Mojang y Yarn)
BUILTIN_SUPERCLASSES: Dict[str, str] = {
    # Mojang
    "net.minecraft.server.level.ServerLevel": "net.minecraft.world.level.Level",
    "net.minecraft.client.multiplayer.ClientLevel": "net.minecraft.world.level.Level",
    "net.minecraft.world.level.Level": "net.minecraft.world.level.LevelAccessor",
    "net.minecraft.world.level.LevelAccessor": "net.minecraft.world.level.LevelReader",
    "net.minecraft.world.level.LevelReader": "net.minecraft.world.level.BlockGetter",
    "net.minecraft.server.level.ServerPlayer": "net.minecraft.world.entity.player.Player",
    "net.minecraft.client.player.LocalPlayer": "net.minecraft.world.entity.player.Player",
    "net.minecraft.world.entity.player.Player": "net.minecraft.world.entity.LivingEntity",
    "net.minecraft.world.entity.Mob": "net.minecraft.world.entity.LivingEntity",
    "net.minecraft.world.entity.PathfinderMob": "net.minecraft.world.entity.Mob",
    "net.minecraft.world.entity.monster.Monster": "net.minecraft.world.entity.PathfinderMob",
    "net.minecraft.world.entity.AgeableMob": "net.minecraft.world.entity.PathfinderMob",
    "net.minecraft.world.entity.animal.Animal": "net.minecraft.world.entity.AgeableMob",
    "net.minecraft.world.entity.LivingEntity": "net.minecraft.world.entity.Entity",
    "net.minecraft.world.entity.item.ItemEntity": "net.minecraft.world.entity.Entity",
    "net.minecraft.world.entity.projectile.Projectile": "net.minecraft.world.entity.Entity",
    "net.minecraft.world.item.BlockItem": "net.minecraft.world.item.Item",
    "net.minecraft.world.item.SwordItem": "net.minecraft.world.item.Item",
    "net.minecraft.world.item.PickaxeItem": "net.minecraft.world.item.Item",
    "net.minecraft.world.item.AxeItem": "net.minecraft.world.item.Item",
    "net.minecraft.world.item.ShovelItem": "net.minecraft.world.item.Item",
    "net.minecraft.world.item.HoeItem": "net.minecraft.world.item.Item",
    "net.minecraft.world.item.ArmorItem": "net.minecraft.world.item.Item",
    "net.minecraft.world.level.block.BaseEntityBlock": "net.minecraft.world.level.block.Block",
    "net.minecraft.world.level.block.HorizontalDirectionalBlock": "net.minecraft.world.level.block.Block",
    "net.minecraft.world.level.block.Block": "net.minecraft.world.level.block.state.BlockBehaviour",
    "net.minecraft.network.chat.MutableComponent": "net.minecraft.network.chat.Component",
    "net.minecraft.client.gui.screens.inventory.AbstractContainerScreen": "net.minecraft.client.gui.screens.Screen",
    "net.minecraft.world.item.context.BlockPlaceContext": "net.minecraft.world.item.context.UseOnContext",
    # Yarn
    "net.minecraft.server.world.ServerWorld": "net.minecraft.world.World",
    "net.minecraft.client.world.ClientWorld": "net.minecraft.world.World",
    "net.minecraft.server.network.ServerPlayerEntity": "net.minecraft.entity.player.PlayerEntity",
    "net.minecraft.client.network.ClientPlayerEntity": "net.minecraft.entity.player.PlayerEntity",
    "net.minecraft.entity.player.PlayerEntity": "net.minecraft.entity.LivingEntity",
    "net.minecraft.entity.mob.MobEntity": "net.minecraft.entity.LivingEntity",
    "net.minecraft.entity.mob.PathAwareEntity": "net.minecraft.entity.mob.MobEntity",
    "net.minecraft.entity.mob.HostileEntity": "net.minecraft.entity.mob.PathAwareEntity",
    "net.minecraft.entity.passive.PassiveEntity": "net.minecraft.entity.mob.PathAwareEntity",
    "net.minecraft.entity.passive.AnimalEntity": "net.minecraft.entity.passive.PassiveEntity",
    "net.minecraft.entity.LivingEntity": "net.minecraft.entity.Entity",
    "net.minecraft.item.BlockItem": "net.minecraft.item.Item",
    "net.minecraft.block.BlockWithEntity": "net.minecraft.block.Block",
    "net.minecraft.block.HorizontalFacingBlock": "net.minecraft.block.Block",
    "net.minecraft.block.Block": "net.minecraft.block.AbstractBlock",
    "net.minecraft.text.MutableText": "net.minecraft.text.Text",
    "net.minecraft.item.ItemPlacementContext": "net.minecraft.item.ItemUsageContext",
}

# Tipos de retorno conocidos de métodos de Minecraft (par: (mojang_fqn, yarn_fqn))
MC_RETURN_TYPES: Dict[str, Tuple[str, str]] = {
    "getStack": ("net.minecraft.world.item.ItemStack", "net.minecraft.item.ItemStack"),
    "getStackInHand": ("net.minecraft.world.item.ItemStack", "net.minecraft.item.ItemStack"),
    "getItemInHand": ("net.minecraft.world.item.ItemStack", "net.minecraft.item.ItemStack"),
    "getMainHandStack": ("net.minecraft.world.item.ItemStack", "net.minecraft.item.ItemStack"),
    "getOffHandStack": ("net.minecraft.world.item.ItemStack", "net.minecraft.item.ItemStack"),
    "getMainHandItem": ("net.minecraft.world.item.ItemStack", "net.minecraft.item.ItemStack"),
    "getOffHandItem": ("net.minecraft.world.item.ItemStack", "net.minecraft.item.ItemStack"),
    "getDefaultStack": ("net.minecraft.world.item.ItemStack", "net.minecraft.item.ItemStack"),
    "getDefaultInstance": ("net.minecraft.world.item.ItemStack", "net.minecraft.item.ItemStack"),
    "getWorld": ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
    "level": ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
    "getLevel": ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
    "getServerWorld": ("net.minecraft.server.level.ServerLevel", "net.minecraft.server.world.ServerWorld"),
    "serverLevel": ("net.minecraft.server.level.ServerLevel", "net.minecraft.server.world.ServerWorld"),
    "getBlockState": ("net.minecraft.world.level.block.state.BlockState", "net.minecraft.block.BlockState"),
    "getDefaultState": ("net.minecraft.world.level.block.state.BlockState", "net.minecraft.block.BlockState"),
    "defaultBlockState": ("net.minecraft.world.level.block.state.BlockState", "net.minecraft.block.BlockState"),
    "getCachedState": ("net.minecraft.world.level.block.state.BlockState", "net.minecraft.block.BlockState"),
    "getBlock": ("net.minecraft.world.level.block.Block", "net.minecraft.block.Block"),
    "getItem": ("net.minecraft.world.item.Item", "net.minecraft.item.Item"),
    "getBlockEntity": ("net.minecraft.world.level.block.entity.BlockEntity", "net.minecraft.block.entity.BlockEntity"),
    "getBlockPos": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "getClickedPos": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "blockPosition": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "up": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "down": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "above": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "below": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "north": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "south": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "east": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "west": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "offset": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "relative": ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
    "getPlayer": ("net.minecraft.world.entity.player.Player", "net.minecraft.entity.player.PlayerEntity"),
    "getInventory": ("net.minecraft.world.entity.player.Inventory", "net.minecraft.entity.player.PlayerInventory"),
    "getEntity": ("net.minecraft.world.entity.Entity", "net.minecraft.entity.Entity"),
    "getAttacker": ("net.minecraft.world.entity.LivingEntity", "net.minecraft.entity.LivingEntity"),
    "getSide": ("net.minecraft.core.Direction", "net.minecraft.util.math.Direction"),
    "getClickedFace": ("net.minecraft.core.Direction", "net.minecraft.util.math.Direction"),
    "getHorizontalFacing": ("net.minecraft.core.Direction", "net.minecraft.util.math.Direction"),
    "getPos": ("net.minecraft.world.phys.Vec3", "net.minecraft.util.math.Vec3d"),
    "position": ("net.minecraft.world.phys.Vec3", "net.minecraft.util.math.Vec3d"),
    "getEyePos": ("net.minecraft.world.phys.Vec3", "net.minecraft.util.math.Vec3d"),
    "getRandom": ("net.minecraft.util.RandomSource", "net.minecraft.util.math.random.Random"),
    "literal": ("net.minecraft.network.chat.MutableComponent", "net.minecraft.text.MutableText"),
    "translatable": ("net.minecraft.network.chat.MutableComponent", "net.minecraft.text.MutableText"),
    "empty": ("net.minecraft.network.chat.MutableComponent", "net.minecraft.text.MutableText"),
    "formatted": ("net.minecraft.network.chat.MutableComponent", "net.minecraft.text.MutableText"),
    "withStyle": ("net.minecraft.network.chat.MutableComponent", "net.minecraft.text.MutableText"),
    "getInstance": ("net.minecraft.client.Minecraft", "net.minecraft.client.MinecraftClient"),
    "getMatrices": ("com.mojang.blaze3d.vertex.PoseStack", "net.minecraft.client.util.math.MatrixStack"),
}

# Firmas de lambdas de eventos Fabric frecuentes: (CallbackName, EventField) -> lista de (mojang_fqn, yarn_fqn)
FABRIC_CALLBACK_LAMBDA_SIGNATURES: Dict[Tuple[str, str], List[Tuple[str, str]]] = {
    ("UseBlockCallback", "EVENT"): [
        ("net.minecraft.world.entity.player.Player", "net.minecraft.entity.player.PlayerEntity"),
        ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
        ("net.minecraft.world.InteractionHand", "net.minecraft.util.Hand"),
        ("net.minecraft.world.phys.BlockHitResult", "net.minecraft.util.hit.BlockHitResult"),
    ],
    ("UseItemCallback", "EVENT"): [
        ("net.minecraft.world.entity.player.Player", "net.minecraft.entity.player.PlayerEntity"),
        ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
        ("net.minecraft.world.InteractionHand", "net.minecraft.util.Hand"),
    ],
    ("AttackBlockCallback", "EVENT"): [
        ("net.minecraft.world.entity.player.Player", "net.minecraft.entity.player.PlayerEntity"),
        ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
        ("net.minecraft.world.InteractionHand", "net.minecraft.util.Hand"),
        ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
        ("net.minecraft.core.Direction", "net.minecraft.util.math.Direction"),
    ],
    ("AttackEntityCallback", "EVENT"): [
        ("net.minecraft.world.entity.player.Player", "net.minecraft.entity.player.PlayerEntity"),
        ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
        ("net.minecraft.world.InteractionHand", "net.minecraft.util.Hand"),
        ("net.minecraft.world.entity.Entity", "net.minecraft.entity.Entity"),
        ("net.minecraft.world.phys.EntityHitResult", "net.minecraft.util.hit.EntityHitResult"),
    ],
    ("UseEntityCallback", "EVENT"): [
        ("net.minecraft.world.entity.player.Player", "net.minecraft.entity.player.PlayerEntity"),
        ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
        ("net.minecraft.world.InteractionHand", "net.minecraft.util.Hand"),
        ("net.minecraft.world.entity.Entity", "net.minecraft.entity.Entity"),
        ("net.minecraft.world.phys.EntityHitResult", "net.minecraft.util.hit.EntityHitResult"),
    ],
    ("PlayerBlockBreakEvents", "BEFORE"): [
        ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
        ("net.minecraft.world.entity.player.Player", "net.minecraft.entity.player.PlayerEntity"),
        ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
        ("net.minecraft.world.level.block.state.BlockState", "net.minecraft.block.BlockState"),
        ("net.minecraft.world.level.block.entity.BlockEntity", "net.minecraft.block.entity.BlockEntity"),
    ],
    ("PlayerBlockBreakEvents", "AFTER"): [
        ("net.minecraft.world.level.Level", "net.minecraft.world.World"),
        ("net.minecraft.world.entity.player.Player", "net.minecraft.entity.player.PlayerEntity"),
        ("net.minecraft.core.BlockPos", "net.minecraft.util.math.BlockPos"),
        ("net.minecraft.world.level.block.state.BlockState", "net.minecraft.block.BlockState"),
        ("net.minecraft.world.level.block.entity.BlockEntity", "net.minecraft.block.entity.BlockEntity"),
    ],
    ("ServerTickEvents", "START_WORLD_TICK"): [
        ("net.minecraft.server.level.ServerLevel", "net.minecraft.server.world.ServerWorld"),
    ],
    ("ServerTickEvents", "END_WORLD_TICK"): [
        ("net.minecraft.server.level.ServerLevel", "net.minecraft.server.world.ServerWorld"),
    ],
    ("ServerTickEvents", "START_SERVER_TICK"): [
        ("net.minecraft.server.MinecraftServer", "net.minecraft.server.MinecraftServer"),
    ],
    ("ServerTickEvents", "END_SERVER_TICK"): [
        ("net.minecraft.server.MinecraftServer", "net.minecraft.server.MinecraftServer"),
    ],
    ("ClientTickEvents", "START_CLIENT_TICK"): [
        ("net.minecraft.client.Minecraft", "net.minecraft.client.MinecraftClient"),
    ],
    ("ClientTickEvents", "END_CLIENT_TICK"): [
        ("net.minecraft.client.Minecraft", "net.minecraft.client.MinecraftClient"),
    ],
    ("ServerLivingEntityEvents", "AFTER_DEATH"): [
        ("net.minecraft.world.entity.LivingEntity", "net.minecraft.entity.LivingEntity"),
        ("net.minecraft.world.damagesource.DamageSource", "net.minecraft.entity.damage.DamageSource"),
    ],
    ("ServerEntityEvents", "ENTITY_LOAD"): [
        ("net.minecraft.world.entity.Entity", "net.minecraft.entity.Entity"),
        ("net.minecraft.server.level.ServerLevel", "net.minecraft.server.world.ServerWorld"),
    ],
}


@dataclass
class ImportDecl:
    fqn: str
    is_static: bool
    is_wildcard: bool
    start: int
    end: int
    line: int


@dataclass
class AnnotationNode:
    name: str
    resolved_fqn: str
    raw_args: str
    start: int
    end: int
    line: int


@dataclass
class MethodCallNode:
    receiver_text: str
    receiver_type_fqn: Optional[str]
    method_name: str
    method_token: Token
    args_texts: List[str]
    args_spans: List[Tuple[int, int]]
    is_static_like: bool
    start: int
    end: int
    line: int


@dataclass
class CtorCallNode:
    type_text: str
    type_fqn: str
    args_texts: List[str]
    args_spans: List[Tuple[int, int]]
    start: int
    end: int
    line: int


@dataclass
class FieldAccessNode:
    receiver_text: str
    receiver_type_fqn: Optional[str]
    field_name: str
    field_token: Token
    is_static_like: bool
    start: int
    end: int
    line: int


@dataclass
class MethodDeclNode:
    name: str
    name_token: Token
    arity: int
    has_override: bool
    line: int
    return_type_fqn: Optional[str] = None


@dataclass
class ScopedVar:
    name: str
    type_fqn: str
    generic_args: List[str]
    scope_start: int
    scope_end: int


@dataclass
class JavaFileAST:
    source: str
    all_tokens: List[Token]
    tokens: List[Token]
    package_name: Optional[str] = None
    package_end: int = 0
    imports: List[ImportDecl] = field(default_factory=list)
    import_section_end: int = 0
    simple_to_fqn: Dict[str, str] = field(default_factory=dict)
    static_member_to_owner: Dict[str, str] = field(default_factory=dict)
    wildcard_packages: List[str] = field(default_factory=list)
    primary_class_name: Optional[str] = None
    superclass_fqn: Optional[str] = None
    interfaces_fqns: List[str] = field(default_factory=list)
    var_types: Dict[str, str] = field(default_factory=dict)
    scoped_vars: Dict[str, List[ScopedVar]] = field(default_factory=dict)
    annotations: List[AnnotationNode] = field(default_factory=list)
    method_decls: List[MethodDeclNode] = field(default_factory=list)
    method_calls: List[MethodCallNode] = field(default_factory=list)
    ctor_calls: List[CtorCallNode] = field(default_factory=list)
    field_accesses: List[FieldAccessNode] = field(default_factory=list)
    header_token_end_idx: int = 0
    uses_yarn_style: bool = False

    def lookup_var(self, name: str, pos: int) -> Optional[ScopedVar]:
        """Resuelve una variable en el scope léxico más interno que contiene `pos`."""
        entries = self.scoped_vars.get(name)
        if not entries:
            return None
        best: Optional[ScopedVar] = None
        best_span = 10**12
        for sv in entries:
            if sv.scope_start <= pos <= sv.scope_end:
                span = sv.scope_end - sv.scope_start
                if span <= best_span:
                    best = sv
                    best_span = span
        return best

    def lookup_var_type(self, name: str, pos: int) -> Optional[str]:
        sv = self.lookup_var(name, pos)
        if sv is not None:
            return sv.type_fqn
        return self.var_types.get(name)

    def resolve_type(self, type_name: str) -> str:
        """Resuelve un nombre de tipo simple, anidado o FQN usando los imports y paquete del archivo."""
        clean = type_name.strip()
        if not clean:
            return clean
        if clean in self.simple_to_fqn:
            return self.simple_to_fqn[clean]
        if "." in clean:
            parts = clean.split(".")
            if parts[0] and parts[0][0].islower():
                return clean
            if parts[0] in self.simple_to_fqn:
                return self.simple_to_fqn[parts[0]] + "." + ".".join(parts[1:])
        return clean

    def owner_matches(
        self,
        resolved_type: Optional[str],
        expected_owner: str,
        project_index: Optional["ProjectIndex"] = None,
    ) -> bool:
        """Comprueba coincidencia exacta, por wildcard, por herencia incorporada de MC o vía ProjectIndex."""
        if not resolved_type:
            return False
        if resolved_type == expected_owner:
            return True

        # Wildcard imports
        if "." not in resolved_type:
            expected_simple = expected_owner.rsplit(".", 1)[-1]
            expected_pkg = expected_owner.rsplit(".", 1)[0] if "." in expected_owner else ""
            if resolved_type == expected_simple and expected_pkg in self.wildcard_packages:
                return True
        if not resolved_type.startswith(("net.", "com.", "org.", "java.", "io.")):
            for wp in self.wildcard_packages:
                if f"{wp}.{resolved_type}" == expected_owner:
                    return True

        # Subclases incorporadas de Minecraft (ej. ServerLevel -> Level, ServerPlayer -> Player -> LivingEntity -> Entity)
        cur: Optional[str] = resolved_type
        seen: Set[str] = set()
        while cur and cur not in seen:
            seen.add(cur)
            if cur == expected_owner:
                return True
            cur = BUILTIN_SUPERCLASSES.get(cur)

        # Herencia multi-archivo del mod (ej. SpecialWand -> BaseCustomItem -> Item)
        if project_index is not None:
            candidate = resolved_type
            if "." not in candidate and self.package_name:
                candidate = f"{self.package_name}.{candidate}"
            for anc in project_index.get_ancestors(candidate):
                if anc == expected_owner:
                    return True
                # Combinar ancestro del mod con jerarquía incorporada de MC
                mc_cur: Optional[str] = anc
                mc_seen: Set[str] = set()
                while mc_cur and mc_cur not in mc_seen:
                    mc_seen.add(mc_cur)
                    if mc_cur == expected_owner:
                        return True
                    mc_cur = BUILTIN_SUPERCLASSES.get(mc_cur)

        return False


def _detect_file_yarn_style(imports: List[ImportDecl]) -> bool:
    yarn_prefixes = (
        "net.minecraft.item.",
        "net.minecraft.block.",
        "net.minecraft.world.World",
        "net.minecraft.entity.player.PlayerEntity",
        "net.minecraft.text.",
        "net.minecraft.util.Identifier",
        "net.minecraft.registry.Registries",
    )
    mojang_prefixes = (
        "net.minecraft.world.item.",
        "net.minecraft.world.level.",
        "net.minecraft.network.chat.",
        "net.minecraft.resources.Identifier",
        "net.minecraft.resources.ResourceLocation",
        "net.minecraft.core.registries.BuiltInRegistries",
    )
    y_score = sum(1 for imp in imports if imp.fqn.startswith(yarn_prefixes))
    m_score = sum(1 for imp in imports if imp.fqn.startswith(mojang_prefixes))
    return y_score > m_score


def _find_matching(tokens: List[Token], open_idx: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    for idx in range(open_idx, len(tokens)):
        val = tokens[idx].value
        if val == open_ch:
            depth += 1
        elif val == close_ch:
            depth -= 1
            if depth == 0:
                return idx
    return -1


def _find_matching_backward(tokens: List[Token], close_idx: int, open_ch: str, close_ch: str) -> int:
    depth = 0
    for idx in range(close_idx, -1, -1):
        val = tokens[idx].value
        if val == close_ch:
            depth += 1
        elif val == open_ch:
            depth -= 1
            if depth == 0:
                return idx
    return -1


def _split_call_args(source: str, tokens: List[Token], lparen_idx: int, rparen_idx: int) -> Tuple[List[str], List[Tuple[int, int]]]:
    """Divide argumentos `(a, b, ...)` respetando paréntesis, llaves y corchetes."""
    if rparen_idx <= lparen_idx + 1:
        return [], []

    args_spans: List[Tuple[int, int]] = []
    args_texts: List[str] = []
    depth_paren = 0
    depth_brace = 0
    depth_bracket = 0
    arg_start_tok = lparen_idx + 1

    for idx in range(lparen_idx + 1, rparen_idx):
        val = tokens[idx].value
        if val == "(":
            depth_paren += 1
        elif val == ")":
            depth_paren -= 1
        elif val == "{":
            depth_brace += 1
        elif val == "}":
            depth_brace -= 1
        elif val == "[":
            depth_bracket += 1
        elif val == "]":
            depth_bracket -= 1
        elif val == "," and depth_paren == 0 and depth_brace == 0 and depth_bracket == 0:
            if arg_start_tok <= idx - 1:
                s = tokens[arg_start_tok].start
                e = tokens[idx - 1].end
                args_spans.append((s, e))
                args_texts.append(source[s:e].strip())
            arg_start_tok = idx + 1

    if arg_start_tok <= rparen_idx - 1:
        s = tokens[arg_start_tok].start
        e = tokens[rparen_idx - 1].end
        args_spans.append((s, e))
        args_texts.append(source[s:e].strip())

    return args_texts, args_spans


def _skip_generics_forward(tokens: List[Token], start_idx: int) -> int:
    if start_idx >= len(tokens) or tokens[start_idx].value != "<":
        return start_idx
    depth = 0
    for idx in range(start_idx, len(tokens)):
        v = tokens[idx].value
        if v == "<":
            depth += 1
        elif v == ">":
            depth -= 1
            if depth == 0:
                return idx + 1
        elif v == ">>":
            depth -= 2
            if depth <= 0:
                return idx + 1
        elif v in (";", "{", "}"):
            return start_idx
    return start_idx


def _extract_receiver_start(tokens: List[Token], end_idx: int, min_idx: int) -> int:
    """Camina hacia atrás desde end_idx para encontrar el inicio de la expresión receptora antes de `.`."""
    idx = end_idx
    while idx >= min_idx:
        tok = tokens[idx]
        if tok.value == ")":
            lparen = _find_matching_backward(tokens, idx, "(", ")")
            if lparen < min_idx:
                return idx
            prev = lparen - 1
            if prev >= min_idx and tokens[prev].kind == "IDENT":
                idx = prev
                if idx - 1 >= min_idx and tokens[idx - 1].value == ".":
                    idx -= 2
                    continue
                if idx - 1 >= min_idx and tokens[idx - 1].value == "new":
                    return idx - 1
                k = idx
                while k - 2 >= min_idx and tokens[k - 1].value == "." and tokens[k - 2].kind == "IDENT":
                    k -= 2
                if k - 1 >= min_idx and tokens[k - 1].value == "new":
                    return k - 1
                return idx
            return lparen
        elif tok.value == "]":
            lbr = _find_matching_backward(tokens, idx, "[", "]")
            if lbr < min_idx:
                return idx
            idx = lbr - 1
            continue
        elif tok.kind == "IDENT" or tok.value in ("this", "super"):
            if idx - 1 >= min_idx and tokens[idx - 1].value == ".":
                idx -= 2
                continue
            if idx - 1 >= min_idx and tokens[idx - 1].value == "new":
                return idx - 1
            return idx
        else:
            return idx + 1
    return min_idx


def _pick_style_type(pair: Tuple[str, str], uses_yarn: bool) -> str:
    return pair[1] if uses_yarn else pair[0]


def _infer_receiver_type(
    ast: JavaFileAST,
    tokens: List[Token],
    start_idx: int,
    end_idx: int,
    project_index: Optional["ProjectIndex"] = None,
    _depth: int = 0,
) -> Tuple[Optional[str], bool]:
    """Infiere recursivamente el tipo FQN de `tokens[start_idx..end_idx]` y si es acceso estático a tipo."""
    if start_idx > end_idx or _depth > 8:
        return None, False

    first = tokens[start_idx]

    # Caso 1: `new Type(...)` (o cadena fluent `new Item.Properties().stacksTo(16)`)
    if first.value == "new":
        p = start_idx + 1
        parts: List[str] = []
        while p <= end_idx and tokens[p].kind == "IDENT":
            parts.append(tokens[p].value)
            if p + 2 <= end_idx and tokens[p + 1].value == "." and tokens[p + 2].kind == "IDENT":
                p += 2
            else:
                p += 1
                break
        if parts:
            resolved = ast.resolve_type(".".join(parts))
            p_after_gen = _skip_generics_forward(tokens, p)
            if p_after_gen <= end_idx and tokens[p_after_gen].value == "(":
                rp = _find_matching(tokens, p_after_gen, "(", ")")
                if rp == end_idx:
                    return resolved, False
                if rp != -1 and rp < end_idx and any(resolved.endswith(s) for s in FLUENT_BUILDER_SUFFIXES):
                    return resolved, False
            return resolved, False

    # Caso 2: Cast parentizado `((ItemStack) obj)`
    if first.value == "(" and tokens[end_idx].value == ")":
        inner_start = start_idx + 1
        if inner_start < end_idx and tokens[inner_start].value == "(":
            cast_close = _find_matching(tokens, inner_start, "(", ")")
            if cast_close != -1 and cast_close > inner_start + 1:
                cast_parts = [t.value for t in tokens[inner_start + 1 : cast_close] if t.kind == "IDENT" or t.value == "."]
                if cast_parts:
                    return ast.resolve_type("".join(cast_parts)), False

    # Caso 3: `super` / `this` / `this.field`
    if first.value in ("super", "this") and start_idx == end_idx:
        return ast.superclass_fqn, False

    if first.value == "this" and end_idx == start_idx + 2 and tokens[start_idx + 1].value == "." and tokens[end_idx].kind == "IDENT":
        field_name = tokens[end_idx].value
        if field_name in ast.var_types:
            return ast.var_types[field_name], False

    # Caso 4: Nombre simple o cualificado sin llamadas (`stack`, `Identifier`, `ModItems.RUBY`, `Minecraft.getInstance().player`)
    is_pure_dotted = all(
        (tokens[k].kind == "IDENT" if (k - start_idx) % 2 == 0 else tokens[k].value == ".")
        for k in range(start_idx, end_idx + 1)
    )
    if is_pure_dotted:
        dotted = "".join(t.value for t in tokens[start_idx : end_idx + 1])
        pos = tokens[start_idx].start
        if "." not in dotted:
            vtype = ast.lookup_var_type(dotted, pos)
            if vtype:
                return vtype, False
            if dotted in ast.simple_to_fqn:
                return ast.simple_to_fqn[dotted], True
            if dotted in ast.static_member_to_owner:
                return ast.static_member_to_owner[dotted], False
            if dotted and dotted[0].isupper():
                return ast.resolve_type(dotted), True
            return None, False
        else:
            parts = dotted.split(".")
            # Campo estático de otra clase del proyecto (ej. `ModItems.RUBY`)
            if project_index is not None and len(parts) == 2:
                owner_fqn = ast.resolve_type(parts[0])
                if "." not in owner_fqn and ast.package_name:
                    owner_fqn = f"{ast.package_name}.{owner_fqn}"
                ft = project_index.lookup_field_type(owner_fqn, parts[1])
                if ft:
                    return ft, False
            # Campo conocido en `Minecraft` / `MinecraftClient` (ej. `client.player`, `client.world`)
            if len(parts) == 2:
                base_t = ast.lookup_var_type(parts[0], pos)
                if base_t in ("net.minecraft.client.Minecraft", "net.minecraft.client.MinecraftClient"):
                    if parts[1] == "player":
                        return _pick_style_type(
                            ("net.minecraft.client.player.LocalPlayer", "net.minecraft.client.network.ClientPlayerEntity"),
                            ast.uses_yarn_style,
                        ), False
                    if parts[1] in ("world", "level"):
                        return _pick_style_type(
                            ("net.minecraft.client.multiplayer.ClientLevel", "net.minecraft.client.world.ClientWorld"),
                            ast.uses_yarn_style,
                        ), False
                    if parts[1] in ("textRenderer", "font"):
                        return _pick_style_type(
                            ("net.minecraft.client.gui.Font", "net.minecraft.client.font.TextRenderer"),
                            ast.uses_yarn_style,
                        ), False
                if base_t is not None:
                    return None, False
            resolved = ast.resolve_type(dotted)
            is_type = parts[-1][:1].isupper()
            return (resolved, True) if is_type else (None, False)

    # Caso 5: Cadena que termina en `.method(...)` — inferencia recursiva desde el último eslabón
    if tokens[end_idx].value == ")":
        lparen = _find_matching_backward(tokens, end_idx, "(", ")")
        if lparen > start_idx and tokens[lparen - 1].kind == "IDENT":
            last_method = tokens[lparen - 1].value

            # 5a. Desempaquetado de genéricos: `list.get(0)`, `opt.get()`, `opt.orElseThrow()`, `map.get(k)`, `holder.value()`
            if last_method in {"get", "orElse", "orElseThrow", "getFirst", "getLast", "value"} and lparen - 2 >= start_idx and tokens[lparen - 2].value == ".":
                inner_start_tok = tokens[start_idx]
                if lparen - 3 == start_idx and inner_start_tok.kind == "IDENT":
                    sv = ast.lookup_var(inner_start_tok.value, inner_start_tok.start)
                    if sv and sv.generic_args:
                        base_simple = sv.type_fqn.rsplit(".", 1)[-1]
                        if base_simple in {"Map", "HashMap", "LinkedHashMap", "ConcurrentHashMap"} and len(sv.generic_args) >= 2:
                            return sv.generic_args[1], False
                        if base_simple in {"List", "ArrayList", "Set", "Collection", "Optional", "Holder", "RegistryEntry", "DefaultedList", "NonNullList"}:
                            return sv.generic_args[0], False

            # 5b. Retorno conocido en tabla de métodos MC (ej. `player.getWorld().getBlockState(pos.up())`)
            if last_method in MC_RETURN_TYPES:
                return _pick_style_type(MC_RETURN_TYPES[last_method], ast.uses_yarn_style), False

            # 5c. Si hay `.` antes del método, inspeccionar el receptor interno recursivamente y ProjectIndex
            if lparen - 2 >= start_idx and tokens[lparen - 2].value == ".":
                inner_type, _ = _infer_receiver_type(
                    ast, tokens, start_idx, lparen - 3, project_index=project_index, _depth=_depth + 1
                )
                if inner_type:
                    if project_index is not None:
                        lookup_owner = inner_type
                        if "." not in lookup_owner and ast.package_name:
                            lookup_owner = f"{ast.package_name}.{lookup_owner}"
                        mod_ret = project_index.lookup_method_return_type(lookup_owner, last_method)
                        if mod_ret:
                            return mod_ret, False
                    if any(inner_type.endswith(s) for s in FLUENT_BUILDER_SUFFIXES):
                        return inner_type, False
                    if last_method in FACTORY_METHOD_NAMES:
                        return inner_type, False
                    if last_method in {"copy", "split", "copyWithCount", "with", "setValue", "cycle", "add", "subtract"}:
                        return inner_type, False

    # Caso 6: Cadena que termina en campo tras llamada (ej. `Minecraft.getInstance().player`)
    if tokens[end_idx].kind == "IDENT" and end_idx - 1 >= start_idx and tokens[end_idx - 1].value == ".":
        field_name = tokens[end_idx].value
        inner_type, _ = _infer_receiver_type(
            ast, tokens, start_idx, end_idx - 2, project_index=project_index, _depth=_depth + 1
        )
        if inner_type in ("net.minecraft.client.Minecraft", "net.minecraft.client.MinecraftClient"):
            if field_name == "player":
                return _pick_style_type(
                    ("net.minecraft.client.player.LocalPlayer", "net.minecraft.client.network.ClientPlayerEntity"),
                    ast.uses_yarn_style,
                ), False
            if field_name in ("world", "level"):
                return _pick_style_type(
                    ("net.minecraft.client.multiplayer.ClientLevel", "net.minecraft.client.world.ClientWorld"),
                    ast.uses_yarn_style,
                ), False

    return None, False


def _parse_generic_args(ast: JavaFileAST, tokens: List[Token], lt_idx: int, after_gt_idx: int) -> List[str]:
    """Extrae los tipos genéricos top-level dentro de `<T1, T2>` resueltos a FQN."""
    if lt_idx >= after_gt_idx or tokens[lt_idx].value != "<":
        return []
    args: List[str] = []
    cur_parts: List[str] = []
    depth = 0
    for idx in range(lt_idx + 1, after_gt_idx - 1):
        v = tokens[idx].value
        if v == "<":
            depth += 1
        elif v == ">":
            depth -= 1
        elif v == "," and depth == 0:
            if cur_parts:
                args.append(ast.resolve_type("".join(cur_parts)))
            cur_parts = []
        elif depth == 0 and (tokens[idx].kind == "IDENT" or v == "."):
            cur_parts.append(v)
    if cur_parts:
        args.append(ast.resolve_type("".join(cur_parts)))
    return args


def _compute_brace_scopes(tokens: List[Token], source_len: int) -> List[Tuple[int, int]]:
    """Devuelve para cada índice de token el rango de caracteres `(scope_start, scope_end)` del bloque `{...}`."""
    n = len(tokens)
    scopes: List[Tuple[int, int]] = [(0, source_len)] * n
    stack: List[int] = []
    block_spans: List[Tuple[int, int, int, int]] = []  # (open_tok_idx, close_tok_idx, start_char, end_char)

    for idx, tok in enumerate(tokens):
        if tok.value == "{":
            stack.append(idx)
        elif tok.value == "}" and stack:
            open_idx = stack.pop()
            block_spans.append((open_idx, idx, tokens[open_idx].start, tok.end))

    # Ordenar de bloques más grandes a más pequeños para que los internos sobrescriban a los externos
    block_spans.sort(key=lambda b: (b[1] - b[0]), reverse=True)
    for open_idx, close_idx, s_char, e_char in block_spans:
        for k in range(open_idx, close_idx + 1):
            scopes[k] = (s_char, e_char)
    return scopes


def _register_var(ast: JavaFileAST, name: str, type_fqn: str, generic_args: List[str], scope_start: int, scope_end: int) -> None:
    ast.scoped_vars.setdefault(name, []).append(
        ScopedVar(
            name=name,
            type_fqn=type_fqn,
            generic_args=generic_args,
            scope_start=scope_start,
            scope_end=scope_end,
        )
    )
    ast.var_types[name] = type_fqn


def _extract_lambda_param_types(ast: JavaFileAST, scopes: List[Tuple[int, int]]) -> None:
    """Infiere tipos de parámetros de lambdas en callbacks de eventos Fabric con scope acotado."""
    toks = ast.tokens
    n = len(toks)
    i = ast.header_token_end_idx

    while i + 4 < n:
        if (
            toks[i].kind == "IDENT"
            and toks[i + 1].value == "."
            and toks[i + 2].kind == "IDENT"
            and toks[i + 3].value == "."
            and toks[i + 4].value == "register"
            and i + 5 < n
            and toks[i + 5].value == "("
        ):
            sig = FABRIC_CALLBACK_LAMBDA_SIGNATURES.get((toks[i].value, toks[i + 2].value))
            if sig:
                lp = i + 5
                rp = _find_matching(toks, lp, "(", ")")
                if rp != -1:
                    lambda_start = lp + 1
                    param_names: List[str] = []
                    if lambda_start < rp and toks[lambda_start].value == "(":
                        p_close = _find_matching(toks, lambda_start, "(", ")")
                        if p_close != -1 and p_close + 1 < rp and toks[p_close + 1].value == "->":
                            cur_group: List[Token] = []
                            for k in range(lambda_start + 1, p_close):
                                if toks[k].value == ",":
                                    if cur_group and cur_group[-1].kind == "IDENT":
                                        param_names.append(cur_group[-1].value)
                                    cur_group = []
                                else:
                                    cur_group.append(toks[k])
                            if cur_group and cur_group[-1].kind == "IDENT":
                                param_names.append(cur_group[-1].value)
                    elif (
                        lambda_start + 1 < rp
                        and toks[lambda_start].kind == "IDENT"
                        and toks[lambda_start + 1].value == "->"
                    ):
                        param_names.append(toks[lambda_start].value)

                    if len(param_names) == len(sig):
                        sc_start, sc_end = toks[lp].start, toks[rp].end
                        for pname, type_pair in zip(param_names, sig):
                            _register_var(ast, pname, _pick_style_type(type_pair, ast.uses_yarn_style), [], sc_start, sc_end)
        i += 1


def _extract_var_types(ast: JavaFileAST, project_index: Optional["ProjectIndex"] = None) -> None:
    """Extrae tabla con scopes léxicos de campos, parámetros, variables locales, for-each y lambdas."""
    tokens = ast.tokens
    n = len(tokens)
    scopes = _compute_brace_scopes(tokens, len(ast.source))
    i = ast.header_token_end_idx

    while i < n:
        tok = tokens[i]

        # `for (var item : collection)` -> inferir tipo elemento desde `collection`
        if tok.value == "var" and i + 3 < n and tokens[i + 1].kind == "IDENT" and tokens[i + 2].value == ":":
            var_name = tokens[i + 1].value
            coll_tok = tokens[i + 3]
            if coll_tok.kind == "IDENT":
                coll_sv = ast.lookup_var(coll_tok.value, coll_tok.start)
                if coll_sv and coll_sv.generic_args:
                    # Scope: el bucle `for (...) { ... }` o sentencia siguiente
                    sc_s, sc_e = scopes[i]
                    # Intentar acotar al cuerpo `{ ... }` del `for`
                    k = i + 3
                    while k < n and tokens[k].value != ")":
                        k += 1
                    if k + 1 < n and tokens[k + 1].value == "{":
                        cb = _find_matching(tokens, k + 1, "{", "}")
                        if cb != -1:
                            sc_s, sc_e = tokens[k + 1].start, tokens[cb].end
                    _register_var(ast, var_name, coll_sv.generic_args[0], [], sc_s, sc_e)
            i += 2
            continue

        # `var x = <expr>;`
        if tok.value == "var" and i + 3 < n and tokens[i + 1].kind == "IDENT" and tokens[i + 2].value == "=":
            var_name = tokens[i + 1].value
            rhs_start = i + 3
            rhs_end = rhs_start
            while rhs_end < n and tokens[rhs_end].value != ";":
                rhs_end += 1
            if rhs_end > rhs_start:
                inferred, _ = _infer_receiver_type(ast, tokens, rhs_start, rhs_end - 1, project_index=project_index)
                if inferred:
                    sc_s, sc_e = scopes[i]
                    _register_var(ast, var_name, inferred, [], sc_s, sc_e)
            i += 2
            continue

        # Declaración explícita: `TypeName [<...>] [[]] varName (= | ; | , | ) | :)`
        if tok.kind == "IDENT" and tok.value not in NON_TYPE_KEYWORDS and tok.value[0].isupper():
            if i > 0 and tokens[i - 1].value in (".", "new", "@", "::", "extends", "implements", "throws", "instanceof"):
                i += 1
                continue

            j = i
            type_parts = [tokens[j].value]
            while j + 2 < n and tokens[j + 1].value == "." and tokens[j + 2].kind == "IDENT":
                type_parts.append(tokens[j + 2].value)
                j += 2
            j += 1

            gen_start = j
            j = _skip_generics_forward(tokens, j)
            generic_args = _parse_generic_args(ast, tokens, gen_start, j) if j > gen_start else []

            while j + 1 < n and tokens[j].value == "[" and tokens[j + 1].value == "]":
                j += 2
            if j < n and tokens[j].value == "...":
                j += 1

            if j < n and tokens[j].kind == "IDENT":
                var_name = tokens[j].value
                next_val = tokens[j + 1].value if j + 1 < n else ""
                if next_val in ("=", ";", ",", ")", ":"):
                    resolved = ast.resolve_type(".".join(type_parts))
                    sc_s, sc_e = scopes[i]
                    # Si es parámetro de método `(Type var, ...) { body }`, acotar scope al cuerpo del método
                    if next_val in (",", ")"):
                        # Buscar `)` que cierra los parámetros y el `{` inmediato
                        k = j + 1
                        while k < n and tokens[k].value != ")":
                            k += 1
                        if k + 1 < n and tokens[k + 1].value == "{":
                            cb = _find_matching(tokens, k + 1, "{", "}")
                            if cb != -1:
                                sc_s, sc_e = tokens[k + 1].start, tokens[cb].end
                        elif k + 1 < n and tokens[k + 1].value == "throws":
                            m_idx = k + 2
                            while m_idx < n and tokens[m_idx].value not in ("{", ";"):
                                m_idx += 1
                            if m_idx < n and tokens[m_idx].value == "{":
                                cb = _find_matching(tokens, m_idx, "{", "}")
                                if cb != -1:
                                    sc_s, sc_e = tokens[m_idx].start, tokens[cb].end
                    elif next_val == ":":
                        # Bucle `for (Type var : coll) { ... }`
                        k = j + 1
                        while k < n and tokens[k].value != ")":
                            k += 1
                        if k + 1 < n and tokens[k + 1].value == "{":
                            cb = _find_matching(tokens, k + 1, "{", "}")
                            if cb != -1:
                                sc_s, sc_e = tokens[k + 1].start, tokens[cb].end

                    _register_var(ast, var_name, resolved, generic_args, sc_s, sc_e)
                    i = j + 1
                    continue

        i += 1

    # Inferencia de parámetros en lambdas de callbacks Fabric
    _extract_lambda_param_types(ast, scopes)


def _extract_class_hierarchy_and_methods(ast: JavaFileAST) -> None:
    """Extrae nombre de clase, superclase (`extends`), interfaces y declaraciones de métodos."""
    toks = ast.tokens
    n = len(toks)
    brace_depth = 0
    i = ast.header_token_end_idx
    saw_override = False

    while i < n:
        tok = toks[i]

        if tok.value == "{":
            brace_depth += 1
            i += 1
            continue
        if tok.value == "}":
            brace_depth = max(0, brace_depth - 1)
            saw_override = False
            i += 1
            continue

        if brace_depth == 0 and tok.value in ("class", "interface", "enum", "record") and ast.primary_class_name is None:
            if i + 1 < n and toks[i + 1].kind == "IDENT":
                ast.primary_class_name = toks[i + 1].value

        if brace_depth == 0 and tok.value == "extends" and ast.superclass_fqn is None:
            j = i + 1
            parts: List[str] = []
            while j < n and toks[j].kind == "IDENT":
                parts.append(toks[j].value)
                if j + 2 < n and toks[j + 1].value == "." and toks[j + 2].kind == "IDENT":
                    j += 2
                else:
                    break
            if parts:
                ast.superclass_fqn = ast.resolve_type(".".join(parts))

        if brace_depth == 0 and tok.value == "implements":
            j = i + 1
            while j < n and toks[j].value != "{":
                if toks[j].kind == "IDENT":
                    parts = [toks[j].value]
                    while j + 2 < n and toks[j + 1].value == "." and toks[j + 2].kind == "IDENT":
                        parts.append(toks[j + 2].value)
                        j += 2
                    ast.interfaces_fqns.append(ast.resolve_type(".".join(parts)))
                    j = _skip_generics_forward(toks, j + 1)
                    continue
                j += 1

        if brace_depth == 1:
            if tok.value == "@" and i + 1 < n and toks[i + 1].value == "Override":
                saw_override = True
                i += 2
                continue

            if tok.kind == "IDENT" and i + 1 < n and toks[i + 1].value == "(":
                prev_tok = toks[i - 1] if i > 0 else None
                if prev_tok is not None and (
                    prev_tok.kind == "IDENT"
                    or prev_tok.value in (">", "]", "void", "boolean", "int", "long", "float", "double", "byte", "short", "char")
                ):
                    rp = _find_matching(toks, i + 1, "(", ")")
                    if rp != -1:
                        k = rp + 1
                        if k < n and toks[k].value == "throws":
                            k += 1
                            while k < n and toks[k].value not in ("{", ";"):
                                k += 1
                        if k < n and toks[k].value == "{":
                            params_texts, _ = _split_call_args(ast.source, toks, i + 1, rp)
                            ret_fqn: Optional[str] = None
                            if prev_tok.kind == "IDENT":
                                ret_fqn = ast.resolve_type(prev_tok.value)
                            ast.method_decls.append(
                                MethodDeclNode(
                                    name=tok.value,
                                    name_token=tok,
                                    arity=len(params_texts),
                                    has_override=saw_override,
                                    line=tok.line,
                                    return_type_fqn=ret_fqn,
                                )
                            )
                            saw_override = False
                            i = k
                            continue

            if tok.value == ";":
                saw_override = False

        i += 1


def parse_java_file(source: str, project_index: Optional["ProjectIndex"] = None) -> JavaFileAST:
    """Construye un AST ligero con tabla de símbolos, lambdas Fabric, herencia y spans exactos."""
    all_toks = tokenize_java(source)
    toks = code_tokens(all_toks)
    ast = JavaFileAST(source=source, all_tokens=all_toks, tokens=toks)

    n = len(toks)
    i = 0

    # 1. Package e imports
    while i < n:
        if toks[i].value == "package":
            i += 1
            parts: List[str] = []
            while i < n and toks[i].value != ";":
                parts.append(toks[i].value)
                i += 1
            if i < n and toks[i].value == ";":
                ast.package_name = "".join(parts)
                ast.package_end = toks[i].end
                i += 1
            continue

        if toks[i].value == "import":
            imp_start_tok = toks[i]
            i += 1
            is_static = False
            if i < n and toks[i].value == "static":
                is_static = True
                i += 1
            parts = []
            while i < n and toks[i].value != ";":
                parts.append(toks[i].value)
                i += 1
            if i < n and toks[i].value == ";":
                fqn = "".join(parts)
                is_wildcard = fqn.endswith(".*")
                decl = ImportDecl(
                    fqn=fqn,
                    is_static=is_static,
                    is_wildcard=is_wildcard,
                    start=imp_start_tok.start,
                    end=toks[i].end,
                    line=imp_start_tok.line,
                )
                ast.imports.append(decl)
                ast.import_section_end = toks[i].end
                if not is_static:
                    if is_wildcard:
                        ast.wildcard_packages.append(fqn[:-2])
                    else:
                        simple = fqn.rsplit(".", 1)[-1]
                        ast.simple_to_fqn[simple] = fqn
                elif not is_wildcard and "." in fqn:
                    owner_part, member_part = fqn.rsplit(".", 1)
                    ast.static_member_to_owner[member_part] = owner_part
                i += 1
            continue

        break

    ast.header_token_end_idx = i
    if ast.import_section_end == 0:
        ast.import_section_end = ast.package_end
    ast.uses_yarn_style = _detect_file_yarn_style(ast.imports)

    # 2. Jerarquía de clase, métodos y tipos de variables/lambdas
    _extract_class_hierarchy_and_methods(ast)
    _extract_var_types(ast, project_index=project_index)

    # 3. Anotaciones, constructores, invocaciones y accesos a campos
    idx = ast.header_token_end_idx
    while idx < n:
        tok = toks[idx]

        # Anotaciones
        if tok.value == "@" and idx + 1 < n and toks[idx + 1].kind == "IDENT":
            j = idx + 1
            ann_parts = [toks[j].value]
            while j + 2 < n and toks[j + 1].value == "." and toks[j + 2].kind == "IDENT":
                ann_parts.append(toks[j + 2].value)
                j += 2
            ann_name = ".".join(ann_parts)
            resolved_ann = ast.resolve_type(ann_name)
            end_pos = toks[j].end
            raw_args = ""
            if j + 1 < n and toks[j + 1].value == "(":
                rp = _find_matching(toks, j + 1, "(", ")")
                if rp != -1:
                    raw_args = source[toks[j + 1].start : toks[rp].end]
                    end_pos = toks[rp].end
            ast.annotations.append(
                AnnotationNode(
                    name=ann_name,
                    resolved_fqn=resolved_ann,
                    raw_args=raw_args,
                    start=tok.start,
                    end=end_pos,
                    line=tok.line,
                )
            )
            idx += 1
            continue

        # Constructores `new Type [<...>] (args)`
        if tok.value == "new" and idx + 1 < n and toks[idx + 1].kind == "IDENT":
            j = idx + 1
            type_parts = [toks[j].value]
            while j + 2 < n and toks[j + 1].value == "." and toks[j + 2].kind == "IDENT":
                type_parts.append(toks[j + 2].value)
                j += 2
            after_type = _skip_generics_forward(toks, j + 1)
            if after_type < n and toks[after_type].value == "(":
                rp = _find_matching(toks, after_type, "(", ")")
                if rp != -1:
                    is_anon = rp + 1 < n and toks[rp + 1].value == "{"
                    if not is_anon:
                        type_text = ".".join(type_parts)
                        args_texts, args_spans = _split_call_args(source, toks, after_type, rp)
                        ast.ctor_calls.append(
                            CtorCallNode(
                                type_text=type_text,
                                type_fqn=ast.resolve_type(type_text),
                                args_texts=args_texts,
                                args_spans=args_spans,
                                start=tok.start,
                                end=toks[rp].end,
                                line=tok.line,
                            )
                        )
            idx += 1
            continue

        # Invocaciones `receiver.method(args)` y accesos a campo `receiver.field`
        if tok.value == "." and idx > ast.header_token_end_idx and idx + 1 < n and toks[idx + 1].kind == "IDENT":
            member_tok = toks[idx + 1]
            recv_start = _extract_receiver_start(toks, idx - 1, ast.header_token_end_idx)
            recv_end = idx - 1

            if recv_start <= recv_end:
                recv_text = source[toks[recv_start].start : toks[recv_end].end]
                recv_type, is_static_like = _infer_receiver_type(
                    ast, toks, recv_start, recv_end, project_index=project_index
                )

                after_member = idx + 2
                if after_member < n and toks[after_member].value == "(":
                    rp = _find_matching(toks, after_member, "(", ")")
                    if rp != -1:
                        args_texts, args_spans = _split_call_args(source, toks, after_member, rp)
                        ast.method_calls.append(
                            MethodCallNode(
                                receiver_text=recv_text,
                                receiver_type_fqn=recv_type,
                                method_name=member_tok.value,
                                method_token=member_tok,
                                args_texts=args_texts,
                                args_spans=args_spans,
                                is_static_like=is_static_like,
                                start=toks[recv_start].start,
                                end=toks[rp].end,
                                line=member_tok.line,
                            )
                        )
                elif after_member < n and toks[after_member].value not in ("(", "::", "."):
                    if recv_type is not None:
                        ast.field_accesses.append(
                            FieldAccessNode(
                                receiver_text=recv_text,
                                receiver_type_fqn=recv_type,
                                field_name=member_tok.value,
                                field_token=member_tok,
                                is_static_like=is_static_like,
                                start=toks[recv_start].start,
                                end=member_tok.end,
                                line=member_tok.line,
                            )
                        )
                elif after_member == n and recv_type is not None:
                    ast.field_accesses.append(
                        FieldAccessNode(
                            receiver_text=recv_text,
                            receiver_type_fqn=recv_type,
                            field_name=member_tok.value,
                            field_token=member_tok,
                            is_static_like=is_static_like,
                            start=toks[recv_start].start,
                            end=member_tok.end,
                            line=member_tok.line,
                        )
                    )

        idx += 1

    return ast
