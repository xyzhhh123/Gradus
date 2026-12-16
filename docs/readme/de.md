<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/banner-dark.svg">
  <img src="../../docs/banner-light.svg" alt="Gradus" width="440">
</picture>

[![CI](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml/badge.svg)](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776ab?style=flat-square)
![License MIT](https://img.shields.io/badge/license-MIT-3da639?style=flat-square)
![Status pre-1.0](https://img.shields.io/badge/status-pre--1.0-fb923c?style=flat-square)

**Eine geschichtete Laufzeitumgebung für Coding-Agenten.** Gradus macht aus dem Modell-Stream Sessions, die Werkzeuge benutzen, und gibt jeder Session eine private Kopie des Workspace, die beim Beenden zurückgeführt wird.

[English](en.md) · [中文](../../README.md) · [日本語](ja.md) · [한국어](ko.md) · [Español](es.md) · [Français](fr.md) · [Deutsch](de.md)

<br>

<img src="../../docs/web-ui.gif" alt="Die Gradus-Weboberfläche: eine Session streamt eine Antwort und ruft ein bash-Werkzeug auf" width="820">

<sub>Ein Turn: gestreamte Antwort → <code>bash</code>-Aufruf → sein Ergebnis.</sub>

</div>

Benötigt Python 3.13 und ein Modell (drei Zeilen in `.env`). Alle Schritte unter [Schnellstart](#-schnellstart).

```bash
git clone https://github.com/xyzhhh123/Mneme.git
git clone https://github.com/xyzhhh123/Gradus.git
cd Gradus && uv sync
uv run gradus
```

## 🎯 Warum Gradus

Drei Aussagen, die es vom üblichen Agent-Harness unterscheiden.

1. 🧠 **Das Transkript gehört der Session, nicht dem Anbieter.** Der Verlauf liegt in einer anbieterneutralen Darstellung und wird pro Anfrage übersetzt, sodass eine Session mitten im Gespräch zwischen Endpunkten im Anthropic-, OpenAI- und Gemini-Stil wechseln kann. Anbieterspezifische Felder — etwa die `signature` eines Reasoning-Blocks — überstehen den Wechsel nicht, alles andere schon.
2. 📦 **Der Agent bearbeitet deinen Workspace nie direkt.** Jede Session arbeitet auf einer Kopie — ein `git worktree`, wenn der Workspace ein Repository ist, sonst ein gefilterter Baum — und Änderungen werden erst beim Schließen zusammengeführt. Ein abgeschossener Prozess kostet dich nichts.
3. 🧰 **Das ist eine Laufzeitumgebung, keine Anwendung.** Vier Pakete, Importe nur in eine Richtung. `ai` weiß nichts von den Schichten darüber, du kannst also nur die Protokollschicht mitnehmen; `agent` liefert eine Schleife und eine Fassade, ohne angehängte CLI.

## ✨ Funktionen

- 🔌 **Vier Modellprotokolle, eine interne Form** — Anthropic Messages, OpenAI Chat Completions, OpenAI Responses und Gemini werden auf ein Nachrichtenmodell plus 12 Streaming-Events reduziert. Gemini folgt dem dokumentierten Format und ist weiterhin **im Test** (kein echter Endpunkt verifiziert).
- 🔁 **Eine Werkzeugschleife mit echter Kontrolle** — eine asynchrone Schleife, 9 Hooks, 9 Ereignisse auf Ausführungsebene, parallele Werkzeuge, `steer` / `follow_up`, Abbruch und Wiederholungen.
- 🛡️ **Ausführung in der Sandbox** — `restricted` unter Windows ohne Adminrechte, dazu `appcontainer` (veraltet), `docker` und `local`. Siehe [Die Sandbox](#-die-sandbox).
- 👥 **Mehr als ein Agent** — Multi-Agent-Teams, Hintergrundaufgaben, geplante Aufgaben und Transkript-Recall kommen als Werkzeuge in der Schicht `coding` mit.
- 🧩 **MCP und Erweiterungen** — projektbezogene MCP-Server mit ausdrücklichem Vertrauen und OAuth, dazu Python-Werkzeuge, Slash-Befehle und `SKILL.md`-Skills aus `.gradus/`.
- 🐍 **Codemode** — das Modell schreibt Python, das `tools.*` aufruft; nur `text()` / `return` landen im Kontext.
- 💾 **Sessions und Kontext** — JSONL-Verlauf, Fortsetzen, Token-Budget, automatische Kompaktierung, Modellwechsel mitten in der Session.

## 📊 SWE-bench Verified (Teilmenge von 22 Aufgaben)

Gradus hat diese 22 Aufgaben mit DeepSeek V4.1 Flash auf Modal ausgeführt.

- **19/22 (86,36 %)** — Ergebnis des offiziellen Auswertungstools
- **22/22 (100 %)** — Nach [Berücksichtigung von Umgebungsfehlern](../../bench/grade.py)

Bei den drei übrigen `requests`-Aufgaben bestanden alle 18 Tests für die geforderten Änderungen. Vier Regressionstests scheiterten an der TLS-Zertifikatsprüfung. Dieselben Tests schlugen auch mit den Referenzpatches fehl.

<details>
<summary>Verteilung der 22 Aufgaben auf 11 Repositorys</summary>

| Repository | Aufgaben | PR # | Laut offizieller Auswertung gelöst |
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

[Vollständige Aufgabenliste](../../bench/tasks-all-unique.jsonl)

</details>

## 🚀 Schnellstart

### 💻 Die CLI starten

```bash
uv sync
```

Oder installiere sie als Werkzeug, wenn du keinen Repo-Checkout behalten willst:

```bash
uv tool install --no-sources git+https://github.com/xyzhhh123/Gradus
```

Die Beispiele unten laufen dann als `gradus` statt `uv run gradus`.

Schreibe einen Verbindungsblock in `<workspace>/.env`:

```ini
GRADUS_SERVICE=kimi-compat
GRADUS_MODEL=kimi-k2.7-code
GRADUS_API_KEY=sk-...
```

```bash
uv run gradus                      # workspace = aktuelles Verzeichnis
uv run gradus --workspace ../app   # oder woandershin zeigen lassen
uv run gradus --sandbox docker     # auto -> restricted -> appcontainer -> docker -> local
```

Ein Schlüssel allein identifiziert keinen Anbieter, deshalb werden Dienst, Modell und Schlüssel zusammen konfiguriert. CLI-Flags überschreiben `.env`, das wiederum `~/.gradus/config.json` überschreibt.

Im REPL: `/reload` baut Werkzeuge und Erweiterungen neu, `/command` und `/skill:name` entfalten gespeicherte Prompts, `exit` / `Ctrl-D` beendet.

<div align="center">

  <img src="../../docs/cli-demo.gif" alt="Eine echte Gradus-CLI-Session im Windows Terminal: eine Frage, zwei Werkzeugaufrufe, dann die Antwort" width="900">

  <sub>Aufgenommen im Windows Terminal: ein Turn, zwei Werkzeugaufrufe, dann die Antwort.</sub>

</div>

### 🌐 Die Weboberfläche starten

Zwei Prozesse: der Python-Host und das Browser-Bundle. Zuerst den Host starten:

```bash
uv sync --extra web
uv run gradus-serve --port 8765 --token dev
```

Er gibt die Adresse inklusive Token aus. Bundle bauen, Dev-Proxy, Token-Regeln, Mock-Modus, Modellwähler und Themenwechsel: **[docs/web-ui.md](../../docs/web-ui.md)**.

### 🧠 Dauerhaftes Gedächtnis

Gradus nutzt dauerhaftes Gedächtnis über das separat gepflegte Paket **[Mneme](https://github.com/xyzhhh123/Mneme)**. Für die Quellentwicklung installiert `uv sync` den benachbarten Checkout `../Mneme` als editable Paket; Git-/Paketinstallationen nutzen die in den Projektmetadaten deklarierte Mneme-Git-Abhängigkeit. Das Gedächtnis ist standardmäßig deaktiviert. Aktiviere es in der `.env` des Workspace:

```ini
GRADUS_MEMORY=true
GRADUS_MEMORY_PROACTIVE=ask
```

`gradus` und `gradus-serve` stellen `memory` / `memory_help` / `remember` / `memory_promote` / `forget` und das Web-Gedächtnispaneel bereit. `GradusScopeResolver` besitzt die project/thread/benchmark-Scope-Auswahl; das Modell darf den Scope nicht wählen. Nach dem Schließen einer Session erzeugt der Dreaming-Worker im Hintergrund note-, playbook-, topic- und wiki-Seiten. Daten liegen standardmäßig unter `~/.gradus/memory/`; mit `MNEME_HOME` lässt sich ein anderes Verzeichnis wählen. Verwalte sie mit `uv run gradus-memory --help`.

Dreaming-Scope-Clustering bevorzugt Embedding-Vektor-Nachbarn; ohne konfigurierte Embeddings oder bei fehlgeschlagener semantischer Suche fällt es auf Wortüberschneidungen in Titel/Text und Markdown-Graph-Nachbarn zurück.

### 🧪 Die Tests ausführen

```bash
uv run pytest -q
```

Die vollständige Offline-Suite braucht etwa eine Minute. Weitere 15 sind Live-Prüfungen, die standardmäßig übersprungen werden: Sandbox-Verträge brauchen `GRADUS_SANDBOX_LIVE=1`, Container-Tests `GRADUS_DOCKER_LIVE=1`.

## 🔒 Die Sandbox

| Backend | Wann es genutzt wird | Grenze |
| --- | --- | --- |
| 🪟 `restricted` | Windows; `auto` wählt es zuerst | Eingeschränktes Token (synthetische SID + Anmelde-SID + `Everyone`): Lesen folgt deinem Konto, Schreiben landet nur in der Kopie und im Scratch. **Keine Netzwerkisolation.** Kein Admin, keine Zusatzinstallation. |
| 🪟 `appcontainer` | Windows; nur wenn `restricted` nicht verfügbar ist | AppContainer-Token, kein Netzwerk, ein Job Object beendet Kindprozesse. **Veraltet**: bleibt funktionsfähig, keine weitere Arbeit. |
| 🐳 `docker` | Docker-Engine vorhanden | Container mit `--network none`, Speicher- / CPU- / PID-Limits. **Im Test**: als plattformübergreifender Rückfall behalten, noch nicht gegen eine echte Engine geprüft. |
| 🏠 `local` | Rückfall | Keine; Befehle laufen mit deinen Benutzerrechten |

Eine Sandbox-Session bearbeitet deinen Workspace nie direkt. Sie bekommt eine private Kopie — `git worktree`, wenn der Workspace ein Git-Repository ist, sonst eine gefilterte Baumkopie — und sowohl Dateiwerkzeuge als auch Befehle arbeiten auf dieser Kopie. Beim Schließen werden hinzugefügte und geänderte Dateien zurückgeschrieben, Löschungen angewendet, und eine fehlgeschlagene Zusammenführung behält die Kopie und gibt ihren Pfad aus. Kopien, die ein abgeschossener Prozess hinterlässt, werden beim nächsten Start entfernt.

### 🔁 Workspace-Lebenszyklus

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

Drei Grenzen, die man klar benennen sollte:

- ⚠️ **`restricted` blockiert das Netzwerk nicht.** Die Schreibgrenze ist echt, die Netzgrenze nicht. Nimm `docker`, wenn ein Befehl offline laufen muss.
- 🔒 **Die Befehlsfreigabe bleibt aktiv.** Die Kopie schützt den Host vor versehentlichem Schaden; sie macht beliebige Befehle nicht sicher.
- 🚫 **MCP-Serverprozesse liegen nicht in der Sandbox.** Sie laufen mit deinen Rechten auf dem Host. Das Standard-`cwd` eines stdio-Servers zeigt auf die Kopie, damit relative Pfade passen, aber HTTP-Server und absolute Pfade erreichen weiterhin den Host.

## 🧱 Architektur

```mermaid
flowchart TB
    Host["gradus/host<br/>Web · CLI · Wire"] --> Coding["gradus/coding<br/>Session · Tools · Permissions"]
    Coding --> Agent["gradus/agent<br/>Loop · Hooks · Queues"]
    Agent --> AI["gradus/ai<br/>Providers · Stream events · Transport"]
```

Abhängigkeiten zeigen nur nach unten. `ai` importiert weder `agent` noch `coding`; `agent` importiert nie `coding`; `coding` importiert nie `host`.

### 🔄 Ausführung eines Turns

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

### 📐 Entwurfsprinzipien

1. ⬇️ **Abhängigkeiten zeigen nur nach unten.** Höhere Schichten dürfen niedrigere aufrufen; niedrigere sehen höhere nie.
2. 📡 **Ereignisse sind die Schnittstelle.** Die 12 `ai`-Events werden von `agent` unverändert weitergereicht, das nur Ereignisse auf Ausführungsebene ergänzt.
3. ⚡ **Durchgehend asynchron.** `Provider.stream()`, `run_loop()` und `AgentTool.execute()` sind asynchron; die Schleife blockiert nie auf I/O.
4. 🔧 **Werkzeuge gehören zur oberen Schicht.** `agent` definiert das `AgentTool`-Protokoll; Datei-, Such- und Shell-Implementierungen leben in `coding`.

## 🐍 Python-API

`run_loop()` bekommt einen Provider und eine Nachrichtenliste und führt einen Turn aus; `Agent` hält den Zustand über Turns hinweg und besitzt den Verbindungspool. Beide sind asynchron und brauchen weder CLI noch Sandbox noch Konfigurationsdatei.

Einen Turn offline ausführen — ohne Netzwerk, ohne API-Schlüssel:

```python
async for event in run_loop(provider, [UserMessage("hi")], LoopConfig(system="")):
    if isinstance(event, AgentDone):
        print(event.new_messages[-1].content[0].text)
```

Vollständige Beispiele — Fake-Provider aufbauen, mit einem echten Modell sprechen, einen Verbindungspool teilen — stehen in **[docs/python-api.md](../../docs/python-api.md)**.

## 📖 Referenz

### 🚩 CLI-Flags

Alle Flags, die Reihenfolge der Konfigurationspriorität und die REPL-Befehle: **[docs/cli.md](../../docs/cli.md)**.

### 📁 Aufbau

```
Gradus/
├── gradus/   # ai · agent · coding · host
├── bench/    # Benchmark-Harness
└── web/      # Browser-Bundle
```

Python 3.13 · Laufzeitabhängigkeiten: `httpx`, `httpx2`, `jsonschema`, `mcp` und das benachbarte `Mneme`-Entwicklungsprojekt (für veröffentlichte Installationen dessen Git-Paket) · verwaltet mit `uv`.

## 📚 Dokumentation

| Schicht | README | Design | Plan |
| --- | --- | --- | --- |
| `ai` | [README](../../gradus/ai/README.md) | [Design](../../gradus/ai/docs/design.md) | [Plan](../../gradus/ai/ai_plan.md) |
| `agent` | [README](../../gradus/agent/README.md) | [Design](../../gradus/agent/docs/design.md) | [Plan](../../gradus/agent/agent_plan.md) |
| `coding` | [README](../../gradus/coding/README.md) | [Design](../../gradus/coding/docs/design.md) | [Plan](../../gradus/coding/coding_plan.md) |

Weiterführendes in `gradus/coding/docs/`: [Sandbox](../../gradus/coding/docs/sandbox.md) · [Kontext-Design](../../gradus/coding/docs/context_design.md) · [Multi-Agent](../../gradus/coding/docs/multi_agent.md) · [Hintergrundaufgaben](../../gradus/coding/docs/background_tasks.md) · [Geplante Aufgaben](../../gradus/coding/docs/cron_tasks.md) · [Recall](../../gradus/coding/docs/recall.md).

## 🙏 Danksagung

Schichtung, Ereignismodell und Werkzeugvertrag von Gradus sind von diesen Open-Source-Projekten inspiriert:

- **Pi** (`@earendil-works/pi-agent-core`): Referenz für die Agent-Schleife, das Hook-System, Steering / Follow-up und das Werkzeugprotokoll.
- **OpenCode**: Referenz für API- und Werkzeugdesign.

Kontextbudget, Zeitpunkt der Kompaktierung und Recall-Strategie wurden mit diesen Projekten verglichen; der Vergleich Punkt für Punkt steht in [`context_reference.md`](../../gradus/coding/docs/context_reference.md):

- **Codex**: Budget als Prozentsatz des rohen Fensters, Zusammenfassungs-Kompaktierung.
- **Hermes** (hermes-agent): die konservativste Variante — erst die Ausgabereserve abziehen, dann einen Anteil anwenden, mit 64K-Untergrenze und 85%-Obergrenze.
- **DeepSeek Harness (DSH)**: 80 % des rohen Fensters, Zusammenfassungs-Kompaktierung.
- **Reasonix** (deepseek-reasonix): 90 % des rohen Fensters.

Gradus steht unter der [MIT-Lizenz](../../LICENSE).
