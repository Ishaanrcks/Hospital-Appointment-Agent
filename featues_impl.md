I did a full pass over the repo (agent.py, graph.py, db.py, schema.sql, mailer.py, hospital_config.py, tests). Here's what I'd prioritize, split into agentic-architecture improvements and new features — with a few things I verified are concretely missing right now, not just theoretical.

---

A. Agentic architecture

1. No LangGraph checkpointer — you're hand-rolling what one already does

Verified: graph.py has no SqliteSaver/MemorySaver (grep checkpoint → nothing). Instead, agent.py manually slices/snaps conversation_history every turn (_history_window) to avoid the orphan-ToolMessage bug we just fixed. A real checkpointer (LangGraph ships a SqliteSaver) keyed by call_id as the thread ID would:
- eliminate the manual history-window logic entirely (the graph owns its own state),
- make a call resumable if the process restarts mid-call,
- give you a free audit trail of every state transition.

This is the single highest-leverage architecture change — it removes a whole class of bugs like the one you just hit.

2. One monolithic ReAct loop — no routing by domain

Right now it's emergency → agent (21 tools) → tools → agent → ... — one LLM sees all 21 tools every turn (scheduling, billing, clinical, registration, email). That works today, but as the tool count grows, tool-selection accuracy degrades and prompt size balloons. A supervisor/router node (classify intent → route to a scheduling sub-agent / billing sub-agent / clinical sub-agent, each with a narrow tool set and its own focused prompt) scales much better and is the standard LangGraph multi-agent pattern.

3. Two separate LLM clients doing overlapping work

Verified: agent.py:364 has a raw openai.OpenAI client (used for the noise/echo classifier and the end-of-call summary/profile), and graph.py:463 has its own ChatOpenAI for the conversation. Same model, same provider, instantiated twice, no shared retry/rate-limit/observability. Worth consolidating into one client factory with shared config (and ideally a fallback provider — see below).

4. No degraded-mode message when the graph itself fails

If DeepSeek is down or errors, run_agent catches it and returns empty text → get_llm_response returns None → _on_segment_impl just logs "[FENCE] LLM stale — discarded" and the caller hears nothing. There's no "Sorry, I'm having trouble right now, please try again in a moment" fallback line. For a phone line, silence reads as a dropped call. This is a small, high-value fix.

5. No LLM fallback / redundancy

Single provider (DeepSeek) for everything — conversation, noise filtering, summarization. A cheap circuit-breaker (fall back to a second model/provider, or at minimum the canned degraded-mode message above) would materially improve reliability for something meant to answer real phone calls.

6. No eval harness for the system prompt

The BASE_SYSTEM_PROMPT in graph.py has been patched ~5 times this session alone (new-patient loop, email confirmation, date/time). Every patch is a chance to regress an earlier fix (e.g., "don't re-ask verification" vs "always confirm email before saving"). A small scripted eval suite — a set of (conversation, expected tool calls) pairs run against the graph with either a fake LLM (for routing/wiring tests, which you already have) or the real LLM in CI on a schedule — would catch prompt drift before it ships. Right now the only regression check is manual QA + me eyeballing logs.

7. No per-call safety limits

There's MAX_HISTORY_MESSAGES, CONVERSATION_HARD_CAP, per-tool timeouts on the DB writer (_WRITE_TIMEOUT_S) — but no MAX_CALL_DURATION_S. A caller (or a bug) can keep a call open indefinitely. Worth an auto-wrap-up after, say, 10–15 minutes.

8. No observability beyond print statements

You have a good audit trail in the DB (call_turns, call_tool_calls, emergency_cases) — that's real observability for data, but there's no tracing of the graph's reasoning (why did it pick this tool, how many agent↔tools round-trips did this turn take, token usage per call). Wiring in LangSmith (or even just logging (tool_name, latency, tokens) per hop into call_tool_calls, which already has a duration_ms column you could extend) would make debugging future prompt issues much faster than reading terminal scrollback.

9. Single-process, single-call architecture

Everything assumes one mic, one speaker, one call at a time (ring = RingBuffer(), module-level generation_token, etc.). That's correct for the current local-mic demo, but if the end goal is a real hospital line, this needs a fundamentally different shape: one agent/graph instance per call, fed by a telephony layer (Twilio Media Streams / SIP) instead of a local mic, with the DB as the shared backend across concurrent call processes. Worth flagging now since it changes how much more agent.py-specific work is worth doing vs. investing in the graph/db layers (which already generalize fine to that model — db.py's writer-thread design would need to become a proper server or move to Postgres for true multi-process concurrency, since SQLite's single-writer model works per-process, not across processes).

---

B. Features — concrete gaps I verified in the schema/tools

┌──────────────────────────────────────┬──────────────────────────────────────────────────────────────────────────────────────────────┬─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┐
│                 Gap                  │                                           Evidence                                           │                                                                What it'd add                                                                │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No insurance tool                    │ patient_insurance table exists, zero db.py functions touch it                                │ verify_insurance_coverage / get_insurance_summary tool — callers frequently ask "is this covered"                                           │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No department transfer / operator    │ departments.phone_extension exists in schema, unused everywhere                              │ transfer_to_department(name) — a real "let me connect you" flow instead of a dead end                                                       │
│ lookup                               │                                                                                              │                                                                                                                                             │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No human-escalation / warm-transfer  │ grep -i transfer/operator/escalate across agent.py/graph.py/db.py → nothing                  │ Critical for a real hospital line — some callers (angry, confused, non-English, complex insurance) need to reach a person. Right now the    │
│ path                                 │                                                                                              │ agent has no "I'll connect you with our front desk" option beyond emergency 911                                                             │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No relevant-test suggestions         │ condition_test_map (which lab tests relate to which condition) modeled but unused            │ A tool like "patients with your condition often get X test — would you like me to check if one's been ordered"                              │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No SMS channel                       │ Phone numbers already collected (patient_phones), only email confirmation exists             │ Twilio SMS confirmation/reminder as a second channel — useful since not everyone gives an email                                             │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No appointment reminders (outbound)  │ Nothing proactive — the agent only reacts to inbound calls                                   │ A scheduled job that queries appointments for tomorrow and sends reminder emails/SMS — you already have mailer.py and the DB to drive this  │
│                                      │                                                                                              │ from a cron job, no new infra needed                                                                                                        │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No staff-facing loop closure         │ v_unconfirmed_clinical_claims and doctor_reviewed exist purely as flags nobody sets except   │ A minimal staff CLI/API to review pending claims and lab results would make the "clinical facts require staff confirmation" design actually │
│                                      │ by hand in SQL                                                                               │  usable day-to-day, not just enforced in the schema                                                                                         │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No duplicate-patient guard beyond    │ register_patient dedupes on exact lower(full_name) = lower(?) AND date_of_birth = ? — a      │ Fuzzy-match warning ("we found a similar record — is this you?") before creating a new patient                                              │
│ exact name+DOB                       │ typo'd name creates a duplicate patient silently                                             │                                                                                                                                             │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No post-call satisfaction capture    │ Nothing                                                                                      │ A one-question CSAT at hangup ("On a scale of 1 to 5...") feeding a call_feedback table — cheap, useful for quality monitoring              │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No analytics/reporting views         │ You have rich per-call data but no rollups                                                   │ A few more SQL views — v_common_intents, v_no_show_rate, v_avg_latency_by_intent — would turn the call logs into something a hospital admin │
│                                      │                                                                                              │  could actually use                                                                                                                         │
├──────────────────────────────────────┼──────────────────────────────────────────────────────────────────────────────────────────────┼─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┤
│ No consent/recording disclosure      │ Greeting is just "Hi, thanks for calling..."                                                 │ For anything beyond synthetic-data demo, a required "this call may be recorded" line — cheap now, mandatory later                           │
└──────────────────────────────────────┴──────────────────────────────────────────────────────────────────────────────────────────────┴─────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────────┘

---

My actual priority order if I had to pick five

1. Degraded-mode fallback message when the graph/LLM fails outright (silence on a phone call is the worst failure mode).
2. LangGraph checkpointer — removes a real bug class, not just nice-to-have.
3. Human-escalation tool — the biggest missing safety net for a hospital line specifically.
4. MAX_CALL_DURATION_S safety cap.
5. Insurance + department-transfer tools — cheapest to add (schema's already there), immediately useful.