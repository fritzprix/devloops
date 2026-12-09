# devloops v2 — 1단계 설계 (한 장)

목표: 빈 폴더에서 새로 짠다. 스킬 2개 + 공용 forge 어댑터 + claim 인터페이스. 상태는 forge(라벨·코멘트·PR)와 claim 저장소에만 둔다.

## 폴더
```
skills/
  forge/         SKILL.md(설치·호출 경로), interface.md(연산·입출력), github.sh, forgejo.sh(stub)
  worker-loop/SKILL.md
  gatekeeper-loop/SKILL.md
```
`forge`도 스킬 폴더로 두어 `npx skills add`로 함께 설치한다. claim 스크립트(`claim.sh`)는 `worker-loop` 안에 둔다(worker만 쓴다).

## forge 어댑터 (연산 10개, 서브커맨드 호출 + stdout JSON)
list_issues(label) · list_prs(base) · get_pr(head sha, base, draft, mergeable, body, labels) · create_pr(base, head, title, body) · update_pr(pr, body-file) · label_add(target, label) · comment_add(target, body) · comment_list(target → id, author 로그인, body, created_at) · ci_status(sha) → pass|fail|pending|none (none = 체크·상태가 하나도 없음, 통과 아님) · merge(pr, expect_head) — 종료코드 0 머지됨, 3 head 이동(오류 아님, 다음 tick), 1 그 외 실패
diff는 worktree에서 로컬 `git diff base...head`로 본다. 코멘트는 추가만 한다(삭제 없음). Forgejo는 같은 연산을 구현하면 된다(1단계는 stub).

## 설정 `.devloops.yml`
forge(github|forgejo) · claim(local|git-ref) · mode(high|low) · test_cmd · coverage_cmd(선택, 없으면 생략) · coverage_min · stuck_rounds(10) · claim_ttl_min(60) · gatekeeper_user(비면 loop를 돌리는 forge 계정) · merge_method(merge|squash|rebase, 기본 merge)

## 라벨 / 마커
- 라벨 2개: `approved`(사람이 issue에 붙임), `blocked:human`(자동 루프 제외)
- verdict 코멘트 마커 1종: `<!-- devloops:verdict head=<sha> body=<hash> result=approve|changes findings=G1:3,G2:1 -->` (finding id:연속 미해결 횟수)
  `body=<hash>`는 `body_hash` 헬퍼(get_pr 본문의 sha256 앞 12자리, 줄끝 `\n` 정규화·끝 공백 제거)로 구한다.
  verdict는 현재 head와 현재 body hash가 모두 같을 때만 유효하다. 둘 중 하나라도 다르면 gatekeeper가 다시 리뷰한다. 코멘트 작성자가 `gatekeeper_user`와 같을 때만 verdict로 센다(다른 작성자의 마커는 두 loop 모두 무시한다). (forge 기본 review는 같은 계정의 자기 PR 리뷰를 422로 거부하므로 쓰지 않는다.)
- PR 본문 필수 섹션: `## Evidence`(읽은 코드 file:line), `## Tests`(test_cmd와 출력)
- 브랜치 이름 `devloops/issue-<N>`: issue↔PR 1:1, 사람 PR과 구분. 대상 PR = head가 `devloops/issue-*`, base = CWD 브랜치, 열린 non-draft, `blocked:human` 없음.

## claim (동시 worker, 인터페이스 하나)
`target` = `issue-N` 또는 `pr-N`. 연산 3개: claim(target) → ok+token | busy, refresh(target, token), release(target, token). token은 claim이 돌려주는 소유 증표다. refresh·release는 token이 현재 소유자와 같을 때만 동작하고, 아니면 `lost`를 돌려준다. worker가 `lost`를 받으면 push하지 않고 끝낸다(만료 후 다른 worker가 가져간 경우).
- **local** (1단계 기본, 같은 PC): `$(git rev-parse --git-common-dir)/devloops/claims/<target>` 디렉터리를 `mkdir`로 원자적으로 만든다. 있으면 busy. 만들 때 무작위 token을 락 디렉터리 안 파일에 쓴다. refresh = token이 같으면 `touch`. release = token이 같으면 삭제. 만료 = mtime이 claim_ttl_min보다 오래됨. 만료된 락은 `mv`로 옆에 치운 뒤 다시 `mkdir`한다(새 락을 지우지 않기 위해).
- **git-ref** (여러 머신, 이후 추가): 원격 ref `refs/devloops/claims/<target>`를 새 커밋으로 non-force push하면 한 명만 성공한다. release = 내 커밋 sha를 기대값으로 `--force-with-lease=<ref>:<my-sha>`를 붙여 `push :ref`. token = 내 claim 커밋 sha. refresh = 새 빈 커밋을 `--force-with-lease=<ref>:<my-sha>`로 push하고, 성공하면 token을 새 sha로 바꾼다. 만료 = ref의 커밋 시각이 claim_ttl_min보다 오래됨. 만료 ref 탈취는 `--force-with-lease=<ref>:<old-sha>`로 한다.
스킬은 인터페이스만 부른다. 두 구현은 git common dir / git 원격만 쓰고 forge API나 코멘트를 쓰지 않는다.
worker는 매 단계 refresh한다. 끝나면 release한다. 크래시하면 만료로 풀린다.
PR 브랜치 push는 명시적 기대값을 붙인 `--force-with-lease=<branch>:<시작 sha>`를 쓴다(claim이 만료돼 두 worker가 겹쳐도 먼저 push한 쪽만 반영. 같은 PC의 worker들이 `origin/<branch>` 추적 ref를 공유하므로 기대값 없는 lease는 안전하지 않다).

## worker tick (한 tick = 한 단위 작업 후 종료)
base = CWD의 현재 브랜치. 작업은 `git worktree`에서 한다.
**"내 PR"은 없다.** 대상 PR이면 어떤 worker든 claim해서 고칠 수 있다.
1. 유효 verdict가 `changes`인 대상 PR → claim → 고치고 테스트 → push → 요약 코멘트 → release. Evidence/Tests 지적은 `get_pr`로 본문을 받아 고친 뒤 `update_pr`로 올린다(본문이 바뀌면 body hash가 바뀌어 재리뷰된다).
2. ci_status가 fail이나 none이거나 mergeable이 false인 대상 PR → claim → 수정(충돌은 rebase) → push → release. none이면 forge용 최소 CI workflow(test_cmd 실행)를 이 PR에 추가한다. (mergeable=null은 미확정, 건너뛴다)
3. 위가 없으면 `approved`이고 `blocked:human` 아니며 원격 `devloops/issue-N` 브랜치·열린 PR이 없는 issue → claim → worktree → 코드를 읽고 구현 → test_cmd → PR 생성(`Closes #N`, Evidence, Tests) → release. 저장소에 forge용 CI workflow가 없으면 test_cmd를 실행하는 최소 workflow를 같은 PR에 추가한다.

## gatekeeper tick (1개만 실행, 1단계: PR 리뷰만)
1. low 모드: 유효(현재 head와 body hash 모두 일치) verdict=approve, ci=pass, mergeable인 대상 PR을 merge(pr, expect_head)한다(`merge_method`). 종료코드 3이면 넘어간다. 그 외 실패면 `blocked:human` 라벨과 실패 사유 코멘트를 달고 다른 방법으로 자동 재시도하지 않는다.
2. 현재 head에 verdict가 없는 대상 PR 하나:
   - Evidence의 file:line을 실제로 열어 확인하고, Tests 섹션이 있는지 본다. 없으면 `changes`.
   - ci_status(head)가 none이면 finding: CI 체크 없음.
   - 자기 worktree에서 test_cmd(와 coverage_cmd)를 직접 실행한다. 실패 또는 coverage < coverage_min이면 `changes`.
   - diff를 리뷰하고 지적마다 `path:line`을 적는다. 지적이 있으면 `changes`, 없으면 `approve`.
   - verdict 코멘트를 단다.
3. finding 추적: verdict를 달기 전에 이 PR의 직전 유효 verdict 마커를 읽는다(직전 head에 대한 것일 수 있음). 아직 해결되지 않은 이전 finding은 같은 id를 쓰고 횟수+1, 해결된 finding은 뺀다, 새 finding은 새 id에 횟수 1. 본문에는 `- [G1] path:line — 내용`으로 적는다. Evidence/Tests 누락, CI 체크 없음(none), test 실패, coverage 미달도 다른 finding과 똑같이 id를 받는다.
4. stuck: 어떤 finding의 횟수가 `stuck_rounds`(10)에 도달하면 `blocked:human`을 붙인다(두 모드 공통).

## 머지 정책
| | high | low |
|---|---|---|
| issue `approved` | 사람 | 사람 (자동 승인은 2단계) |
| PR 판정 | gatekeeper verdict | gatekeeper verdict |
| 머지 | 사람 | gatekeeper: 유효 verdict=approve, ci=pass, mergeable (`merge_method`, 실패 시 `blocked:human`) |
| stuck | `blocked:human` | `blocked:human` |

## 범위 밖
issue 유효성 판정·자동 승인(2단계) · `devloop` 오케스트레이터, RFC issue(3단계) · Forgejo 실제 구현 · git-ref claim 구현(필요할 때) · 여러 저장소.
