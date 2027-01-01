# Design: devloops V2.5 — `pm-loop`, Project Auditor, and Async Coupled Loops

status: draft (interview-finalized)
source: `draft.md`

---

## 1. Goal & Problem Statement

기존 devloops V2(`worker-loop`, `gatekeeper-loop`, `orchestrator-loop` v1)는 고정 주기 polling과 단일 프로젝트 수동 이슈 승인 구조에 의존하며 다음 두 가지 한계를 갖는다.

1. **Polling 기반 루프의 토큰/지연 트레이드오프**
   - 주기를 길게 잡으면 PR 생성·수정·verdict 게시 등 상태 변화에 즉각 대응하지 못해 리드타임이 길어진다.
   - 주기를 짧게 잡으면 변경 사항이 없는 틱에서도 에이전트가 반복 기동되어 불필요한 토큰을 소모한다.
2. **다수 프로젝트의 자율 운영 및 품질 거버넌스 부재**
   - 현재는 사람이 직접 이슈를 작성하고 `approved`를 붙여야 백로그가 유지된다.
   - `worker-loop` / `gatekeeper-loop` 외에 마일스톤·스펙·CI/CD·보안 관점에서 백로그를 설계하고 유지할 **프로젝트 책임자(`pm-loop`)**와, 에이전트 팀의 오판·성실 원칙 위반(cheating)을 감시하는 **감사자(Project Auditor)** 역할이 필요하다.

V2.5는 기존 V2의 핵심 원칙(**"상태 DB 없음, Forge가 SSOT, 0-token shell-first"**)을 유지하면서 다음 세 축을 도입한다.

- **`pm-loop` 스킬**: SSOT(`spec.md`, `milestone.md`) 기반 이슈 드래프팅, CI/CD·보안 진단, 적대적 이슈 검증(`PM ↔ Gatekeeper ↔ Worker`) 참여.
- **`orchestrator-loop` V2.5 고도화**: `pm` 리소스 할당, 역할별 LLM 모델 티어링, 우선순위·긴급도 기반 백로그 점수화, **Project Auditor**(0-token 휴리스틱 + 유휴 시 심층 감사 및 자동 일시정지/재개).
- **Async Coupled Loops**: 프로젝트 로컬 이벤트 로그(`.git/devloops/events.jsonl`)와 단독/중앙 겸용 경량 Watcher(`devloops-watch`)를 통해 선택적·프로젝트별 이벤트 구독 및 harness `wake callback` 실행(기존 cron loop은 느린 fallback으로 전환).

---

## 2. Finalized Decisions

| 항목 | 확정 결정 | 근거 |
| --- | --- | --- |
| Async 구동 아키텍처 | **표준 로컬 이벤트 로그(`.git/devloops/events.jsonl`) + 공용 경량 `devloops-watch` 엔진** (단독 프로젝트 모드 & Orchestrator 중앙 모드 겸용, cron은 느린 fallback) | `worker`/`pm`/`gatekeeper` 모두 event-driven으로 즉시 깨우되, Orchestrator가 프로젝트별·이벤트별 선택 구독과 글로벌 스레드 예산을 통합 제어 가능 |
| Draft 이슈 승인 라이프사이클 | **`mode: high`는 사람이 최종 `approved`**, **`mode: low`는 `validated`(Gatekeeper) + `accepted`(Worker) 충족 시 PM이 자동 `approved`** | 자율성(`low`)과 인간 통제(`high`)의 기존 모드 철학을 일관되게 유지하면서, 3자 적대적 검증으로 저품질 이슈 유입 차단 |
| 이슈 본문 무결성 & 핑퐁 방지 | **이슈 본문 해시 기반 마커(`<!-- devloops:issue-review ... -->`) + 최대 라운드(기본 `3`회) 초과 시 `blocked:human`** | `validated`/`accepted` 이후 PM의 무단 본문 수정을 무효화하고, PM-Worker/Gatekeeper 간 무한 질의응답 루프 차단 |
| `pm-loop` 리포지토리 변경 권한 | **코드·CI 워크플로우 직접 수정 금지 (이슈 발행만 수행)**; 단, `milestone.md` 등 진행률 문서 업데이트만 예외적으로 PR 또는 직접 커밋 허용 | 코드/CI 변경은 반드시 `worker` 구현 + `gatekeeper` 리뷰 파이프라인을 통과하도록 역할 분리 보장 |
| Project Auditor 트리거 및 제재 | **매 tick 0-token 휴리스틱(테스트 삭제·CI 약화·루브릭 변조 등) + 유휴 시 심층 감사**; 적발 시 **`blocked:human` Audit 이슈 생성 + 프로젝트 자동 일시정지** | 평상시 토큰 소모 없이 치팅을 조기 탐지하고, 유휴 자원을 활용해 최근 PR 오판을 심층 점검 |
| Audit 일시정지 해제(Resume) | **사람이 Audit blocker 이슈를 닫거나 `blocked:human` 라벨을 제거하면 다음 tick/이벤트에 자동 재개** | 기존 `blocked:human` 탈출구 UX와 완전히 동일한 단일 제어면 유지 |
| 진행률 수집, 스코어링, 모델 티어링 | **평소 tick은 0-token shell/forge 스캔으로 우선순위·긴급도·백로그 점수화**; PM은 백로그 고갈·마일스톤 완료·질의응답 이벤트 시에만 기동; **`orchestrator.json`에 역할별 모델 티어(`pm`/`gatekeeper`=고성능, `worker`=표준) 명시** | 매 tick PM을 호출하는 토큰 낭비를 없애고, 판단 집약 역할에 고성능 모델을 명시적으로 배정 |
| 설정 파일 SSOT 네이밍 | **`orchestrator.json` (`version: 2`)으로 통일** (`orch.json`, `orchestrator.yml` 폐기) | 기존 `skills/orchestrator-loop` v1과의 하위 호환성 및 `jq` 기반 처리 일관성 확보 |
| 기존 프로젝트 누락 SSOT 처리 | **비표준 경로 매핑(`ssot`) 우선 → 누락 시 A(`project-interview` 연동, 기본) / B(`pm: false` 점진 편입) / C(역공학 초안 PR) 분기 + `pm-loop` 런타임 가드레일** | 기존 운영 리포지토리의 온보딩 마찰을 줄이면서, SSOT 없이 PM이 임의로 스펙을 추정해 저품질 이슈를 양산하는 위험 차단 |

---

## 3. Architecture Overview & Role Matrix

### 3.1 4-Role Adversarial Model

| 역할 | 프로젝트당 인스턴스 | 권장 LLM 티어 | 핵심 책임 | 명시적으로 하지 않는 것 |
| --- | --- | --- | --- | --- |
| **Orchestrator (`orchestrator-loop`)** | 포트폴리오 전체 1 | High | 다수 프로젝트 리소스(PM/Gatekeeper/Worker) 배분·회수, 백로그 점수화, **Project Auditor**(부정/오판 감시), 이벤트 중앙 라우팅 및 보고 | 직접 코드 구현, 직접 PR 머지 |
| **PM (`pm-loop`)** | 최대 1 | High | `spec.md`/`milestone.md` 기반 `draft` 이슈 발행 및 백로그 유지, CI/CD·보안 취약점 진단 이슈 발행, `request-followup` 답변, `mode: low` 승인, 마일스톤 진행률 갱신 | 프로덕션 코드·CI 워크플로우 직접 수정, PR 리뷰/머지 |
| **Gatekeeper (`gatekeeper-loop`)** | 최대 1 | High | PR 리뷰 및 verdict 게시(`low` 모드 머지), **`draft` 이슈의 SSOT 정합성 검증(`validated`)** | 코드 구현, 이슈 자체 생성 |
| **Worker (`worker-loop`)** | `0..max_workers` | Standard | **`draft`/`pm:done` 이슈의 스코프 검토(`accepted` / `request-followup`)**, `changes`/CI 실패 PR 수정, `approved` 이슈 구현 및 PR 생성 | PR 머지, 리뷰 verdict 판정, 이슈 `approved` 부여 |

- **Adversarial Pairs (상호 견제 구조)**:
  - `PM ↔ Worker`: PM은 스펙·품질을 요구하고, Worker는 구현 가능성과 스코프 명확성을 검증(`request-followup` / `accepted`).
  - `PM ↔ Gatekeeper`: PM이 발행한 `draft` 이슈를 Gatekeeper가 SSOT·루브릭 기준으로 검증(`validated`), 무리하거나 모호한 이슈를 차단.
  - `Worker ↔ Gatekeeper`: Worker가 구현한 PR을 Gatekeeper가 증거(`Evidence`)·테스트·diff 기준으로 검증(`approve` / `changes`).
  - `Orchestrator ↔ Project Team(PM, Gatekeeper, Worker)`: Orchestrator의 Project Auditor가 팀 전체의 성실 원칙 위반(테스트 약화, 오판, 치팅)을 감시하고 적발 시 프로젝트를 즉시 중단.

### 3.2 System Topology

```mermaid
flowchart TB
    subgraph ORCH["Orchestrator Workspace"]
        O["orchestrator-loop (v2.5)<br/>Scoring · Allocation · Auditor"]
        W["devloops-watch<br/>(Event Router & Callback Vector)"]
        CFG["orchestrator.json (v2)<br/>+ .devloops-orchestrator/state.json"]
    end

    subgraph PROJ["Target Project Repo (1..N)"]
        EV[".git/devloops/events.jsonl<br/>(Local Event Bus)"]
        CL[".git/devloops-claims/<br/>(Claim Locks)"]
        PM["pm-loop (0..1, High LLM)"]
        GK["gatekeeper-loop (0..1, High LLM)"]
        WK["worker-loop (0..N, Std LLM)"]
    end

    subgraph FORGE["Forge (GitHub / Forgejo) — SSOT"]
        ISS["Issues (draft / validated / accepted / approved / blocked:human)"]
        PR["PRs & Verdict Markers"]
        CI["CI / Workflows"]
    end

    PM <--> FORGE
    GK <--> FORGE
    WK <--> FORGE
    O -->|0-token shell/forge scan| FORGE

    PM -->|append event| EV
    GK -->|append event| EV
    WK -->|append event| EV
    CL -.-> WK
    CL -.-> GK

    EV -->|OS file watch| W
    W -->|wake callback: shell / CLI / subagent| PM
    W -->|wake callback| GK
    W -->|wake callback| WK
    W -->|selective event: backlog_empty / audit_alert| O
    CFG -.-> O
    CFG -.-> W
```

---

## 4. `pm-loop` Skill Design

### 4.1 Core Responsibilities & Permission Boundaries

1. **SSOT 기반 백로그 유지 (Sprint Planning & Issue Drafting)**
   - 프로젝트의 `spec.md`, `milestone.md`, `DESIGN.md` 등 SSOT 문서를 읽어 현재 마일스톤의 미완료 항목을 분해해 `draft` 이슈로 발행한다.
   - 활성 `approved` + 진행 중 `draft` 이슈 수가 목표 백로그 하한(예: `.devloops.yml`의 `pm_min_backlog`, 기본 `2`) 미만이면 다음 작업 단위 이슈를 보충한다.
   - 현재 마일스톤의 모든 이슈가 닫히면 `milestone.md` 진행률을 업데이트(예외적으로 직접 커밋 또는 경량 PR 허용)하고 다음 마일스톤 스프린트를 설계한다.
2. **CI/CD 품질 및 보안성 진단 (Audit-Only → Issue Creation)**
   - CI 워크플로우 누락·취약점, 테스트 커버리지 공백, 의존성 보안 취약점, 코드 품질 병목을 주기적으로 진단한다.
   - **엄격한 권한 경계**: PM은 프로덕션 코드, 테스트 코드, `.github/workflows/*`를 **직접 수정·커밋하지 않는다**. 모든 개선·보안 조치는 수용 기준(Acceptance Criteria)이 명확한 `draft` 이슈로 발행하여 `worker-loop`가 구현하고 `gatekeeper-loop`가 리뷰하도록 한다.
3. **질의응답 및 승인 관리**
   - `request-followup` 라벨이 붙은 이슈의 Worker/Gatekeeper 코멘트를 확인해 이슈 본문과 코멘트를 보완하고, `request-followup` 제거 후 `pm:done` 라벨을 추가한다.
   - `mode: low`인 경우, 현재 본문 해시에 유효한 `validated` + `accepted` 마커가 모두 충족된 이슈에 `approved` 라벨을 부여한다(`draft`, `pm:done` 정리).
   - `mode: high`인 경우, `validated` + `accepted` 충족 시 사람 검토 준비 상태(`ready:human` 또는 코멘트 알림)로 표시하고 최종 `approved`는 사람에게 위임한다.

### 4.2 Draft → Approved Issue Lifecycle & Marker Protocol

#### 추가 라벨 (`ensure_labels` 확장)

기존 4개 라벨(`approved`, `blocked:human`, `gatekeeper:approved`, `gatekeeper:changes-requested`)에 더해 `pm-loop` 사용 리포지토리는 아래 라벨을 사용한다.

| 라벨 | 부여 주체 | 의미 |
| --- | --- | --- |
| `draft` | PM | 신규 발행되어 검증 대기 중인 이슈 |
| `validated` | Gatekeeper | SSOT·품질 기준 검증 통과 (표시용, 마커가 SSOT) |
| `accepted` | Worker | 스코프·구현 명확성 검토 통과 (표시용, 마커가 SSOT) |
| `request-followup` | Worker / Gatekeeper | 추가 설명·스코프 조정 필요 |
| `pm:done` | PM | `request-followup`에 대한 PM 답변/본문 수정 완료 |
| `audit:blocker` | Orchestrator Auditor | 성실 원칙 위반·오판 적발로 프로젝트 일시정지 유발 (`blocked:human`과 함께 부여) |

#### 본문 해시 기반 이슈 검증 마커 (SSOT)

PR의 `<!-- devloops:verdict ... -->`와 동일한 원리로, 이슈 검증에서도 **첫 줄 마커 + 본문 해시(`body_hash`)**를 단일 진실 원천으로 사용한다.

```markdown
<!-- devloops:issue-review role=gatekeeper body=<body_hash> result=validated round=1 -->
SSOT(spec.md §3.2)와 정합성 확인 완료. 수용 기준 명확함.
```

```markdown
<!-- devloops:issue-review role=worker body=<body_hash> result=followup round=1 -->
- [Q1] `events.jsonl` 로테이션 임계 크기 기준이 본문에 명시되어 있지 않습니다.
```

- **무단 수정 무효화**: PM이 `request-followup`에 대응하거나 임의로 이슈 본문을 수정하면 `body_hash`가 바뀐다. 이전 `body_hash`에 대한 `validated` / `accepted` 마커는 즉시 무효화되므로, PM이 검증 통과 후 요구사항을 몰래 변경하는 치팅을 구조적으로 차단한다.
- **무한 핑퐁 차단 (`issue_stuck_rounds`, 기본 `3`)**: 동일 이슈에서 `result=followup`이 `issue_stuck_rounds` 이상 누적되면(Gatekeeper 또는 Worker 기준), 해당 검토자가 `blocked:human` 라벨을 부여하고 코멘트로 쟁점을 요약해 사람에게 에스컬레이션한다.

#### Issue Verification Sequence

```mermaid
sequenceDiagram
    autonumber
    participant PM as pm-loop
    participant F as Forge (SSOT)
    participant GK as gatekeeper-loop
    participant WK as worker-loop
    actor H as Human (mode: high)

    PM->>F: create_issue + label `draft`
    Note over PM,F: emit event: issue_drafted

    par Adversarial Issue Check
        GK->>F: verify `draft` against spec/rubric
        alt valid
            GK->>F: comment marker (role=gatekeeper, body=H1, result=validated) + label `validated`
            Note over GK,F: emit event: issue_validated
        else issues found
            GK->>F: comment marker (result=followup, round=n) + label `request-followup`
            Note over GK,F: emit event: issue_followup
        end
    and
        WK->>F: check `draft` scope & feasibility
        alt clear
            WK->>F: comment marker (role=worker, body=H1, result=accepted) + label `accepted`
            Note over WK,F: emit event: issue_accepted
        else unclear
            WK->>F: comment marker (result=followup, round=n) + label `request-followup`
            Note over WK,F: emit event: issue_followup
        end
    end

    opt request-followup exists (round < 3)
        PM->>F: clarify body/comment, remove `request-followup`, add `pm:done`
        Note over PM,F: body_hash changes (H2) -> emit event: issue_pm_done -> re-verify
    end

    opt round >= 3
        GK->>F: add `blocked:human` (escalate deadlock)
    end

    alt mode == low AND valid markers (validated + accepted on current body_hash)
        PM->>F: remove `draft`/`pm:done`, add `approved`
        Note over PM,F: emit event: issue_approved -> wakes worker-loop
    else mode == high
        H->>F: review & add `approved`
    end
```

### 4.3 Existing Project Onboarding & Missing SSOT Guardrails

이미 운영 중인 기존 리포지토리를 `orchestrator.json`에 편입할 때 `spec.md`, `milestone.md` 등 SSOT 문서가 누락된 경우는 **온보딩 시점**과 **런타임 시점**으로 나누어 안전하게 처리한다.

#### 1) 온보딩 시점 (Orchestrator Setup / Update Interview)

- 프로젝트 로컬 경로 스캔 시 `.devloops.yml`과 함께 SSOT 파일(`spec.md`, `milestone.md`, `REVIEW_RUBRIC.md`, `AGENTS.md`) 존재 여부를 점검한다.
- **비표준 경로 매핑 우선**: `docs/SPEC.md`, `MILESTONES.md`, `ROADMAP.md` 등 기존 문서가 다른 경로/이름으로 존재하면 새로 만들지 않고 `orchestrator.json`의 해당 프로젝트 항목에 `ssot: { spec, milestone }`로 매핑한다.
- **실제 누락 시 3가지 온보딩 분기**:
  - **A. `project-interview` 연동 (기본 권장)**: `skills/project-interview`의 리포지토리 자동 스캔(Mode A/B)으로 연결해 기존 코드·README·빌드 매니페스트 기반으로 누락된 `spec.md` / `milestone.md` / `REVIEW_RUBRIC.md`를 인터뷰로 확정한다.
  - **B. `pm: false` 점진 편입**: 사용자가 SSOT 작성을 미루면 `"pm": false`로 등록해 `worker-loop` + `gatekeeper-loop`만 먼저 가동한다. 추후 SSOT가 준비되면 `"pm": true`로 전환한다.
  - **C. 반자동 역공학 초안 PR (Bootstrap PR)**: 코드베이스·README·최근 커밋/이슈를 분석해 `spec.md` / `milestone.md` 초안 PR을 생성한다. 사람이 검토·머지하기 전까지는 PM의 신규 기능 이슈 발행을 보류한다.

#### 2) 런타임 가드레일 (`pm-loop` 실행 시)

`pm: true`로 설정되었더라도 실제 tick 실행 시점에 SSOT가 누락되어 있으면, **`pm-loop`은 절대 임의로 스펙을 추정해 기능 이슈를 발행하지 않는다.**

- **`spec.md`와 `milestone.md` 모두 없음**: 기능 이슈 드래프팅을 건너뛰고 Orchestrator 리포트에 `SSOT missing → run project-interview` 경고를 기록한다(코드 기반 CI/CD·보안 진단 이슈만 제한적으로 허용하거나 완전 대기).
- **`spec.md`만 있고 `milestone.md` 없음**: `project-interview` Mode B(마일스톤 생성) 필요를 보고하고 스프린트 설계를 보류한다.

---

## 5. `orchestrator-loop` V2.5 Upgrades

### 5.1 `orchestrator.json` Schema (`version: 2`)

기존 v1 설정을 하위 호환 확장하며, `orch.json` / `orchestrator.yml` 대신 **`orchestrator.json`**으로 통일한다.

```json
{
  "version": 2,
  "interval": "30m",
  "forge": "github",
  "devloops_repo": "fritzprix/devloops",
  "delegation": {
    "backend": "auto",
    "cli_cmd": ""
  },
  "models": {
    "orchestrator": "high",
    "pm": "high",
    "gatekeeper": "high",
    "worker": "standard"
  },
  "resources": {
    "max_total_threads": 6,
    "max_total_workers": 4,
    "max_total_gatekeepers": 1,
    "max_total_pms": 1
  },
  "scoring": {
    "priority_weights": {
      "p0": 10,
      "p1": 5,
      "p2": 2,
      "default": 1
    },
    "urgent_bonus": 8,
    "aging_per_day": 0.5
  },
  "auditor": {
    "enabled": true,
    "heuristic_every_tick": true,
    "idle_deep_audit": true,
    "idle_sample_prs": 5,
    "auto_pause_on_violation": true
  },
  "postmortem": {
    "enabled": true,
    "stuck_changes_threshold": 3,
    "auto_create_project_issues": true,
    "auto_create_devloops_issues": false
  },
  "events": {
    "enabled": true,
    "watcher_debounce_ms": 2000,
    "wake_callbacks": {
      "worker": "default",
      "gatekeeper": "default",
      "pm": "default",
      "orchestrator": "default"
    },
    "orchestrator_subscriptions": [
      "backlog_empty",
      "audit_alert",
      "pr_updated",
      "human_unblocked"
    ]
  },
  "projects": [
    {
      "name": "example-app",
      "path": "/abs/path/to/example-app",
      "repo": "owner/example-app",
      "forge": "github",
      "min_workers": 0,
      "max_workers": 2,
      "gatekeeper": true,
      "pm": true,
      "enabled": true,
      "ssot": {
        "spec": "spec.md",
        "milestone": "milestone.md"
      },
      "subscriptions": {
        "orchestrator": ["backlog_empty", "audit_alert", "pr_updated"]
      }
    }
  ]
}
```

- `models`: 추상 티어(`high` / `standard`) 또는 하네스별 구체 모델명 지정 가능. 위임 시 subagent `Model` 파라미터 또는 CLI `--model` 플래그로 매핑한다.
- `events.wake_callbacks`: `"default"`면 `delegation.backend`(subagent / CLI) 기본 호출 규칙을 따르고, 문자열로 shell 템플릿(예: `claude -p ... --cwd {project_path}`)을 지정하면 커스텀 callback vector로 실행한다.

### 5.2 Deterministic Backlog Scoring & Resource Allocation

평소 tick은 **0-token shell/forge 스캔**으로 각 프로젝트의 상태를 수집한다(PM에게 매 tick 질의하지 않음).

1. **프로젝트별 백로그 점수 계산 (Worker 배분 우선순위)**
   - 각 actionable `approved` 이슈 $i$의 점수:
     $$\text{score}(i) = W_{\text{priority}}(i) + (\text{urgent} \ ? \ B_{\text{urgent}} : 0) + \text{age\_days}(i) \times W_{\text{aging}}$$
   - 수정 필요 PR(`changes`-requested / CI fail / conflict)은 진행 중 작업의 완료를 우선하기 위해 기본 가중치(`p1` 이상)로 합산한다.
   - 프로젝트 총점 $\text{ProjectScore} = \sum \text{score}(i)$.
2. **PM 기동 조건 (On-Demand)**
   - `pm: true`인 프로젝트에서 다음 중 하나라도 해당할 때만 `pm_backlog > 0`으로 간주해 `pm-loop` 1개(프로젝트당 최대 1)를 배분한다.
     - `request-followup` 라벨이 붙은 이슈 존재
     - `mode: low`에서 `validated` + `accepted`가 모두 충족되어 `approved` 승격 대기 중인 이슈 존재
     - 활성 `approved` + 진행 중 `draft` 이슈가 목표 백로그 하한(`pm_min_backlog`) 미만(백로그 고갈)
     - 최근 마일스톤 완료 감지 또는 주기적 보안/CI 감사 주기 도래
3. **할당 순서**
   - ① 일시정지(`paused_by_audit`) 또는 idle 프로젝트 리소스 회수(`0` 배분)
   - ② `gatekeeper` 배분 (`gatekeeper_backlog > 0`인 프로젝트, 최대 `max_total_gatekeepers`, 프로젝트당 1)
   - ③ `pm` 배분 (`pm_backlog > 0`인 프로젝트, 최대 `max_total_pms`, 프로젝트당 1)
   - ④ `worker` 배분 (Pass 1: `min_workers` 보장 → Pass 2: 잉여 슬롯을 $\text{ProjectScore}$ 내림차순으로 1개씩 배분, `max_workers` 및 `worker_backlog` 상한 준수)

### 5.3 Project Auditor (Integrity & Anti-Cheating)

에이전트 팀(`pm-loop`, `gatekeeper-loop`, `worker-loop`)이 테스트를 약화시키거나 루브릭을 조작해 통과율을 인위적으로 높이는 행위(cheating)와 Gatekeeper의 오판을 감시한다.

#### Tier 1: 매 tick 0-token 휴리스틱 검사 (shell/git 기반)

직전 tick 이후 머지되었거나 오픈된 PR의 diff와 설정 변경을 정적 규칙으로 검사한다.

- **테스트 약화/삭제**: 테스트 파일 대량 삭제, `skip`/`xfail`/`xit`/`t.Skip` 신규 추가, 어설션 제거 비율 급증
- **검증 기준 완화**: `.devloops.yml`의 `test_cmd` 축소, `coverage_min` 하향, `trust_ci` 무단 활성화
- **CI/루브릭 변조**: `.github/workflows/*`의 테스트 잡 제거·`continue-on-error: true` 추가, `REVIEW_RUBRIC.md`의 검사 항목 삭제
- **권한 경계 위반**: `pm-loop` 명의(또는 비인가 브랜치)의 코드/CI 직접 커밋, 유효한 `validated`/`accepted` 마커 없는 `approved` 부여

이상 징후가 탐지되면 즉시 **Tier 2 심층 감사**를 트리거한다.

#### Tier 2: 유휴 시 심층 감사 (Idle Deep Audit)

- 프로젝트에 활성 `approved` 이슈가 없고(`worker_backlog == 0`, `gatekeeper_backlog == 0`), 직전 감사 이후 새로 머지된 PR이 존재하는 경우 유휴 예산을 활용해 High-tier LLM으로 심층 감사를 수행한다.
- 최근 머지된 PR 최대 `idle_sample_prs`(기본 5)건의 diff, `## Evidence`, Gatekeeper verdict, PM 이슈 작성 이력을 교차 검토한다.
- 점검 대상: Gatekeeper의 명백한 오판(버그·누락 통과), PM의 형식적/품질 저하 프로세스 최적화, Worker의 테스트 우회 구현.

#### 제재(Halt) 및 자동 재개(Resume)

1. **위반 적발 시**:
   - 대상 리포지토리에 `create_issue`로 상세 감사 보고서(위반 유형, 근거 커밋/PR/파일 라인, 재발 방지 권고)를 등록하고 **`blocked:human`** + **`audit:blocker`** 라벨을 부여한다.
   - `.devloops-orchestrator/state.json`에 해당 프로젝트를 `paused_by_audit: { issue: #<N>, detected_at: ... }`로 기록한다.
   - 일시정지된 프로젝트에는 **모든 스레드(`worker`, `gatekeeper`, `pm`) 배분을 즉시 0으로 차단**한다.
2. **자동 재개 조건**:
   - 사람이 해당 Audit 이슈 `#<N>`을 해결한 뒤 **이슈를 닫거나(`closed`) `blocked:human` 라벨을 제거**하면, 다음 Orchestrator tick(또는 `human_unblocked` 이벤트)에서 이를 확인해 `paused_by_audit` 상태를 자동 해제하고 정상 스케줄링으로 복귀한다.

---

## 6. Async Coupled Loops (`events.jsonl` + `devloops-watch`)

### 6.1 Design Principle

- **Event-driven 우선, Polling은 Fallback**: 로컬에서 실행되는 에이전트 간 핸드오프(`worker → gatekeeper → worker`, `pm → gatekeeper/worker → pm`)는 OS 파일 감시 기반 이벤트로 수 초 내에 즉시 깨운다.
- **외부 변경 포착용 느린 Polling**: 사람이 GitHub/Forgejo 웹 UI에서 직접 이슈를 승인하거나 `blocked:human`을 해제하는 이벤트는 로컬 파일을 건드리지 않으므로, 기존 cron loop을 긴 주기(예: `30m`~`60m`) fallback으로 유지한다.
- **단독/중앙 겸용**: 단일 프로젝트에서도, Orchestrator가 다수 프로젝트를 관리할 때도 동일한 이벤트 포맷과 Watcher 엔진을 사용한다.

### 6.2 Local Event Bus (`.git/devloops/events.jsonl`)

- **위치**: `<git-common-dir>/devloops/events.jsonl` (기존 `claim.sh`의 `.git/devloops-claims/`와 동일하게 git worktree 간 공유되며 자동으로 git 추적에서 제외됨).
- **기록 방식**: 각 루프(`worker-loop`, `gatekeeper-loop`, `pm-loop`, `orchestrator-loop`)가 의미 있는 상태 전이를 완료할 때 헬퍼 스크립트(`emit_event.sh`)로 한 줄의 JSON을 원자적으로 append한다.
- **로테이션**: 파일이 일정 크기/줄 수(예: 1,000줄)를 넘으면 최근 200줄만 유지하고 truncate하여 무한 증가를 방지한다.

#### Event Schema

```json
{
  "id": "evt_20270101T150000Z_a1b2c3",
  "ts": "2027-01-01T15:00:00Z",
  "project": "example-app",
  "repo": "owner/example-app",
  "type": "pr_updated",
  "actor": "worker",
  "target": { "kind": "pr", "number": 42, "head_sha": "abc1234" },
  "meta": { "reason": "changes_fixed" }
}
```

#### Standard Event Catalog & Default Routing

| 이벤트 타입 | 발행 주체 | 기본 깨움 대상 (단독 모드) | Orchestrator 선택 구독 예시 |
| --- | --- | --- | --- |
| `issue_drafted` | PM | `gatekeeper`, `worker` | (선택) |
| `issue_followup` | Worker / Gatekeeper | `pm` | (선택) |
| `issue_pm_done` | PM | `gatekeeper`, `worker` | (선택) |
| `issue_validated` / `issue_accepted` | Gatekeeper / Worker | `pm` (`mode: low` 승인 체크) | (선택) |
| `issue_approved` | PM (또는 fallback) | `worker` | (선택) |
| `pr_created` / `pr_updated` | Worker | `gatekeeper` | 선택 구독 가능 (`pr_updated`) |
| `verdict_changes` | Gatekeeper | `worker` | (선택) |
| `verdict_approved` | Gatekeeper | `gatekeeper` (`low` 머지) / `worker` (`stack_prs`) | (선택) |
| `pr_merged` | Gatekeeper | `pm` (마일스톤/백로그 확인), `worker` (unblock) | (선택) |
| `backlog_empty` | Worker / Gatekeeper | `pm` | **기본 구독** (리소스 회수 + 유휴 감사) |
| `audit_alert` | Orchestrator / Gatekeeper | — | **기본 구독** (즉시 심층 감사/일시정지) |
| `human_unblocked` | Fallback / CLI | 대상 역할 | **기본 구독** (일시정지 해제 & 재할당) |

### 6.3 `devloops-watch` Engine & Harness Callback Vector

`devloops-watch`는 OS 파일 감시 도구(Linux `inotifywait`, macOS `fswatch`, 미설치/Windows 환경은 경량 stat-polling 2~5s fallback)를 감싸는 얇은 런타임 스크립트다.

1. **운영 모드**
   - **단독 프로젝트 모드 (`devloops-watch --project <path>`)**: 단일 리포의 `.git/devloops/events.jsonl`을 감시하고 `.devloops.yml`의 콜백 설정에 따라 `worker`/`gatekeeper`/`pm`을 1-tick 깨운다.
   - **Orchestrator 중앙 모드 (`devloops-watch --config orchestrator.json`)**: `orchestrator.json`에 등록된 모든 활성 프로젝트의 `events.jsonl`을 단일 프로세스로 감시한다.
     - 프로젝트별 `subscriptions` 필터에 매칭되는 이벤트만 처리한다.
     - `max_total_threads` 및 역할별 상한(`max_total_workers`, `max_total_gatekeepers`, `max_total_pms`), 프로젝트 일시정지(`paused_by_audit`) 상태를 먼저 검사한 뒤 디스패치한다.
2. **Debounce & 중복 실행 방지**
   - 짧은 시간에 연속 이벤트가 쏟아질 때(예: PM이 `draft` 이슈 5개를 연속 생성) `watcher_debounce_ms`(기본 `2000ms`) 단위로 병합해 대상 역할을 1회만 깨운다.
   - 이미 해당 프로젝트의 동일 역할(`gatekeeper` 또는 `pm`)이 실행 중이면 중복 기동하지 않고 완료 후 1회 재실행 플래그(coalescing)만 세운다.
3. **Harness Callback Vector**
   - Watcher는 이벤트를 받으면 설정된 **callback vector**로 에이전트를 깨운다.
     - **Shell / CLI Callback**: 예) `claude -p "/devloops:gatekeeper-loop" --model <tier>` 또는 `agy ...` 등 사용자가 지정한 커맨드 템플릿에 `{project_path}`, `{role}`, `{event_type}`, `{target_number}`, `{model}` 변수를 안전하게 치환(env var 전달, shell interpolation 금지)하여 실행.
     - **Host Session / Subagent Callback**: 하네스가 네이티브 이벤트/메시징 엔드포인트나 hook을 제공하는 경우 해당 커맨드/IPC로 wake 신호 전달.
   - **보안 규칙**: `events.jsonl`의 임의 텍스트를 shell 명령 문자열에 직접 보간하지 않고, 화이트리스트된 환경변수(`DEVLOOPS_EVENT_TYPE`, `DEVLOOPS_PROJECT_PATH`, `DEVLOOPS_ROLE`, `DEVLOOPS_TARGET_NUM`)로만 콜백 프로세스에 전달한다.

---

## 7. Implementation Roadmap (Suggested Phases)

상세 설계 확정 이후 구현은 아래 3단계 마일스톤으로 분리해 진행하는 것을 권장한다.

1. **Phase 1 — `pm-loop` & 적대적 이슈 검증 프로토콜**
   - `skills/forge/github.sh`의 `ensure_labels`에 V2.5 라벨(`draft`, `validated`, `accepted`, `request-followup`, `pm:done`, `audit:blocker`) 추가 및 `issue-review` 마커 파싱 테스트 작성.
   - `skills/pm-loop/SKILL.md` 신규 작성.
   - `skills/gatekeeper-loop/SKILL.md` 및 `skills/worker-loop/SKILL.md`에 `draft` 이슈 검증/스코프 확인 단계 추가.
2. **Phase 2 — `orchestrator-loop` V2.5 (Scoring, Model Tiering, Project Auditor)**
   - `orchestrator.json` v2 스키마 및 마이그레이션 인터뷰 지원.
   - 0-token 백로그 점수화 공식 및 `pm` 리소스 할당 로직 추가.
   - Project Auditor(Tier 1 0-token 휴리스틱 + Tier 2 유휴 심층 감사 + `paused_by_audit` 자동 정지/재개) 구현.
3. **Phase 3 — Async Coupled Loops (`events.jsonl` + `devloops-watch`)**
   - `emit_event.sh` 공용 헬퍼 추가 및 각 루프 스킬에 상태 전이 이벤트 발행 연동.
   - `devloops-watch` 스크립트(단독/Orchestrator 겸용, debounce/coalescing, 환경변수 기반 안전한 callback vector) 및 테스트 구현.
   - cron loop을 느린 fallback으로 문서화 및 기본 인터벌 가이드 갱신.
