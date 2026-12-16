<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/banner-dark.svg">
  <img src="../../docs/banner-light.svg" alt="Gradus" width="440">
</picture>

[![CI](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml/badge.svg)](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776ab?style=flat-square)
![License MIT](https://img.shields.io/badge/license-MIT-3da639?style=flat-square)
![Status pre-1.0](https://img.shields.io/badge/status-pre--1.0-fb923c?style=flat-square)

**Un runtime por capas para agentes de código.** Gradus convierte el flujo del modelo en sesiones que usan herramientas, y da a cada sesión una copia privada del workspace que se fusiona de vuelta al terminar.

[English](en.md) · [中文](../../README.md) · [日本語](ja.md) · [한국어](ko.md) · [Español](es.md) · [Français](fr.md) · [Deutsch](de.md)

<br>

<img src="../../docs/web-ui.gif" alt="La interfaz web de Gradus: una sesión transmitiendo una respuesta y ejecutando una herramienta bash" width="820">

<sub>Un turno: respuesta en streaming → llamada a la herramienta <code>bash</code> → su resultado.</sub>

</div>

Necesitas Python 3.13 y un modelo (tres líneas en `.env`). Todos los pasos en [Inicio rápido](#-inicio-rápido).

```bash
git clone https://github.com/xyzhhh123/Mneme.git
git clone https://github.com/xyzhhh123/Gradus.git
cd Gradus && uv sync
uv run gradus
```

## 🎯 Por qué Gradus

Tres afirmaciones que lo separan del arnés de agentes habitual.

1. 🧠 **La transcripción pertenece a la sesión, no al proveedor.** El historial se guarda en una representación neutral y se traduce en cada petición, así que una sesión puede saltar entre endpoints de estilo Anthropic, OpenAI y Gemini a mitad de conversación. Los campos privados del proveedor —como la `signature` de un bloque de razonamiento— no sobreviven al viaje; el resto sí.
2. 📦 **El agente nunca edita tu workspace directamente.** Cada sesión trabaja sobre una copia — un `git worktree` si el workspace es un repositorio, un árbol filtrado si no — y los cambios se fusionan solo al cerrar. Un proceso muerto no te cuesta nada.
3. 🧰 **Es un runtime, no una aplicación.** Cuatro paquetes con importaciones en una sola dirección. `ai` no sabe nada de lo que hay encima, así que puedes llevarte la capa de protocolo y dejar el resto; `agent` te da un bucle y una fachada sin CLI adjunto.

## ✨ Características

- 🔌 **Cuatro protocolos de modelo, una forma interna** — Anthropic Messages, OpenAI Chat Completions, OpenAI Responses y Gemini se reducen a un modelo de mensajes y 12 eventos de streaming. Gemini sigue el formato documentado y está todavía **en pruebas** (sin endpoint real verificado).
- 🔁 **Un bucle de herramientas con control real** — un bucle asíncrono, 9 hooks, 9 eventos de nivel de ejecución, herramientas en paralelo, `steer` / `follow_up`, cancelación y reintentos.
- 🛡️ **Ejecución en sandbox** — `restricted` en Windows sin derechos de administrador, además de `appcontainer` (obsoleto), `docker` y `local`. Ver [El sandbox](#-el-sandbox).
- 👥 **Más de un agente** — equipos multiagente, tareas en segundo plano, tareas programadas y recuperación de transcripciones se incluyen como herramientas en la capa `coding`.
- 🧩 **MCP y extensiones** — servidores MCP por proyecto con confianza explícita y OAuth, además de herramientas Python, comandos de barra y skills `SKILL.md` cargadas desde `.gradus/`.
- 🐍 **Codemode** — el modelo escribe Python que llama a `tools.*`; solo `text()` / `return` entran en el contexto.
- 💾 **Sesiones y contexto** — historial JSONL, reanudación, presupuesto de tokens, compactación automática y cambio de modelo a mitad de sesión.

## 📊 SWE-bench Verified (subconjunto de 22 tareas)

Gradus ejecutó estas 22 tareas en Modal con DeepSeek V4.1 Flash.

- **19/22 (86,36%)** — Resultado del evaluador oficial
- **22/22 (100%)** — Tras [descontar los fallos del entorno](../../bench/grade.py)

Las tres tareas restantes de `requests` superaron las 18 pruebas específicas. Cuatro pruebas de regresión fallaron al verificar certificados TLS. Esas mismas pruebas también fallaron con los parches de referencia.

<details>
<summary>Distribución de las 22 tareas en 11 repositorios</summary>

| Repositorio | Tareas | PR # | Resueltas según el evaluador oficial |
|---|---:|---|---:|
| `psf/requests` | 3 | 1724, 1766, 1921 | 0/3 |
| `pylint-dev/pylint` | 3 | 4604, 4661, 4970 | 3/3 |
| `pytest-dev/pytest` | 3 | 5262, 10051, 10081 | 3/3 |
| `django/django` | 2 | 10097, 10880 | 2/2 |
| `pydata/xarray` | 2 | 2905, 3095 | 2/2 |
| `scikit-learn/scikit-learn` | 2 | 10297, 10844 | 2/2 |
| `sphinx-doc/sphinx` | 2 | 10323, 10435 | 2/2 |
| `sympy/sympy` | 2 | 11618, 12096 | 2/2 |
| `matplotlib/matplotlib` | 1 | 13989 | 1/1 |
| `mwaskom/seaborn` | 1 | 3069 | 1/1 |
| `pallets/flask` | 1 | 5014 | 1/1 |

[Lista completa de tareas](../../bench/tasks-all-unique.jsonl)

</details>

## 🚀 Inicio rápido

### 💻 Ejecutar la CLI

```bash
uv sync
```

O instálalo como herramienta si prefieres no mantener un clon del repositorio:

```bash
uv tool install --no-sources git+https://github.com/xyzhhh123/Gradus
```

Los ejemplos siguientes se ejecutan entonces como `gradus` en lugar de `uv run gradus`.

Escribe un bloque de conexión en `<workspace>/.env`:

```ini
GRADUS_SERVICE=kimi-compat
GRADUS_MODEL=kimi-k2.7-code
GRADUS_API_KEY=sk-...
```

```bash
uv run gradus                      # workspace = directorio actual
uv run gradus --workspace ../app   # o apúntalo a otro sitio
uv run gradus --sandbox docker     # auto -> restricted -> appcontainer -> docker -> local
```

Una clave por sí sola no identifica un proveedor, así que servicio, modelo y clave se configuran juntos. Los flags de la CLI tienen prioridad sobre `.env`, que a su vez tiene prioridad sobre `~/.gradus/config.json`.

Dentro del REPL: `/reload` reconstruye herramientas y extensiones, `/command` y `/skill:name` expanden prompts guardados, y `exit` / `Ctrl-D` sale.

<div align="center">

  <img src="../../docs/cli-demo.gif" alt="Una sesión real de la CLI de Gradus en Windows Terminal: una pregunta, dos llamadas a herramientas y luego la respuesta" width="900">

  <sub>Grabado en Windows Terminal: un turno, dos llamadas a herramientas y luego la respuesta.</sub>

</div>

### 🌐 Ejecutar la interfaz web

Dos procesos: el host de Python y el bundle del navegador. Arranca el host:

```bash
uv sync --extra web
uv run gradus-serve --port 8765 --token dev
```

Imprime la dirección con el token incluido. Compilar el bundle, el proxy de desarrollo, las reglas del token, el modo mock, el selector de modelos y el cambio de tema: **[docs/web-ui.md](../../docs/web-ui.md)**.

### 🧠 Memoria persistente

Gradus usa memoria duradera mediante el paquete **[Mneme](https://github.com/xyzhhh123/Mneme)**, mantenido de forma independiente. Para desarrollo desde código, `uv sync` instala como editable el checkout hermano `../Mneme`; las instalaciones Git/paquete usan la dependencia Git declarada en los metadatos. La memoria está desactivada por defecto. Actívala en el `.env` del workspace:

```ini
GRADUS_MEMORY=true
GRADUS_MEMORY_PROACTIVE=ask
```

`gradus` y `gradus-serve` exponen `memory` / `memory_help` / `remember` / `memory_promote` / `forget` y el panel de memoria Web. `GradusScopeResolver` posee la selección de scope project/thread/benchmark; el modelo no puede elegir scope. Al cerrar una sesión, el worker Dreaming en segundo plano crea páginas note, playbook, topic y wiki. Los datos se guardan por defecto en `~/.gradus/memory/`; define `MNEME_HOME` para usar otro directorio. Ejecuta `uv run gradus-memory --help` para ver los comandos de gestión.

El clustering de scope de Dreaming prefiere vecinos por embedding; si no hay embeddings o falla la búsqueda semántica, vuelve automáticamente a coincidencia de términos en título/cuerpo y vecinos del graph Markdown.

### 🧪 Ejecutar las pruebas

```bash
uv run pytest -q
```

La suite offline completa tarda alrededor de un minuto. Otras 15 son comprobaciones en vivo que se omiten por defecto: los contratos de sandbox necesitan `GRADUS_SANDBOX_LIVE=1` y las pruebas de contenedor `GRADUS_DOCKER_LIVE=1`.

## 🔒 El sandbox

| Backend | Cuándo se usa | Límite |
| --- | --- | --- |
| 🪟 `restricted` | Windows; `auto` lo elige primero | Token restringido (SID sintético + SID de inicio de sesión + `Everyone`): las lecturas siguen tu cuenta, las escrituras solo caen en la copia y en el scratch. **Sin aislamiento de red.** Sin administrador, sin instalación extra. |
| 🪟 `appcontainer` | Windows; solo si `restricted` no está disponible | Token AppContainer, sin red, Job Object mata los procesos hijos. **Obsoleto**: sigue funcionando, sin más trabajo. |
| 🐳 `docker` | Motor Docker disponible | Contenedor con `--network none`, límites de memoria / CPU / PID. **En pruebas**: se mantiene como alternativa multiplataforma, aún sin verificar contra un motor real. |
| 🏠 `local` | Alternativa final | Ninguno; los comandos corren con los privilegios de tu usuario |

Una sesión en sandbox nunca edita tu workspace directamente. Recibe una copia privada — `git worktree` si el workspace es un repositorio git, una copia de árbol filtrada si no — y tanto las herramientas de archivo como los comandos operan sobre esa copia. Al cerrar, los archivos añadidos y modificados se escriben de vuelta, las eliminaciones se aplican, y una fusión fallida conserva la copia e imprime su ruta. Las copias que deja un proceso terminado a la fuerza se limpian en el siguiente arranque.

### 🔁 Ciclo de vida del workspace

```mermaid
flowchart LR
    W["Host workspace"] -->|create session| C["Private worktree<br/>or filtered copy"]
    C --> T["File tools + sandbox commands"]
    T --> R{"Close or stop"}
    R -->|normal close| M["Merge additions and edits<br/>apply deletions"]
    M --> W
    R -->|crash or cancel| K["Keep or clean stale copy"]
    K --> W
```

Tres límites que conviene decir sin rodeos:

- ⚠️ **`restricted` no bloquea la red.** El límite de escritura es real; el de red no. Usa `docker` cuando un comando deba estar sin conexión.
- 🔒 **La aprobación de comandos sigue activa.** La copia protege al host de daños accidentales; no hace que comandos arbitrarios sean seguros.
- 🚫 **Los procesos de servidores MCP no están en el sandbox.** Corren en el host con tus privilegios. El `cwd` por defecto de un servidor stdio apunta a la copia para que sus rutas relativas cuadren, pero los servidores HTTP y las rutas absolutas siguen llegando al host.

## 🧱 Arquitectura

```mermaid
flowchart TB
    Host["gradus/host<br/>Web · CLI · Wire"] --> Coding["gradus/coding<br/>Session · Tools · Permissions"]
    Coding --> Agent["gradus/agent<br/>Loop · Hooks · Queues"]
    Agent --> AI["gradus/ai<br/>Providers · Stream events · Transport"]
```

Las dependencias solo apuntan hacia abajo. `ai` no importa ni `agent` ni `coding`; `agent` nunca importa `coding`; `coding` nunca importa `host`.

### 🔄 Ejecución de un turno

```mermaid
sequenceDiagram
    autonumber
    participant H as Host
    participant C as Coding session
    participant A as Agent loop
    participant P as Provider
    participant T as Tool + sandbox
    H->>C: user prompt
    C->>A: messages + tools
    A->>P: stream request
    P-->>A: 12 stream events
    A-->>C: assistant deltas + run events
    A->>T: tool call
    T-->>A: result or approval
    A->>P: continue turn
    P-->>A: final answer
    A-->>C: done + new messages
    C-->>H: streamed response
```

### 📐 Principios de diseño

1. ⬇️ **Las dependencias solo apuntan hacia abajo.** Las capas superiores pueden llamar a las inferiores; las inferiores nunca ven a las superiores.
2. 📡 **Los eventos son la interfaz.** Los 12 eventos de `ai` los reenvía `agent` sin cambios, y solo añade eventos de nivel de ejecución.
3. ⚡ **Asíncrono de arriba abajo.** `Provider.stream()`, `run_loop()` y `AgentTool.execute()` son asíncronos; el bucle nunca se bloquea en I/O.
4. 🔧 **Las herramientas pertenecen a la capa superior.** `agent` define el protocolo `AgentTool`; las implementaciones de archivos, búsqueda y shell viven en `coding`.

## 🐍 API de Python

`run_loop()` recibe un proveedor y una lista de mensajes y ejecuta un turno; `Agent` mantiene el estado entre turnos y es dueño del pool de conexiones. Ambas son asíncronas y ninguna necesita la CLI, el sandbox ni un archivo de configuración.

Ejecuta un turno sin conexión — sin red ni clave de API:

```python
async for event in run_loop(provider, [UserMessage("hi")], LoopConfig(system="")):
    if isinstance(event, AgentDone):
        print(event.new_messages[-1].content[0].text)
```

Los ejemplos completos — construir el proveedor falso, hablar con un modelo real, compartir un pool de conexiones — están en **[docs/python-api.md](../../docs/python-api.md)**.

## 📖 Referencia

### 🚩 Flags de la CLI

Todos los flags, el orden de precedencia de la configuración y los comandos del REPL: **[docs/cli.md](../../docs/cli.md)**.

### 📁 Estructura

```
Gradus/
├── gradus/   # ai · agent · coding · host
├── bench/    # arnés de benchmarks
└── web/      # bundle del navegador
```

Python 3.13 · dependencias de ejecución: `httpx`, `httpx2`, `jsonschema`, `mcp` y el proyecto hermano `Mneme` para desarrollo (su paquete Git en instalaciones publicadas) · gestionadas con `uv`.

## 📚 Documentación

| Capa | README | Diseño | Plan |
| --- | --- | --- | --- |
| `ai` | [README](../../gradus/ai/README.md) | [diseño](../../gradus/ai/docs/design.md) | [plan](../../gradus/ai/ai_plan.md) |
| `agent` | [README](../../gradus/agent/README.md) | [diseño](../../gradus/agent/docs/design.md) | [plan](../../gradus/agent/agent_plan.md) |
| `coding` | [README](../../gradus/coding/README.md) | [diseño](../../gradus/coding/docs/design.md) | [plan](../../gradus/coding/coding_plan.md) |

Lecturas adicionales en `gradus/coding/docs/`: [sandbox](../../gradus/coding/docs/sandbox.md) · [diseño de contexto](../../gradus/coding/docs/context_design.md) · [multiagente](../../gradus/coding/docs/multi_agent.md) · [tareas en segundo plano](../../gradus/coding/docs/background_tasks.md) · [tareas programadas](../../gradus/coding/docs/cron_tasks.md) · [recuperación](../../gradus/coding/docs/recall.md).

## 🙏 Agradecimientos

El diseño por capas, el modelo de eventos y el contrato de herramientas de Gradus se inspiraron en estos proyectos de código abierto:

- **Pi** (`@earendil-works/pi-agent-core`): referencia para el bucle del agente, el sistema de hooks, steering / follow-up y el protocolo de herramientas.
- **OpenCode**: referencia para el diseño de la API y de las herramientas.

El presupuesto de contexto, el momento de compactar y la estrategia de recuperación se compararon con estos proyectos; la comparación punto por punto está en [`context_reference.md`](../../gradus/coding/docs/context_reference.md):

- **Codex**: presupuesto como porcentaje de la ventana bruta, compactación por resumen.
- **Hermes** (hermes-agent): la opción más conservadora — descuenta primero la reserva de salida, luego aplica un porcentaje, con un suelo de 64K y un techo del 85%.
- **DeepSeek Harness (DSH)**: 80% de la ventana bruta, compactación por resumen.
- **Reasonix** (deepseek-reasonix): 90% de la ventana bruta.

Gradus se publica bajo la [licencia MIT](../../LICENSE).
