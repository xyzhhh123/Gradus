<div align="center">

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="../../docs/banner-dark.svg">
  <img src="../../docs/banner-light.svg" alt="Gradus" width="440">
</picture>

[![CI](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml/badge.svg)](https://github.com/xyzhhh123/Gradus/actions/workflows/ci.yml)
![Python 3.13+](https://img.shields.io/badge/python-3.13%2B-3776ab?style=flat-square)
![License MIT](https://img.shields.io/badge/license-MIT-3da639?style=flat-square)
![Status pre-1.0](https://img.shields.io/badge/status-pre--1.0-fb923c?style=flat-square)

**계층화된 코딩 에이전트 런타임.** Gradus는 모델의 스트림을 도구를 쓰는 세션으로 바꾸고, 세션마다 워크스페이스의 사설 복사본을 주며, 세션이 끝나면 호스트로 다시 병합합니다.

[English](en.md) · [中文](../../README.md) · [日本語](ja.md) · [한국어](ko.md) · [Español](es.md) · [Français](fr.md) · [Deutsch](de.md)

<br>

<img src="../../docs/web-ui.gif" alt="Gradus 웹 UI: 응답을 스트리밍하고 bash 도구를 호출하는 모습" width="820">

<sub>한 턴: 스트리밍 응답 → <code>bash</code> 도구 호출 → 그 결과.</sub>

</div>

Python 3.13과 모델이 필요합니다 — `.env`에 세 줄. 자세한 절차는 [빠른 시작](#-빠른-시작)에 있습니다.

```bash
git clone https://github.com/xyzhhh123/Mneme.git
git clone https://github.com/xyzhhh123/Gradus.git
cd Gradus && uv sync
uv run gradus
```

## 🎯 Gradus란

흔한 에이전트 하네스와 다른 세 가지 주장이 있습니다.

1. 🧠 **트랜스크립트는 세션이 소유하고, 제공자는 소유하지 않습니다.** 히스토리는 제공자 중립적인 표현으로 저장되고 요청마다 번역되므로, 하나의 세션이 대화 도중에 Anthropic·OpenAI·Gemini 형식 엔드포인트 사이를 이동할 수 있습니다. thinking 블록의 `signature` 같은 벤더 전용 필드는 넘어오지 않지만, 나머지는 모두 넘어옵니다.
2. 📦 **에이전트는 워크스페이스를 직접 편집하지 않습니다.** 모든 세션은 복사본 위에서 동작하고(워크스페이스가 저장소면 `git worktree`, 아니면 필터링된 트리 복사본), 변경은 종료할 때만 병합됩니다. 프로세스가 강제 종료되어도 잃을 것이 없습니다.
3. 🧰 **이것은 런타임이지 앱이 아닙니다.** 네 개의 패키지, import는 단방향. `ai`는 상위 계층을 전혀 모르므로 프로토콜 계층만 떼어 쓸 수 있습니다. `agent`는 루프와 파사드를 주고, CLI는 딸려오지 않습니다.

## ✨ 특징

- 🔌 **네 가지 모델 프로토콜, 하나의 내부 표현** — Anthropic Messages, OpenAI Chat Completions, OpenAI Responses, Gemini를 하나의 메시지 모델과 12개의 스트리밍 이벤트로 환원합니다. Gemini는 공식 포맷에 맞춰 구현했지만 여전히 **테스트 중**입니다(실제 엔드포인트로 검증되지 않음).
- 🔁 **제어 가능한 도구 루프** — 단일 비동기 루프, 9개의 훅, 9개의 실행 수준 이벤트, 병렬 도구 실행, `steer` / `follow_up`, 취소, 재시도.
- 🛡️ **샌드박스 실행** — Windows에서 관리자 권한 없이 쓰는 `restricted`, 그리고 `appcontainer`(폐기됨), `docker`, `local`. [샌드박스](#-샌드박스)를 참고하세요.
- 👥 **에이전트가 하나가 아닙니다** — 멀티 에이전트 팀, 백그라운드 작업, 예약 작업, 트랜스크립트 recall이 `coding` 계층의 도구로 함께 들어 있습니다.
- 🧩 **MCP와 확장** — 프로젝트 단위 MCP 서버(명시적 신뢰 + OAuth), 그리고 `.gradus/`에서 읽어 오는 Python 도구, 슬래시 명령, `SKILL.md` 스킬.
- 🐍 **Codemode** — 모델이 `tools.*`를 호출하는 Python을 쓰고, `text()` / `return`의 결과만 컨텍스트에 들어갑니다.
- 💾 **세션과 컨텍스트** — JSONL 히스토리, 재개, 토큰 예산, 자동 압축, 세션 중 모델 전환.

## 📊 SWE-bench Verified (22문제 부분집합)

Gradus는 Modal에서 DeepSeek V4.1 Flash로 22문제를 실행했습니다.

- **19/22 (86.36%)** — 공식 평가 도구의 원점수
- **22/22 (100%)** — [프로젝트 채점 기준](../../bench/grade.py)에 따라 환경 오류를 제외한 결과

나머지 `requests` 3문제에서 수정 대상 테스트 18개가 모두 통과했습니다. TLS 인증서 검증 오류로 실패한 회귀 테스트 4개는 공식 참조 패치를 적용해도 실패했습니다.

<details>
<summary>문제 분포 (저장소 11개, 총 22문제)</summary>

| 저장소 | 문제 수 | PR # | 공식 평가 통과 수 |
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

[전체 문제 목록](../../bench/tasks-all-unique.jsonl)

</details>

## 🚀 빠른 시작

### 💻 CLI 실행

```bash
uv sync
```

저장소를 남기고 싶지 않다면 도구로 설치할 수 있습니다:

```bash
uv tool install --no-sources git+https://github.com/xyzhhh123/Gradus
```

아래 예시는 `uv run gradus` 대신 `gradus`로 실행하면 됩니다.

`<workspace>/.env`에 연결 설정을 한 덩어리로 적습니다:

```ini
GRADUS_SERVICE=kimi-compat
GRADUS_MODEL=kimi-k2.7-code
GRADUS_API_KEY=sk-...
```

```bash
uv run gradus                      # workspace = 현재 디렉터리
uv run gradus --workspace ../app   # 다른 위치를 지정할 수도 있습니다
uv run gradus --sandbox docker     # auto -> restricted -> appcontainer -> docker -> local
```

키만으로는 제공자를 식별할 수 없으므로 service, model, key를 함께 설정합니다. 우선순위는 CLI 플래그, 그다음 `.env`, 그다음 `~/.gradus/config.json`입니다.

REPL 안에서 `/reload`는 도구와 확장을 다시 만들고, `/command`와 `/skill:name`은 저장된 프롬프트를 펼치며, `exit` 또는 `Ctrl-D`로 빠져나옵니다.

<div align="center">

  <img src="../../docs/cli-demo.gif" alt="Gradus CLI 세션: 질문, 두 번의 도구 호출, 그다음 답변" width="900">

  <sub>Windows Terminal에서 실제 녹화: 한 턴, 도구 호출 두 번, 그다음 답변.</sub>

</div>

### 🌐 웹 UI 실행

프로세스는 두 개: Python 호스트와 브라우저 번들. 호스트를 먼저 띄웁니다:

```bash
uv sync --extra web
uv run gradus-serve --port 8765 --token dev
```

토큰이 포함된 주소를 출력합니다. 번들 빌드, 개발 프록시, 토큰 규칙, mock 모드, 모델 선택기와 테마 전환은 **[docs/web-ui.md](../../docs/web-ui.md)**를 참고하세요.

### 🧠 영구 메모리

Gradus는 독립적으로 유지되는 **[Mneme](https://github.com/xyzhhh123/Mneme)** 패키지로 장기 메모리를 사용합니다. 소스 개발에서는 `uv sync`가 인접한 `../Mneme`을 editable로 설치하고, Git/패키지 설치에서는 프로젝트 메타데이터의 Mneme Git 의존성을 사용합니다. 메모리는 기본적으로 꺼져 있습니다. workspace의 `.env`에서 활성화하세요:

```ini
GRADUS_MEMORY=true
GRADUS_MEMORY_PROACTIVE=ask
```

`gradus`와 `gradus-serve`에 `memory` / `memory_help` / `remember` / `memory_promote` / `forget` 도구와 Web 메모리 패널이 추가됩니다. `GradusScopeResolver`가 project/thread/benchmark scope를 선택하며 모델은 scope를 선택할 수 없습니다. 세션이 닫히면 백그라운드 Dreaming worker가 note, playbook, topic, wiki를 생성합니다. 데이터는 기본적으로 `~/.gradus/memory/`에 저장되며 `MNEME_HOME`으로 변경할 수 있습니다. 관리 명령은 `uv run gradus-memory --help`를 참고하세요.

Dreaming scope 클러스터링은 embedding 벡터 이웃을 우선 사용하며, embedding이 없거나 시맨틱 검색이 실패하면 제목/본문 단어 일치와 Markdown graph 이웃으로 자동 폴백합니다.

### 🧪 테스트 실행

```bash
uv run pytest -q
```

오프라인 전체 스위트는 약 1분에 완료됩니다. 별도로 15개의 실기 검사가 기본적으로 건너뛰어집니다. 샌드박스 계약은 `GRADUS_SANDBOX_LIVE=1`, 컨테이너 테스트는 `GRADUS_DOCKER_LIVE=1`이 필요합니다.

## 🔒 샌드박스

| 백엔드 | 사용 시점 | 경계 |
| --- | --- | --- |
| 🪟 `restricted` | Windows. `auto`가 가장 먼저 고름 | 제한 토큰(합성 SID + 로그온 SID + `Everyone`). 읽기는 계정을 따르고, 쓰기는 복사본과 스크래치에만 떨어집니다. **네트워크 격리는 없습니다.** 관리자 권한 불필요, 추가 설치 불필요. |
| 🪟 `appcontainer` | Windows. `restricted`를 쓸 수 없을 때만 | AppContainer 토큰, 네트워크 없음, Job Object가 자식 프로세스를 종료합니다. **폐기됨**: 동작은 유지하지만 더 이상 작업하지 않습니다. |
| 🐳 `docker` | Docker 엔진이 있을 때 | `--network none`, 메모리 / CPU / PID 제한이 걸린 컨테이너. **테스트 중**: 크로스 플랫폼 폴백으로 유지하지만 실제 엔진으로 검증되지 않았습니다. |
| 🏠 `local` | 폴백 | 없음. 명령이 사용자 권한으로 실행됩니다 |

샌드박스 세션은 워크스페이스를 직접 편집하지 않습니다. 사설 복사본을 받고(워크스페이스가 git 저장소면 `git worktree`, 아니면 필터링된 트리 복사본), 파일 도구와 명령이 모두 그 복사본 위에서 동작합니다. 종료할 때 추가·수정된 파일은 되쓰고 삭제는 적용되며, 병합에 실패하면 복사본을 보존하고 그 경로를 출력합니다. 강제 종료된 프로세스가 남긴 복사본은 다음 시작 시 정리됩니다.

### 🔁 세션 Workspace 라이프사이클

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

솔직히 적어 둘 경계가 세 가지 있습니다:

- ⚠️ **`restricted`는 네트워크를 막지 않습니다.** 쓰기 경계는 진짜지만 네트워크는 그렇지 않습니다. 명령이 반드시 오프라인이어야 한다면 `docker`를 쓰세요.
- 🔒 **명령 승인은 그대로 켜져 있습니다.** 복사본은 호스트를 실수로부터 지킬 뿐, 임의의 명령을 안전하게 만들지는 않습니다.
- 🚫 **MCP 서버 프로세스는 샌드박스 안에 없습니다.** 그것들은 사용자 권한으로 호스트에서 돕니다. stdio 서버의 기본 `cwd`는 상대 경로가 맞도록 복사본을 가리키지만, HTTP 서버와 절대 경로는 여전히 호스트에 닿습니다.

## 🧱 아키텍처

```mermaid
flowchart TB
    Host["gradus/host<br/>Web · CLI · Wire"] --> Coding["gradus/coding<br/>Session · Tools · Permissions"]
    Coding --> Agent["gradus/agent<br/>Loop · Hooks · Queues"]
    Agent --> AI["gradus/ai<br/>Providers · Stream events · Transport"]
```

의존성은 아래로만 향합니다. `ai`는 `agent`도 `coding`도 import하지 않고, `agent`는 `coding`을 import하지 않으며, `coding`은 `host`를 import하지 않습니다.

### 🔄 한 턴 실행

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

### 📐 설계 원칙

1. ⬇️ **의존성은 아래로만.** 상위 계층은 하위 계층을 부를 수 있지만, 하위 계층은 상위 계층을 결코 보지 않습니다.
2. 📡 **이벤트가 인터페이스.** 12개의 `ai` 이벤트는 `agent`가 그대로 전달하며, `agent`가 더하는 것은 실행 수준 이벤트뿐입니다.
3. ⚡ **전 구간 비동기.** `Provider.stream()`, `run_loop()`, `AgentTool.execute()`는 모두 async이고, 루프는 I/O에서 블로킹되지 않습니다.
4. 🔧 **도구는 상위 계층에 속합니다.** `agent`가 `AgentTool` 프로토콜을 정의하고, 파일·검색·셸 구현은 `coding`에 있습니다.

## 🐍 Python API

`run_loop()`는 provider와 메시지 목록을 받아 한 턴을 실행합니다. `Agent`는 같은 루프 위에서 턴 사이의 상태와 연결 풀을 유지합니다. 둘 다 async이며 CLI도 샌드박스도 설정 파일도 필요 없습니다.

네트워크도 API 키도 없이 한 턴 실행:

```python
async for event in run_loop(provider, [UserMessage("hi")], LoopConfig(system="")):
    if isinstance(event, AgentDone):
        print(event.new_messages[-1].content[0].text)
```

전체 예제 — fake provider 구성, 실제 모델 연결, 연결 풀 공유 — 는 **[docs/python-api.md](../../docs/python-api.md)**에 있습니다.

## 📖 레퍼런스

### 🚩 CLI 플래그

모든 플래그, 설정 우선순위, REPL 명령: **[docs/cli.md](../../docs/cli.md)**.

### 📁 디렉터리 구조

```
Gradus/
├── gradus/   # ai · agent · coding · host
├── bench/    # 벤치마크 하네스
└── web/      # 브라우저 번들
```

Python 3.13 · 런타임 의존성: `httpx`, `httpx2`, `jsonschema`, `mcp`, 인접한 `Mneme` 개발 프로젝트(공개 설치에서는 Git 패키지) · `uv`로 관리.

## 📚 문서

| 계층 | README | 설계 | 계획 |
| --- | --- | --- | --- |
| `ai` | [README](../../gradus/ai/README.md) | [설계](../../gradus/ai/docs/design.md) | [계획](../../gradus/ai/ai_plan.md) |
| `agent` | [README](../../gradus/agent/README.md) | [설계](../../gradus/agent/docs/design.md) | [계획](../../gradus/agent/agent_plan.md) |
| `coding` | [README](../../gradus/coding/README.md) | [설계](../../gradus/coding/docs/design.md) | [계획](../../gradus/coding/coding_plan.md) |

`gradus/coding/docs/`의 관련 자료: [샌드박스](../../gradus/coding/docs/sandbox.md) · [컨텍스트 설계](../../gradus/coding/docs/context_design.md) · [멀티 에이전트](../../gradus/coding/docs/multi_agent.md) · [백그라운드 작업](../../gradus/coding/docs/background_tasks.md) · [예약 작업](../../gradus/coding/docs/cron_tasks.md) · [recall](../../gradus/coding/docs/recall.md).

## 🙏 감사의 말

Gradus의 계층 구조, 이벤트 모델, 도구 계약은 다음 오픈소스 프로젝트를 참고했습니다:

- **Pi** (`@earendil-works/pi-agent-core`): 에이전트 루프, 훅 시스템, steering / follow-up, 도구 프로토콜의 참조.
- **OpenCode**: API와 도구 설계의 참조.

컨텍스트 예산, 압축 시점, recall 전략은 아래 프로젝트들과 비교했습니다. 항목별 비교는 [`context_reference.md`](../../gradus/coding/docs/context_reference.md)에 있습니다:

- **Codex**: 원시 윈도우 대비 비율로 예산을 잡고, 요약으로 압축.
- **Hermes** (hermes-agent): 가장 보수적인 방식 — 출력 예약분을 먼저 빼고 비율을 적용하며, 64K 하한과 85% 상한을 둡니다.
- **DeepSeek Harness (DSH)**: 원시 윈도우의 80%, 요약 기반 압축.
- **Reasonix** (deepseek-reasonix): 원시 윈도우의 90%.

Gradus는 [MIT 라이선스](../../LICENSE)로 배포됩니다.
