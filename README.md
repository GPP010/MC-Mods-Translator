# MC-Mods-Translator

Herramienta local para actualizar y portar mods de **Minecraft Java Edition** entre **1.20.2 y 26.3+** (Fabric, Forge y NeoForge), sin depender de LLMs ni servicios externos.

La idea es automatizar toda la parte mecánica que se repite en cada versión o cambio de loader: actualizar `build.gradle`, `gradle.properties`, `libs.versions.toml`, `fabric.mod.json` / `neoforge.mods.toml`, traducir clases y métodos entre Yarn y nombres oficiales de Mojang, convertir registros básicos entre loaders, migrar recetas/datapacks/modelos y dejar en `MIGRATION_REPORT.md` exactamente qué requiere revisión manual.

---

## Qué conversiones soporta

- **Fabric → Fabric** (`1.20.2` hasta `26.3+`)
- **Forge / NeoForge → NeoForge** (`1.20.2` hasta `26.3+`)
- **Forge / NeoForge → Fabric** (conversión de metadatos, Gradle, `@Mod` → `ModInitializer`, `DeferredRegister`/`RegistryObject`/`DeferredItem` → `Registry.register`, `.get()` → referencia directa, `@OnlyIn`/`Dist`/`ModList`/`FMLPaths` → equivalentes de Fabric)
- **Fabric → NeoForge** (conversión de `fabric.mod.json` → `neoforge.mods.toml`, Gradle ModDevGradle, traducción automática de Yarn a Mojang oficial, `ModInitializer` → `@Mod(IEventBus)`, `Registry.register` estáticos → `DeferredRegister` y utilidades de `FabricLoader` → `ModList`/`FMLPaths`)

---

## Requisitos

- **Python 3.9+** (`typer`, `rich`, `PyYAML`, `packaging`).
- **Java (solo si usas `--build`):** Java 17 (`1.20.2–1.20.4`), Java 21 (`1.20.5–1.21.11`) o Java 25 (`26.1+`). Para analizar y reescribir el código no necesitas tener ese JDK instalado.
- **Git (opcional):** solo si eliges `--mode git-branch` en lugar de copia aislada.

Instalación de dependencias Python (una sola vez):

```bash
pip install -e .
```

En Windows:

```bat
py -3 -m pip install -e .
```

---

## Arrancar rápido

Sin argumentos se abre la interfaz web local en `127.0.0.1:8765`, donde puedes elegir carpeta, loader destino, versión, simular cambios y revisar diffs antes de aplicar nada:

- **macOS / Linux:**
  ```bash
  ./start.sh
  ```
- **Windows (doble clic o CMD):**
  ```bat
  start.bat
  ```
- **Windows (PowerShell):**
  ```powershell
  .\start.ps1
  ```

Si prefieres menú en terminal: `./start.sh wizard`.

---

## Ejemplos desde terminal

```bash
# Ver versiones del catálogo (1.20.2 -> 26.3)
./start.sh versions

# Simular actualización de un mod Fabric a 26.3 viendo los diffs
./start.sh migrate /ruta/al/mod --to 26.3 --dry-run --show-diff

# Portar un mod de Forge o NeoForge a Fabric 26.3 (sobre una copia segura)
./start.sh migrate /ruta/al/mod-forge --to 26.3 --target-loader fabric

# Portar un mod de Fabric (incluso en Yarn) a NeoForge 26.3
./start.sh migrate /ruta/al/mod-fabric --to 26.3 --target-loader neoforge

# Actualizar un mod Forge 1.20.x a NeoForge 26.3
./start.sh migrate /ruta/al/mod-forge --to 26.3 --target-loader neoforge

# Migrar varios mods dentro de una carpeta de golpe
./start.sh batch /ruta/carpeta-mods --to 26.3 --target-loader auto

# Compilar al final y aplicar auto-reparaciones básicas de javac (sin LLM)
./start.sh migrate /ruta/al/mod --to 26.3 --build --java-home /ruta/al/jdk-25
```

> En Windows sustituye `./start.sh` por `start.bat` o `mc-migrate.cmd`.

---

## Qué hace automáticamente

- **Build y metadatos:** actualiza `gradle-wrapper.properties`, `gradle.properties`, `gradle/libs.versions.toml`, `build.gradle` / `build.gradle.kts`, `fabric.mod.json`, `META-INF/neoforge.mods.toml` / `mods.toml` y `*.mixins.json`. Al cambiar de loader guarda una copia `.pre-loader-migration.bak` de tu `build.gradle` original.
- **Código Java (AST):** preserva comentarios, formato y strings literales. Incluye índice multi-archivo de herencia y tipos de retorno, scopes por bloque, inferencia de genéricos (`List<T>`, `Optional<T>`, `for-each`) y lambdas de eventos Fabric (`UseBlockCallback`, `PlayerBlockBreakEvents`, `ServerTickEvents`, etc.).
- **Cambios de Minecraft 1.20.2 → 26.3+:** `ResourceLocation` / `util.Identifier` → `resources.Identifier`, `Settings` → `Properties`, `DataComponents`, inyección de `.registryKey()` / `.setId()` en registros inline (`1.21.2+`), `@Override` + `super.*`, y traducción de descriptores JVM (`Lnet/minecraft/...;`) dentro de anotaciones de Mixins.
- **Recursos y datapacks:** carpetas plurales → singulares (`1.21+`), recetas crafting/horno/cortapiedras (`result.id`, ingredientes `1.21.2+`), `minecraft:set_nbt` → `minecraft:set_custom_data` en loot tables, generación de `assets/<modid>/items/<item>.json` (`1.21.4+`, incluyendo `custom_model_data` con `range_dispatch`) y `pack.mcmeta`.

---

## Ampliar cobertura con mappings oficiales

Trae 320+ reglas YAML integradas en `rules/`. Para cubrir miles de clases/métodos de golpe en mods grandes:

```bash
# Descarga y cruza Yarn + Intermediary + Mojang ProGuard en caché local offline
./start.sh fetch-mappings --from 1.21.1 --to 26.3

# O pasa tu propio archivo .tiny / .jar o reglas YAML extra
./start.sh migrate /ruta/al/mod --to 26.3 --mappings-file mappings.tiny --rules mis-reglas.yaml
```

---

## Qué deja para revisión manual

Nunca pisa el mod original sin copia previa o rama Git, y lista en **`MIGRATION_REPORT.md`** todo lo que requiere revisión tuya:

- Shaders (`.vsh`, `.fsh`, `.glsl`) y Mixins complejos sobre renderizado.
- Eventos complejos entre loaders (`@SubscribeEvent` ↔ callbacks de Fabric), Capabilities / Data Attachments, networking personalizado (`SimpleChannel` / `RegisterPayloadHandlersEvent` / `ServerPlayNetworking`) y configuraciones (`ForgeConfigSpec` / `ModConfigSpec`).
- APIs eliminadas en Fabric `26.3` sin reemplazo en una línea (`FuelRegistry`, `CompostingChanceRegistry`, `StrippableBlockRegistry`, etc.).
- Imports `net.minecraft.*` sin regla conocida (se muestran en la pestaña *Cobertura*).

---

## Tests

```bash
python3 -m unittest discover -s tests -v
```
