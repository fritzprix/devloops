# devloops V2.5 — 역할별 Tick 동작 도식화

> Source: `designs/v2.5/design.md` + 실제 스킬 구현 (`dev/0.2.0` `b3b2693` 기준 — PR #221 머지 및 비-기본 브랜치 이슈 종료 수정 반영)
> 정정: 2027-01-01 감사(audit) 반영 — C1/C2/H1 해결 및 `gatekeeper-loop` post-merge reconciliation 반영판
> 모든 loop는 **"유효 항목이 없을 때까지 drain → 종료"** 방식이며, 상태 DB 없이 Forge가 SSOT입니다.

---

## 0. Tick은 어떻게 시작되나 (design.md §6 Async Coupled Loops)

| 경로 | 동작 |
| --- | --- |
| **이벤트 구동 (표준)** | 각 loop가 상태 전이 시 `.git/devloops/events.jsonl`에 append → `devloops-watch`가 OS 파일 감시로 수 초 내 wake callback 실행 (debounce 2s, 중복 기동 coalescing) |
| **Cron polling (느린 fallback)** | 사람이 웹 UI에서 한 이벤트(승인, `blocked:human` 해제)는 30~60m cron으로 포착 |

주요 이벤트 라우팅: `pr_created/pr_updated` → gatekeeper · `verdict_changes` → worker · `issue_followup` → pm · `issue_validated/accepted` → pm(low 승인 체크) · `issue_approved` → worker · `backlog_empty` → orchestrator(리소스 회수+유휴 감사) · `audit_alert`/`human_unblocked` → orchestrator

---

## 1. worker-loop tick

우선순위 드레인: ①→②→③→④, 항목 처리 후 ①부터 재검사. Step 4는 1~3에서 아무것도 못 찾았을 때만 실행되며 `draft`/`pm:done` 라벨 이슈만 대상으로 합니다(사람이 `approved`를 붙인 이슈는 step 3만 탑니다).

```mermaid
flowchart TD
    START(["Tick 시작"]) --> S1{"① valid changes verdict<br/>달린 target PR?"}
    S1 -- "있음" --> F1["claim pr-N → detached worktree<br/>findings 전부 수정 (거부 시 근거 코멘트)<br/>+ 같은 push에 CI 실패/충돌 동시 해결<br/>test_cmd 실행 → Evidence/Tests 갱신<br/>push(lease) + 요약 코멘트 + release"]
    F1 --> RE["다음 항목 재검사"]
    RE --> S1
    S1 -- "없음" --> S2{"② CI fail/none ·<br/>merge conflict ·<br/>stacked parent 이동 PR?"}
    S2 -- "있음" --> F2["claim → worktree<br/>rebase (충돌) / promotion (parent merged)<br/>/ restack (parent moved)<br/>test_cmd → body 갱신 → push → release"]
    F2 --> RE
    S2 -- "없음" --> S3{"③ approved 이슈<br/>있음 (linked PR 없는 것)?"}
    S3 -- "있음" --> F3["claim issue-N → worktree@origin/base<br/>이슈 주장 소스와 대조 검증 후 구현<br/>test_cmd 실행<br/>PR 생성: Closes #N + Evidence + Tests<br/>(CI 워크플로우 없으면 함께 추가) → release"]
    F3 --> RE
    S3 -- "없음" --> S4{"④ draft / pm:done 이슈<br/>리뷰 대기? (V2.5 · 1-3 비어있을 때만)"}
    S4 -- "있음" --> F4["claim issue-review-N → 스코프·구현 가능성 검토<br/>통과: accepted 마커+라벨 (request-followup 제거 금지)<br/>불명확: followup 마커+request-followup<br/>round ≥ issue_stuck_rounds → blocked:human<br/>→ release issue-review-N"]
    F4 --> RE
    S4 -- "없음" --> EXIT(["Tick 종료"])
```

**하지 않는 것**: PR 머지, verdict 판정, 이슈에 `approved` 부여

---

## 2. gatekeeper-loop tick

```mermaid
flowchart TD
    START(["Tick 시작"]) --> G1["① 중복/superseded escalation 정리 (대상 PR 전수)<br/>+ Post-merge issue reconciliation (high/low 공통):<br/>linked_prs / list_prs base merged + get_pr 검증<br/>→ 이미 머지된 closing PR의 오픈 approved 이슈 close_issue<br/>(종료 시 list_issues 재조회로 후속 체인 즉시 해제)"]
    G1 --> G2{"② low 모드 &&<br/>valid approve + CI pass + mergeable<br/>&& linked issue 비-blocked?"}
    G2 -- "예" --> G2a["merge 1건만 (tick당 최대 1)<br/>— 비-기본 브랜치면 Closes/Fixes/Resolves #N 자동 close<br/>— base 이동: 나머지는 다음 tick 재확인<br/>exit 3(head 이동) → 무동작"]
    G2 -- "아니오 (high 포함)" --> G3
    G2a --> G3{"③ valid verdict 없는 target PR<br/>— 대상 PR 전수 반복"}
    G3 -- "리뷰 필요 PR 있음" --> G3a["Evidence file:line 실재 검증 ·<br/>test_cmd 로컬 실행 (trust_ci≠true) · diff 정독"]
    G3a --> G4["④ findings 추적 + verdict 코멘트<br/>approve/changes 마커 (head+body hash)<br/>gatekeeper:approved | changes-requested"]
    G4 --> G5
    G3 -- "검할 PR 없음" --> G5{"⑤ stuck check — 매 tick 수행<br/>누적 finding ≥ stuck_rounds<br/>또는 decline 2회 분쟁?"}
    G5 -- "예" --> G5a["blocked:human 부여"]
    G5 -- "아니오" --> G6
    G5a --> G6{"⑥ draft/pm:done 이슈 검증 대기? (V2.5)<br/>SSOT 없으면 no-op ·<br/>내 latest 마커=followup(현재 해시면) skip"}
    G6 -- "있음" --> G6a["SSOT·루브릭 대조 검증<br/>통과: validated 마커+라벨 (request-followup 제거 금지)<br/>문제: followup 마커+request-followup 부여<br/>round ≥ issue_stuck_rounds → blocked:human"]
    G6 -- "없음" --> EXIT(["Tick 종료"])
```

**하지 않는 것**: 코드 구현, 이슈 자체 생성 · **Adversarial**: worker가 만든 PR을 증거/테스트/diff로 견제, PM이 발행한 draft 이슈를 SSOT 기준으로 견제

---

## 3. pm-loop tick (교정판 — V2.5 신규, 백로그 발행자)

교정 포인트: SSOT guardrail 분기(`spec-only`/`missing`)가 **드래프팅(④⑤)만 차단**하고 ②followup 답변·③승인 관리·⑥진단(조건부)에는 합류. 기존 도식의 P1b dead-end 수정.

```mermaid
flowchart TD
    START(["Tick 시작"]) --> P1{"① SSOT 확인 → guardrail 기록<br/>ok / spec-only / missing"}
    P1 -- "ok" --> P2
    P1 -- "spec-only" --> P1b["project-interview Mode B 보고<br/>스프린트 설계 보류 — 드래프팅만 차단"]
    P1 -- "missing" --> P1a["기능 드래프팅 전면 스킵<br/>증거 기반 CI/보안 진단 이슈만 허용<br/>리포트에 'SSOT missing' 경고"]
    P1b --> P2["② request-followup 답변 (오래된 순, round < issue_stuck_rounds)<br/>update_issue 본문 명확화(필수) + request-followup 제거(PM 단독) → pm:done<br/>(답변 코멘트는 보조 · 본문 해시 변경 → 이전 마커 무효화·재검증 유발)"]
    P1a --> P2
    P2 --> P3{"③ 승인 관리 — draft/pm:done 이슈<br/>현재 해시에 validated+accepted 유효?"}
    P3 -- "low 모드" --> P3a["approved 부여 → issue_approved 이벤트 → worker"]
    P3 -- "high 모드" --> P3b["ready-for-human 코멘트 (해시당 최대 1회)"]
    P3 -- "마커 미충족" --> P4
    P3a --> P4{"④ 활성 approved+draft < pm_min_backlog?<br/>[spec-only/missing: 스킵]"}
    P4 -- "예" --> P4a["마일스톤 다음 작업 단위 분해 → draft 이슈 발행"]
    P4 -- "아니오" --> P5
    P4a --> P5{"⑤ 현재 마일스톤 전 이슈 close?<br/>[milestone.md 없으면 스킵]"}
    P5 -- "예" --> P5a["milestone.md 진행률 갱신 (유일한 repo-doc write)<br/>다음 스프린트 설계 → ④로"]
    P5 -- "아니오" --> P6
    P5a --> P6["⑥ CI/CD·보안 진단 (issue-only)<br/>finding당 draft 이슈 1건 · 직접 수정 금지"]
    P6 --> END(["⑦ 요약 보고 후 종료"])
```

**하지 않는 것**: 프로덕션 코드·테스트·`.github/workflows/*` 직접 수정 (반드시 worker 구현 + gatekeeper 리뷰 파이프라인 통과)

---

## 4. orchestrator-loop tick (교정판 — 포트폴리오 전체 1인스턴스)

교정 포인트: ① Auditor Tier 2의 **이중 트리거 분리** (trigger A: Tier 1 이상 징후 → 즉시 심층 감사 / trigger B: 유휴 && 새 머지 PR → 유휴 예산 감사), ② RESUME(사람의 차단 해제)은 **상태 수집 단계(O0/O1)에서 감지**되어 할당(O2)보다 먼저 `paused_by_audit`를 해제해야 함.

```mermaid
flowchart TD
    START(["Tick 시작"]) --> O0{"해제 감지 — audit 이슈 close<br/>또는 blocked:human 제거?"}
    O0 -- "예" --> O0a["paused_by_audit 자동 해제<br/>(할당 전에 해제해야 회수 필터 통과)"]
    O0 -- "아니오" --> O1
    O0a --> O1["① 프로젝트별 forge/thread 상태 수집<br/>0-token shell/forge 스캔"]
    O1 --> O2["② 점수화(priority+urgent+aging) → 스레드 할당<br/>회수(1) → gatekeeper(2) → pm on-demand(3) → worker(4)"]
    O2 --> O3["③ Postmortem 분석 + improvement 이슈 분류"]
    O3 --> O4{"④ Auditor Tier 1 — 매 tick 0-token 휴리스틱<br/>테스트 약화·test_cmd 축소·coverage 하향·<br/>CI/루브릭 변조·권한 위반?"}
    O4 -- "이상 징후 (trigger A: 즉시)" --> O5["⑤ Auditor Tier 2 심층 감사 (High LLM)<br/>최근 머지 PR ≤ idle_sample_prs건의<br/>diff·Evidence·verdict·PM 이력 교차 검토"]
    O5 --> O6{"위반 적발?"}
    O6 -- "예" --> O6a["감사 보고서 이슈 + blocked:human + audit:blocker<br/>paused_by_audit 기록 → 다음 tick부터 전 스레드 0"]
    O6 -- "아니오" --> O8
    O4 -- "없음" --> O7{"⑥ 유휴 감사 (trigger B)<br/>backlog==0 && 직전 감사 후 새 머지 PR?"}
    O7 -- "예 (유휴 예산)" --> O5
    O7 -- "아니오" --> O8["⑦ 상태 저장 + 사용자 보고"]
    O8 --> ENDD(["Tick 종료"])
    RESUME(["사람: audit 이슈 close / blocked:human 제거"]) -. "다음 tick / human_unblocked 이벤트" .-> O0
```

**하지 않는 것**: 직접 코드 구현, 직접 PR 머지

---

## 5. 한눈에 보는 적대적 검증 구조 (design.md §3.1)

| 역할 (LLM 티어) | tick의 핵심 드레인 | 발행/부여 | 견제 대상 |
| --- | --- | --- | --- |
| **Orchestrator** (High) | 스코어링 → 할당 → postmortem → Auditor | `audit:blocker`, `paused_by_audit` | 팀 전체의 치팅·오판 감시 |
| **PM** (High) | followup 답변 → 승인 → 백로그 → 마일스톤 → 진단 | `draft`, `pm:done`, `approved`(low) | Worker·Gatekeeper와 스펙 관점 대립 |
| **Gatekeeper** (High) | merge(low) → PR review/verdict → stuck → draft 이슈 검증 | verdict 마커, `validated`, `blocked:human` | Worker PR + PM 이슈 견제 |
| **Worker** (Standard) | changes PR 수정 → CI/충돌 → approved 이슈 구현 → draft 이슈 스코프 검토 | PR, `accepted`, `request-followup` | Gatekeeper verdict에 대응 |

이슈 검증의 무결성은 **본문 해시 마커**가 보장합니다: PM이 검증 통과 후 본문을 몰래 수정하면 `body_hash`가 바뀌어 이전 `validated`/`accepted` 마커가 즉시 무효화되고, `followup`이 `issue_stuck_rounds`(기본 3)를 넘으면 `blocked:human`으로 사람에게 에스컬레이션합니다.

---

## Appendix. 감사 지적 추적 현황 (2027-01-01)

도식은 **현재 `dev/0.2.0` (`b3b2693`) 구현 상태**를 반영하며, 감사 지적 사항의 해결 여부는 아래와 같습니다.

| ID | 요약 | 상태 |
| --- | --- | --- |
| C1 | forge 어댑터에 `update_issue` 부재 → pm-loop Step 2의 "본문 명확화" 불가 및 body_hash 불변 데드락 | **해결됨** (`6f418a3` / PR #221: `update_issue` 추가 및 `pm-loop` Step 2 필수화) |
| C2 | worker/gatekeeper 통과 시 공유 `request-followup` 라벨 제거 → 상대역 followup 유실 경합 | **해결됨** (`6f418a3` / PR #221: `request-followup` 제거 권한을 `pm-loop` Step 2로 일원화) |
| H1 | worker Step 4에 claim 락 누락 → 다중 worker 동시 검토 시 중복 마커·stuck 조기 도달 | **해결됨** (`6f418a3` / PR #221: `claim issue-review-<N>` / `release` 추가) |
| H2 | 단일 forge 계정에서 role 마커 위조 판별 한계, milestone.md 직접 커밋의 base 이동 | 미해결 (#219 auditor 착수 전 결정 사항) |
| M1 | events.jsonl 동시 append/truncate 로테이션 경합, watcher 커서 규격 부재 | 미해결 (#220 event bus 구현 전 규격 명시) |
| M2 | `verdict_approved`의 gatekeeper 자기 wake 낭비 (high 모드 / low+CI pending) | 미해결 (#220 구현 전 이벤트 발행 조건 refined 필요) |

 감사 상세 판정: C1/C2/H1/M1/M2 실재 확인, 도식 라우팅 지적 중 gatekeeper `G3 "없음" → G5`는 SKILL.md Step 5 문(매 tick 누적 finding 기준 stuck check)에 따라 유지가 타당.
