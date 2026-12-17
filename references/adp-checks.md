# ADP conformance checks

These checks audit the change against its task's `audit-log.md`. A failed check is a finding in
category `ADP`. Its **Criterion** field names the check id, and its **Refs** field names the ADP
entries involved. Run every check whose artifact exists in the log. A missing artifact is itself
check ADP-01.

| Id | Check | Severity when it fails |
|----|-------|------------------------|
| ADP-01 | The log holds every canonical artifact the change's stage needs. A PR needs Phases 1 through 7, and a PR that ships to production also needs Phase 8. A skipped phase has a LOW-confidence Decision Log entry that records the skip. | `MUST` for a missing Test Adversary Document or PR Summary. `SHOULD` otherwise. |
| ADP-02 | Every Pre-Mortem row with a mitigation has an **Implemented at** anchor that is not `PENDING`, and the verbatim anchor exists in the named file at the reviewed head. | `MUST` when the anchor is absent from the file, because the mitigation is unverified. `SHOULD` when the anchor drifted from its line hint or is still `PENDING`. |
| ADP-03 | Every HIGH-likelihood Pre-Mortem row is rebutted or mitigated, and the Implementation Authorization says `YES`. | `MUST` |
| ADP-04 | Every non-trivial decision visible in the diff has a Decision Log entry. A non-trivial decision is a choice between plausible alternatives: a library, a data shape, a boundary, a default, an error policy, a concurrency rule. | `SHOULD` per missing decision. Group the decisions in one file into one finding. |
| ADP-05 | Every Decision Log entry that is OPEN and holds an assumption has a **Monitoring signal** in the observable, threshold, and look-alike form, or a justified UNOBSERVABLE. | `SHOULD` |
| ADP-06 | Every LOW-confidence Decision Log entry appears in **Mandatory Review Items** as an unchecked review item. | `MUST` |
| ADP-07 | Each Test Adversary gap row names, in its "Decision Log ref" column, a Decision Log entry that exists, and no test in the diff claims to cover a gap the document calls untestable. A log written before ADP-024 names that column `dl_ref`, and the check reads it the same way. | `SHOULD` |
| ADP-08 | The diff matches the Recommendation Brief, or the PR Summary names the deviation and its reason. | `MUST` when the deviation is unexplained and changes a contract. `SHOULD` otherwise. |
| ADP-09 | A Decision Log entry's claim matches the code at the reviewed head. An entry that says "we write the row inside the transaction" points at code that does so. | `MUST` when the code contradicts a HIGH-confidence entry. `SHOULD` otherwise. |
| ADP-10 | Record grammar is character-exact: ledger lines use `→`, ids have the `DL-` and `OT-<TASKID>-<n>` shapes, and no raw control byte is in the log. ADP reads the older and the newer spelling of its levels, bases, and knowledge classes, such as MEDIUM and MED or DIRECT EVIDENCE and DIRECT-EVIDENCE, so either spelling in a log is not a finding. | `NIT`, or `SHOULD` when a ledger line fails to parse and leaves a watch live on the board. |
| ADP-11 | Each phase the log reaches ends with its gate slot, in the form that the ADP skill's `references/gate-slots.md` gives for that phase. The slot names the Phase N gate, quotes the developer's answer verbatim, and gives a date. It comes after the phase's artifact heading and before the next phase's artifact heading, and other sections may stand between. A reached phase that a later phase follows and that has no slot fails, and the finding names the phase. The last reached phase with no slot is a gate still open, so record it in `## Notes`, not as a finding. Judge every log by this rule, whatever its start date. | `SHOULD` per phase without a slot. Group them in one finding. |
| ADP-12 | Every outcome the prompt's ask names maps to the Problem Statement's definition of done, a requirement, a probe, or a Test Adversary gap row. An outcome that the run drops has an exclusion with a reason. | `SHOULD`, or `MUST` when the dropped outcome is the reason the task exists. |

## How to check

- Read the log as the ADP viewer does: H2 headings are sections, and `### [DL-…]` blocks are
  entries with `- **Label:** value` fields.
- For ADP-02 and ADP-09, grep the verbatim anchor or the named identifier at the reviewed head.
  Record the command and its result in **Verification**.
- For ADP-04, list the decisions you see in the diff in your working notes first. Then match each
  one to an entry by its Decision field. Report only the unmatched decisions.
- When the ADP skill's `src/lib/adp-index-builder-lib.ts` is available, its `lintCorpus`
  advisories (`misplaced`, `control-byte`, `undated-window`) are DIRECT-EVIDENCE for ADP-10.

The checks judge the record, not the developer. Write a failed check as a fact about the log and
the code: "DL-004 says the lock lives in Redis, and `src/lock.ts` takes a Postgres advisory lock."
