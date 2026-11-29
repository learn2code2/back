# Class activity, AI insights and teacher–student chat

Extends `DATA_MODEL.md`. Goal: the teacher sees how the class is doing, the AI summarizes it and
suggests actions, and the teacher talks to each student in a chat. **The teacher is always in the
loop: the AI proposes (summaries, message drafts, reply suggestions); the teacher decides and sends.**

Status: the chat and the results are real (below). The AI also works on a **simulated class** (`app/services/simulated_class.py`,
`POST /ai/class-summary`, `POST /ai/feedback-draft`). The tables below are the agreed contract;
they get a migration once the front ↔ back integration is merged.

```
STUDENT  player ──events──► game ──POST /artifacts/:id/events──► API ──► events (+ progress)
TEACHER  dashboard ◄── GET /subjects/:id/results (SQL, no AI)
            ├─ "Summarize with AI" ── POST /subjects/:id/insights ──► OpenAI (pseudonymized) ──► insights
            └─ chat ◄──► conversations / messages ◄──► student ("📬" on the map, "Ask my teacher" in a room)
```

## Tables

### `events`

Everything a student does in the player, append-only. These are exactly the events the player already
sends (`ARTIFACT_SPEC.md` §6). Good fit for a TimescaleDB hypertable on `created_at`, with continuous
aggregates for the dashboard.

| Column | Type | Notes |
|---|---|---|
| `id` | bigint identity PK | |
| `user_id` | text FK → users | the student |
| `subject_id` | text FK → subjects | denormalized: every dashboard query filters by subject |
| `artifact_id` | text FK → artifacts | |
| `object_id` | text | the object inside the artifact (`q1`, `b1`…), nullable |
| `type` | text | `attempt` · `hint_request` · `self_assessment` · `step` · `complete` |
| `correct` | boolean | for `attempt` (and `self_assessment`: knew it) |
| `answer` | JSONB | what the student answered |
| `misconception` | text | the expected wrong answer's misconception id, nullable |
| `data` | JSONB | extra: `{ "time_ms" }`, `{ "level" }`, `{ "card" }`… |
| `created_at` | timestamptz | |

Indexes: `(subject_id, created_at)`, `(user_id, artifact_id)`.

### `conversations`

One per student and subject, so the conversation doesn't fragment.

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | `cnv_…` |
| `subject_id` | text FK → subjects | |
| `student_id` | text FK → users | |
| `teacher_id` | text FK → users | the subject's teacher |
| `last_message_at` | timestamptz | nullable, for sorting |
| `unread_by_student` · `unread_by_teacher` | integer | for the "📬 2" badges |
| | | unique (`subject_id`, `student_id`) |

### `messages`

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | `msg_…` |
| `conversation_id` | text FK → conversations | |
| `author_id` | text FK → users | |
| `origin` | text | `teacher` · `student` · `ai_draft` (written by the AI, edited and sent by the teacher) |
| `status` | text | `draft` · `sent`. Students never see drafts |
| `body` | text | limited markdown |
| `context` | JSONB | optional: `{ "artifact_id", "object_id", "room_id" }` ("About room 1-2…") |
| `read_at` | timestamptz | nullable |
| `created_at` | timestamptz | |

### `insights`

AI summaries, stored: they are not paid twice and the teacher's decisions are traceable.

| Column | Type | Notes |
|---|---|---|
| `id` | text PK | `ins_…` |
| `subject_id` | text FK → subjects | |
| `topic_id` | text FK → topics | nullable: whole subject when null |
| `created_by` | text FK → users | the teacher who asked for it |
| `period_from` · `period_to` | timestamptz | the events it covers |
| `summary` | JSONB | `ClassSummary` (below) |
| `model` | text | |
| `created_at` | timestamptz | |

## API

Dependencies from `app/deps.py`: `CurrentUser`, `Teacher`, `Student`. Teachers only see their subjects;
students only see their own data and their own conversation.

| Method and path | Who | What |
|---|---|---|
| `POST /artifacts/:id/events` | student | body `{ events: [...] }` (batched) → stores them and updates `progress` |
| `GET /subjects/:id/results` | teacher | `ClassResults` (below), computed with SQL. Optional `?from=&to=` |
| `POST /subjects/:id/insights` | teacher | AI summary of `results` → stores and returns an `insights` row |
| `GET /subjects/:id/insights` | teacher | previous summaries |
| `GET /conversations` | both | mine, with unread counts |
| `GET /conversations/:id/messages?after=` | both | new messages (polling every 5–10 s is enough for v1) |
| `POST /conversations/:id/messages` | both | send. Teachers can also save a `draft` |
| `PATCH /messages/:id` | teacher | edit a draft or send it (`status: sent`) |
| `POST /conversations/:id/draft` | teacher | the AI drafts a message for this student from their results (and the conversation) |
| `POST /conversations/:id/read` | both | marks as read |

**Available now, in `app/routes/chat.py` (tables `conversations` and `messages`):** a conversation is
addressed by subject and student, so nobody needs its id. Clients poll every 5 s.

| Method and path | Who | What |
|---|---|---|
| `GET /subjects/:id/conversations` | teacher | inbox: conversations with messages and `unread_by_teacher` |
| `GET /subjects/:id/students/:student/messages?after=` | teacher, that student | `{ messages, unread_by_teacher, unread_by_student }` |
| `POST /subjects/:id/students/:student/messages` | teacher, that student | `{ body, origin?, context? }`; a student's message is always `student` |
| `POST /subjects/:id/students/:student/read` | teacher, that student | marks the other side's messages as read |
| `GET /subjects/:id/results` | teacher | `ClassResults` of the enrolled students from `progress` (no events yet: no wrong answers, hints or misconceptions; stuck = started 3+ times without finishing) |

Drafts (`status`) are not stored yet: the teacher's draft lives in the editor until it's sent.

**Available now, in `app/routes/events.py` (table `events`):** the game forwards the player's `attempt`,
`hint_request` and `self_assessment` messages in batches; the teacher's own plays are not stored.

| Method and path | Who | What |
|---|---|---|
| `POST /artifacts/:id/events` | members | body `{ events: [{ type, object?, correct?, answer?, misconception?, data? }] }` (≤ 50) |
| `GET /subjects/:id/questions?limit=` | teacher | the questions (objects, or deck cards) most failed on the first try: prompt, fail rate, wrong answers in words with their misconception, and the students who failed (`app/services/questions.py`) |

From "Most failed questions" in *My class* the teacher builds a reinforcement level with the AI: it goes
right after the failed level, without prerequisites (optional), and the teacher can notify only the
students who failed through the chat.

**Also available (no tables), in `app/routes/ai.py`:**

| Method and path | What |
|---|---|
| `GET /ai/demo/class-results` | `ClassResults` of the simulated class (only with `DEMO_LOGIN=true`) |
| `POST /ai/class-summary` | body `{ results: ClassResults }` → `ClassSummary` |
| `POST /ai/feedback-draft` | body `{ student: StudentResults, artifacts, note? }` → `{ message }` |

When the tables exist, `POST /subjects/:id/insights` and `POST /conversations/:id/draft` reuse the same
services (`app/services/class_results.py`, `app/services/insights.py`) with real data.

## Shapes

`ClassResults` (from `app/services/class_results.py`):

```json
{
  "subject_id": "sub_demo",
  "generated_at": "2026-11-29T10:00:00Z",
  "students": [{ "id", "name", "status": "on_track|struggling|inactive", "completed", "attempts",
                 "wrong", "hints", "last_activity", "misconceptions": [{ "id", "count" }],
                 "stuck_on": ["art_…"] }],
  "artifacts": [{ "id", "title", "room_id", "started", "completed", "completion_rate",
                  "avg_attempts", "hints", "misconceptions": [{ "id", "students", "count" }] }],
  "misconceptions": [{ "id", "students", "share", "artifacts": ["art_…"] }]
}
```

`ClassSummary` (AI, structured output):

```json
{
  "headline": "one sentence",
  "patterns": [{ "title", "detail", "misconception", "artifact_ids": [], "student_ids": [] }],
  "students_to_review": [{ "student_id", "reason", "suggestion" }],
  "actions": [{ "kind": "reinforcement|message|review_artifact", "description", "student_ids": [] }]
}
```

## Privacy (students may be minors)

- OpenAI only receives **pseudonymized, aggregated** data: `Student 1`, `Student 2`… never names or
  emails. The server maps pseudonyms back to real ids before answering the teacher.
- Feedback drafts never include the student's name: the server adds it.
- The chat is teacher ↔ student only. No student-to-student messages.
- Retention of `events` and conversations after the course: to be decided.
