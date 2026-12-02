# HR recruitment and interview ownership

## Product contract

The Talent Market starts HR recruitment, either from a role template or an open
conversation. The business user describes work, reviews an employee resume,
selects capabilities, observes real interview tasks and supplies a human review.
There is no technical test-case authoring prerequisite. Advanced manual creation
and external Agent connection remain available from the market footer; the old
standalone wizard is at `/agents/configure`.

Company settings retain their original workspace-menu entry; no extra sidebar
destination is added. Recruitment's administrator-only "Configure model" button
starts a click-through walkthrough: company-name button, the original Company
settings menu item, then the Model pool tab. Each highlight advances only after
the user operates the actual control; no automatic menu opening or route jump
substitutes for discovering the entry. The Layout owns the temporary walkthrough
flag across child-route changes. Closing, Escape, completion or navigation away
from recruitment/settings ends it; it can be started again. Keyboard listeners
clean up when the guide ends. The active step tracks its target's viewport
rectangle each animation frame, including ancestor transforms
from the workspace menu's opening animation; target size observations alone miss
these movements. Unchanged geometry does not update React state, and the frame
loop is cancelled when the step changes or the guide ends.
The final hint repeats the original path. Ordinary users are asked to contact
their administrator; native settings authorization remains unchanged.

`Recruitment` owns one tenant/creator-private dossier: HR messages, the current
resume, its optimistic revision, the current candidate identity and immutable
interview input/version references with editable human reviews. It does not own
Run execution state. APIs scope every read and mutation by tenant and owner.
Already-hired dossiers are read-only; native Agent settings own later changes.

The create-draft operation commits before returning HTTP 201. The UI sends the
first HR message immediately using the returned ID, so a successful create
response must make the draft visible to that separate request. The regression
test submits the first message as soon as the create response is produced.

## HR and capability compilation

`services/recruitment.py` owns the bounded, structured HR completion. HR sees the
conversation, current resume, interview feedback and up to 200 visible skills
and 200 enabled built-in/admin tools (catalog truncation is explicit). Output
IDs are revalidated against actual tenant-visible resources before persistence.
Pure instruction-based capabilities are distinguished from marketplace
bindings. Missing systems, knowledge or authorization are listed as preparation
requirements, never claimed to be connected.
Intake starts from a representative example and the requested action boundary
when a brief is vague. Preparation requirements describe dependencies for the
requested scope. Explicit exclusions stay in the work boundaries.

HR generation is an application configuration completion, not an employee task
Run. Every applied completion records its exact messages, pinned model,
dossier revision and structured answer in `AuditLog` (`recruitment.hr_turn`).
The provider gets a request using the selected model's configured timeout
and output allowance (or its native defaults). An invalid or truncated payload
gets one format repair with the same pinned model, inside the same deadline.
HR bounds the complete completion
operation at 180 seconds; it must not interrupt a model at the former fixed
90-second deadline or replace its output allowance with 6,500 tokens. The prompt
asks for concise, non-repetitive resumes and uses provided interview samples;
market bindings require a clear need, and simple conversation-only jobs should
not acquire unrelated workflow Skills, file creation or Focus planning.
`complete_llm_once(stream_response=True)` receives and aggregates provider chunks
without forwarding partial JSON to the UI. This avoids waiting for an entire
long answer before any provider data arrives; model idle timeouts and the HR
total deadline still apply. Tool proposals fail closed. There is no provider fallback.
Timeouts return an actionable 504, preserve the dossier revision and cancel the
completion; the same input/revision can be retried. Logs record dossier/model,
elapsed time, finish reason and bounded validation locations/types, never raw
provider responses or credentials. Input context is capped at 240,000 UTF-8 bytes; provider text at 70,000
bytes; resumes at 60,000 bytes. Failed/invalid/stale completions do not add a
conversation turn. A missing model is an actionable failure, with no simulated
candidate or execution result. The dossier supports at most 20 HR turns and
30 interview attempts; listings paginate. Interview results bound both row
counts and displayed content and explicitly report truncation.

The existing native `POST /agents/` owns creation, quotas, model checks,
workspace initialization and setup failure handling. When a recruitment
reference is supplied, the locked saved resume overrides client names,
instructions, skills, template, autonomy overrides and visibility. Only selected
capabilities are compiled. Tool assignments explicitly enable selected tools
and disable other currently visible tools; recruitment setup skips automatic
default skills. Native protocol capabilities remain governed by the Runtime.
Creation and candidate linkage commit together. The setup task still owns
readiness (`creating`/`idle`/`error`). Creation errors or negative reviews allow
reassembly from the same resume. Superseded candidates and their evidence remain
private and accessible; they have no recruitment-enabled heartbeat.

Agent manager start uses the existing Runtime rollout decision: a native Agent
with v2 chat enabled and no existing gateway container becomes idle after file
and Skill setup, without attempting to pull/start an OpenClaw gateway image.
Existing containers and other start paths retain their gateway lifecycle.
Deleted Agents cannot be started. Idle means available for intake, not proof
that the shared worker is healthy; only an actual Run establishes execution.

### Authoring a capability

The recruitment capability editor invokes the bundled authoring Skill at
`services/recruitment_assets/author-capability/SKILL.md` through the bounded
completion in `services/recruitment_authoring.py`. Organization or platform administrators
may preview a selected capability as Markdown using their current tenant's
registered Tool, a preapproved read-only MCP source, or the supplied business
rules. The draft audit receipt records the exact model context and resource
contract and is scoped to the dossier, tenant, owner and revision. Preview
does not execute tools or create catalog entries.
The skill description combines the task purpose, concrete trigger and relevant
near-misses. The body favors concise steps and verifiable branches. The authoring
rules follow the public [Agent Skills authoring guide](https://agentskills.io/skill-creation/best-practices).
An invalid or truncated response allows one format repair within the shared HR deadline.
Both authoring responses commit before success so clients can immediately
read the receipt or assemble the updated resume.

Operators configure new read-only MCP sources with `HR_AUTHORING_MCP_SOURCES`,
keyed by source ID. Each entry contains `tenant_id`, a `label`, a credential-free
`url`, an exact `tool_name`, and `samples` with `label`, `arguments`, and expected
top-level output fields in `expected`. The service only connects to those
operator-authorized endpoints and only calls their configured function with
configured test arguments. Sample assertions must pass before Tool registration.
Runtime executes the same MCP function and schema. Binding the generated Skill,
its file reader and selected Tool to the resume is atomic with registration.
Only the explicitly selected preparation item is cleared. Stale revisions,
cross-tenant drafts, changed Tool contracts and failed samples cannot publish.
Reauthoring replaces the prior HR-made Skill and removes Tool links added
exclusively by that recorded binding. Tool links already present when HR
bound the Skill are retained. Previous stored versions remain usable by
already assembled candidates.

Administrators can also have HR author a new read-only data Tool from a
confirmed SOP, a single string identifier, a field contract, a supplied JSON
snapshot and two to five independently provided sample assertions. The model
receives the field contract and SOP. It never receives the snapshot or test
values for authoring. It produces bounded JSON rules with field lookups,
numeric operations and filtered selections. The evaluator has no file,
network, host-code or mutation operations. Authored drafts show expected and
actual sample results. Apply reruns the same assertions, and binds both
versions atomically only when every sample passes.
The returned expression must reference the input identifier and the snapshot.
The evaluator rejects any unprojected snapshot object or array in the result,
including nested aliases. Sample expectations may specify only the fields
under test. The approved result still follows the stated business field contract.

The draft and version keep the snapshot encrypted. Tool settings do not expose
or allow replacing the private version payload. An Agent receives the Tool
only through an explicit enabled assignment in the same tenant. At execution
the Runtime checks the exact tool ID, assignment ID, version digest and Run
tenant, then evaluates the same saved rules as the sample runner. No model
generates or interprets the runtime result. A changed definition or disabled
assignment fails closed. This authoring path works with supplied snapshots.
Live API and recorded-automation Tools retain their existing authoring and
assignment paths.

The existing candidate assembly installs the generated Skill and enables the
bound Tools. Interviews continue through native chat intake and existing human
review. Apply the published-workflow path by selecting the existing Tool.

### Guided business SOP

The recruitment UI opts in through `sop_guided` on create. Existing dossiers
and callers without an opt-in continue through the legacy contract. The owner
sees a structured draft of goal, trigger, input, conditional steps, output,
boundaries and open questions. Before confirmation, HR collects rules without
generating a resume or exposing a capability catalog. Unresolved decisions
remain draft questions rather than model-invented rules. Users can edit the
draft and reply in chat to resolve decision questions.

The same owner and revision checks apply to edits, confirmation and reopening.
The server rejects confirmation while required fields or material decisions are
missing. Confirmation commits before the next request generates a resume.
The confirmed rule set is included in HR resume and Skill authoring inputs
and directly compiled into the candidate's instructions. Reopening refuses
active interviews, archives the prior SOP and resume in the audit log, clears
the current resume and fingerprint, and retains prior candidates and interviews.
History remains viewable with the stale candidate's review controls unavailable.
A revised SOP must be confirmed and the resulting candidate interviewed before
recruitment can proceed. If the model fails after confirmation, the confirmed
SOP remains saved and the UI offers a separate resume generation retry.

The recruitment entry defaults to general sample roles. A demonstration
frontend built with `VITE_HR_DEMO_SCENARIOS=industrial` shows six equipment,
parts, supply, rental and service roles instead. The samples prefill editable
text and require the user to send it. Set the same build argument for a Docker
build of the frontend.

Migration `f068_recruitment_sop` adds the nullable record without modifying
existing dossiers.

## Interviews and reviews

`services/recruitment_interviews.py` creates a real native direct session and
uses `enqueue_chat_runtime` to persist the user input and durable Run command.
It uses `source_type=chat`; no alternative execution engine or state machine is
introduced. Native quota limits apply, and accepted interview/HR inputs count
against ordinary users' conversation allowance. Recruitment reserves allowance
through `consume_conversation_quota` in the same transaction as the dossier and
Run input. The User DAO reloads the tenant-scoped quota owner under a row lock;
period initialization, elapsed-period reset, limit enforcement and increment
are serialized. Failed requests roll back both input and reservation. Locks are
acquired dossier first, then user, including HR completion (bounded at 180 seconds);
concurrent recruitment inputs for one user wait for that transaction. Other chat
ingresses retain their existing quota paths. Start and resume reject a candidate
whose expiry timestamp has passed even when `is_expired` has not been projected.
An authorized duplicate start UUID returns before quota/expiry checks, preserving
its original Run without another charge even after allowance is exhausted. Each
interview records a client request UUID, candidate ID, resume fingerprint, task input, Run and
session IDs. Retrying a start UUID returns the original interview. A dossier
permits only one nonterminal interview at a time, including waits. Reassembly
and hiring reject active interviews; cancellation only submits a native cancel
command and does not claim immediate termination.

The result view reads execution status through `RunStateReader` (the exact
Run/Command/checkpoint), messages from its session, and tool results from its
Run ledger. It never infers success from a saved message or an elapsed timer.
Recruitment projects the native finalizer's serialized `summary` field into
human-readable delivery text; verification internals and reference envelopes
are not shown as raw JSON. Plain-text summaries remain supported; unknown
structured envelopes stay in the native workbench. Display limits apply after
projection and summary truncation is explicit. An identical final message is
shown only once. The UI names the verifying phase and scrolls a newly selected
interview into view. Unavailable candidates cannot start UI trials; failed HR
adjustment offers a retry against the already-saved review without discarding
an unsent composer draft.
Waiting-user input resumes the same Run with the native correlation identity;
other approvals and complete files remain accessible in the native workbench.

Human pass/fail is independent of execution completion: only a completed Run
can receive a pass. Failure requires written feedback. The frontend saves that
review before asking HR to revise the resume, so provider failure cannot lose
the user's review. Changed resumes require new candidates and new interviews.
For the current candidate, the latest attempt of each exact task input must
have a human pass before hiring; previous failed attempts remain visible.
Hiring validates the current fingerprint and absence of active Runs again.

## Present scope and operational limits

The first version creates private, manually invoked candidates and disables
proactive heartbeat. The five organization levels are recorded as job scope,
not new authorization grants. Work schedules, message/event triggers, shared
memory and external-system access remain explicit job agreements/pending setup;
the resume explains that their native settings/integrations still need to be
configured. Hiring does not broaden data access or silently enable schedules.
Reassembly creates a new native Agent, so native creation quotas still apply.

The recruitment UI reuses Clawith CSS variables, native button/input classes,
Tabler icons and Markdown rendering. Its scoped styles support light/dark
themes, reduced motion and stacked narrow-screen layouts.

## Verification

- `frontend`: `npm run build`; focused ESLint for new recruitment components
  and API client; existing `npm test`.
- `backend`: focused Ruff and Pyright; `tests/test_recruitment.py` covers
  generation failures, exact UTF-8 bounds, stale updates, tenant/owner denial at
  reads/mutations/native creation/interview submission, capability visibility,
  native creation, real chat command intake, idempotent retry, human-review
  gates, changed-resume invalidation and hiring. Provider output and completed
  execution are mocked where explicitly indicated in the test.
- Transactional PostgreSQL integration tests require
  `RECRUITMENT_TEST_DATABASE_URL`; all writes roll back, including native
  creation commits via externally-owned connection savepoints. They do not
  require credentials or call a live provider. Ordinary unit tests run without
  that opt-in database variable.
- Migration `f066_recruitment` follows `f065_feishu_group_target`; verify one
  Alembic head and exercise downgrade/upgrade on an isolated local database.
- Browser checks verify the market entry, editable resume, interview screen,
  native visual style and honest missing-model notice. A live configured model
  is required for actual HR conversations and completed employee work; automated
  checks do not establish business acceptance.
- Guide positioning fix: focused ESLint and `npx tsc --noEmit` pass. Browser
  rectangle measurements verify 5px highlight padding at all three targets,
  including after the workspace menu animation finishes; the original settings
  entry, model-pool completion and guide dismissal remain functional.
- HR reliability checks (2026-10-21): 70 focused tests pass across
  `test_llm_single_step.py`, `test_recruitment.py`,
  `test_agent_manager_native_start.py`, `test_agent_manager_soul.py` and
  `test_onboarding.py`, with the transactional PostgreSQL opt-in enabled.
  Subsequent focused recruitment/native-start checks also cover decoded summary
  truncation below, at and above 12,000 characters. Focused Ruff, frontend ESLint,
  frontend production build and TypeScript pass; focused HR-service Pyright passes.
- Live local MiniMax-M3.1-Flash evidence is separate from mocked tests: the
  customer-service recruitment reproduced a 90-second completion timeout and a
  122.6-second non-streaming ReadTimeout. After correction, streamed HR adjustment
  completed in 96 seconds. The initial interview was cancelled after unnecessary
  Focus/file work and received a failed human review; HR removed generic Skills,
  kept the four customer-service capabilities and assembled a fresh native
  candidate without a gateway image. Its combined return/logistics/fault-complaint
  trial completed with no tool calls and three replies of 75, 74 and 60 characters.
  The review passed, hiring completed, and the native workbench opened with the
  actual interview messages and an enabled composer. High local host/DB load still
  caused visible delays; these observations do not establish production latency.

Review-fix verification (2026-12-01): with disposable PostgreSQL URLs configured,
`python -m pytest tests/test_recruitment.py tests/test_recruitment_quota.py
tests/test_recruitment_logical_refs_migration.py tests/test_hr_authoring_boundaries.py
tests/test_employee_studio.py -q` passes all 80 cases. The new quota tests exercise
real transactions, independent observers, concurrent last-slot consumption and
actual HR/interview service boundaries; model/Runtime dispatch is mocked.
Migration tests exercise deployed-F068 and fresh-metadata upgrade/rollback paths.
Focused Ruff passes for changed/new files; `quota_guard.py` passes with its
pre-existing E712 comparison excluded. `alembic heads` has one head and
`bash scripts/arch-guard.sh` passes with legacy warnings. Pyright was unavailable
in the local test environment; no new type-check or live desktop claim is made.

The five new Backend modules pass focused Pyright. Including the existing
`app/api/agents.py` also reports three unchanged baseline errors: its unread
counter helper accepts `list` while the caller supplies `Sequence`, and its
permission-list sorting lambda dereferences a potentially missing User twice.
These are outside the recruitment diff; no repository-wide type-check pass is
claimed.

Additional static-check baselines observed in this fix: `agent_manager.py` has
two unchanged Docker SDK overload/restart-policy errors (also reproduced against
its HEAD source), and `llm/single_step.py` has the pre-existing `LLMClient.close`
declaration error. All concrete provider clients implement cleanup and the
one-call tests verify closure on completion, failure and streaming paths. No
repository-wide Pyright pass is claimed.

## Unified automation and recruitment checkout (2026-11-26)

The automation branch now includes the complete HR recruitment fixes. Dashboard
creation and Talent Market lead to `/recruitment`; `/agents/configure` remains
advanced manual creation. Existing `/employee-studio` drafts and APIs remain
available for their current consumers, but are no longer the dashboard entry.
Native creation accepts exactly one saved source (recruitment or blueprint),
never both; each source retains its own authorization and atomic binding.

Both historical F066 revisions remain unchanged. The explicit
`f067_merge_recruitment_studio` merge revision joins their migration histories;
existing blueprint databases gain recruitment without dropping saved drafts.
`f069_recruitment_logical_refs` removes the six physical foreign keys from the
blueprint and recruitment tables without rewriting historical migrations or
changing UUID columns, indexes, uniqueness or records. ORM metadata also uses
logical references. Upgrade supports already-deployed F068 databases; downgrade
restores historical constraints as NOT VALID so previously retained references
to deleted records do not require data deletion during rollback.
Desktop automation keeps its separate schema/version table, Run-owned Tool
leases, cloud desktops, login synchronization and frontend monitor unchanged.

Integration verification: frontend `npm run build` and `npm test` pass (129 tests),
with focused recruitment/model-guide ESLint. Backend recruitment, native start,
one-call model handling, F065 migration, blueprint and MCP/reference regression
checks pass (211 passed; 15 PostgreSQL opt-ins initially skipped). Restoring the
local database into an isolated database enabled those opt-ins: 43 tests passed;
the remaining interview state test initially found the test copy lacked the
separate `langgraph_checkpoint` schema. Restoring that schema and rerunning the
real candidate/intake/review/hire test passed. Migration upgrade/downgrade/upgrade
and single-head checks pass. Recruitment modules pass Ruff and Pyright.

Automation checks passed 88 cases; the remaining authoring test asserted obsolete
pre-confirmation publication wording. Its assertion now checks the current
human-confirmation contract without changing production behavior. The authoring
and publication suite then passed all 7 cases. The pre-existing desktop startup
UI edits remain separate working-tree changes.
