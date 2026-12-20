# Relay engineering instructions

Kelly owns the business rules and evaluation policy. Read the relevant case, its expected outcome and the current tests before editing. Record any unresolved policy choice in docs/decisions.

1. Work within one package and name the acceptance test you intend to satisfy. Check existing changes before editing. Preserve unrelated work.
2. Keep agent observations separate from expected states, reviewer labels and reward internals. Only the tool layer may mutate commerce records.
3. Store monetary amounts in integer minor units. Test identical retries, changed payloads and competing writes. Preserve original capture and event records.
4. Add a valid alternative and a realistic failure for every new grader. Do not require a particular action sequence unless a business rule mandates it.
5. Never adjust labels or thresholds to produce a preferred result. Version changes and retain original evidence. Separate infrastructure errors from agent failures.
6. Keep scripted demonstrations independent of network access. Use external providers only when explicitly enabled. Never commit secrets or private project material.
7. Run the affected tests and make test. For runner changes, replay a known case. For interface changes, inspect the rendered trace and verify row evidence.
8. At handover, report changed files, commands run, actual results, unresolved decisions and the next unblocked package. Update docs/progress.md so another session can resume.
